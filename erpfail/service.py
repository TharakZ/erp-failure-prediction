"""The prediction service: every minute, collect -> predict -> alert -> explain -> store.

Two sources of data:
  live    Prometheus + Loki through the ERP profile (real deployment)
  replay  a recorded dataset (e.g. the held-out test runs), played back faster than real time.
          Used for the demo, the dashboard screenshots and the explanation evaluation.
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from . import ARTIFACTS, DATA
from .pipeline import Predictor, load_dataset
from .profile import load_profile
from .store import Store

BUFFER_MIN = 90
EXPLAIN_EVERY_MIN = 5


def iso(t) -> str:
    return pd.Timestamp(t).strftime("%Y-%m-%dT%H:%M:%SZ")


class LiveSource:
    def __init__(self, profile):
        from .collector import Collector
        from .logs import TemplateCounter
        self.collector = Collector(profile)
        self.templates = TemplateCounter(ARTIFACTS / "drain3_state.bin")
        self.interval = 60.0

    def next(self):
        df, lines = self.collector.collect_latest(self.templates)
        return {"t": df.index[-1], "signals": df.iloc[-1].to_dict(), "lines": [l for _, l in lines[-20:]],
                "run_id": None, "events": []}


class ReplaySource:
    """Plays recorded minutes back. Each run starts with an empty buffer, as in training."""

    def __init__(self, data_path, runs: list[str] | None, seconds_per_minute: float, signals: list[str]):
        df = load_dataset(data_path)
        if runs:
            df = df[df["run_id"].isin(runs)]
        self.df, self.signals = df.sort_index(), signals
        self.interval = seconds_per_minute
        self.rows = iter(self.df.iterrows())
        samples_path = os.path.join(os.path.dirname(str(data_path)),
                                    "SYNTHETIC_log_samples.parquet" if df["synthetic"].any() else "log_samples.parquet")
        self.samples = pd.read_parquet(samples_path) if os.path.exists(samples_path) else None
        if self.samples is not None:
            self.samples["timestamp"] = pd.to_datetime(self.samples["timestamp"], utc=True)
        self.synthetic = bool(df["synthetic"].any())
        self.total = len(self.df)
        self.done = 0

    def next(self):
        try:
            t, row = next(self.rows)
        except StopIteration:
            return None
        self.done += 1
        events = []
        for col, name in (("fault_start", "fault_injected"), ("failure_start", "failure")):
            v = row[col]
            if v is not None and not pd.isna(v) and pd.Timestamp(v) == t:
                events.append((name, f"{row['fault']} ({row['run_id']})"))
        lines = []
        if self.samples is not None:
            m = (self.samples["run_id"] == row["run_id"]) & (self.samples["timestamp"] <= t + pd.Timedelta(minutes=1)) \
                & (self.samples["timestamp"] > t - pd.Timedelta(minutes=10))
            lines = self.samples.loc[m, "line"].tolist()[-8:]
        return {"t": t, "signals": {s: row.get(s, np.nan) for s in self.signals}, "lines": lines,
                "run_id": row["run_id"], "events": events}


class PredictionService:
    def __init__(self, mode: str | None = None, db_path=None, use_llm: bool | None = None):
        self.profile = load_profile()
        self.mode = mode or os.getenv("MODE", "replay")
        self.predictor = Predictor.load(os.getenv("MODEL_PATH", ARTIFACTS / "model.joblib"))
        self.store = Store(db_path or os.getenv("DB_PATH", DATA / "service.sqlite"))
        if use_llm is None:
            use_llm = os.getenv("USE_LLM", "1") != "0"
        from .llm.explainer import Explainer
        self.explainer = Explainer(self.profile, use_llm=use_llm)
        self.source = self._make_source()
        self.buffer = pd.DataFrame()
        self.recent_lines: list[str] = []
        self.current_run = None
        self.alert_on, self.run_up, self.run_down = False, 0, 0
        self.incident_id, self.last_explained = None, None
        self.explaining = threading.Lock()
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        self.status = {"started_at": iso(datetime.now(timezone.utc)), "minutes_processed": 0, "last_error": None}

    def _make_source(self):
        if self.mode == "live":
            return LiveSource(self.profile)
        data = os.getenv("REPLAY_DATA", str(DATA / "erp_fail.parquet"))
        if not os.path.exists(data):
            data = str(DATA / "SYNTHETIC_test_dataset.parquet")
        runs = None
        which = os.getenv("REPLAY_RUNS", "test")
        split_file = ARTIFACTS / "split.json"
        if which in ("test", "val") and split_file.exists():
            runs = json.loads(split_file.read_text())[which]
        elif which not in ("all", "test", "val"):
            runs = which.split(",")
        self.store.reset()
        return ReplaySource(data, runs, float(os.getenv("REPLAY_SECONDS_PER_MINUTE", "1.0")), self.predictor.signals)

    # ------------------------------------------------------------------ loop
    def start(self):
        self.thread = threading.Thread(target=self._loop, daemon=True, name="prediction-loop")
        self.thread.start()

    def stop(self):
        self.stop_event.set()

    def _loop(self):
        while not self.stop_event.is_set():
            t0 = time.time()
            try:
                item = self.source.next()
                if item is None:
                    self.status["finished"] = True
                    break
                self.step(item)
                self.status["last_error"] = None
            except Exception as e:  # keep running; report on /api/status
                self.status["last_error"] = f"{type(e).__name__}: {e}"[:300]
            wait = self.source.interval - (time.time() - t0)
            if wait > 0:
                self.stop_event.wait(wait)

    def step(self, item: dict):
        t = pd.Timestamp(item["t"])
        if item["run_id"] != self.current_run:          # replay: a new run starts with an empty buffer
            self.buffer, self.current_run, self.recent_lines = pd.DataFrame(), item["run_id"], []
        row = pd.DataFrame([item["signals"]], index=pd.DatetimeIndex([t], name="timestamp"))
        self.buffer = pd.concat([self.buffer, row]).iloc[-BUFFER_MIN:]
        new_lines = [l for l in item["lines"] if l not in self.recent_lines]
        self.recent_lines = (self.recent_lines + new_lines)[-20:]
        for etype, detail in item["events"]:
            self.store.add_event(iso(t), etype, detail)

        feats, scores = self.predictor.predict(self.buffer)
        last = scores.iloc[-1]
        risk = float(last["risk"])
        drivers = self.predictor.drivers(feats.iloc[[-1]], self.buffer.iloc[-1])
        components = self._components(risk, drivers)
        alert_started = self._update_alert(risk)
        pred = {"t": iso(t), "risk": round(risk, 4), "p_failure": round(float(last["p_failure"]), 4),
                "anomaly": round(float(last["anomaly"]), 4), "tte_min": round(float(last["tte_min"]), 1),
                "tte_signal": str(last["tte_signal"]), "alert": self.alert_on, "components": components,
                "drivers": drivers, "run_id": item["run_id"]}
        clean = {k: (None if pd.isna(v) else round(float(v), 4)) for k, v in item["signals"].items()}
        self.store.add_signals(iso(t), clean)
        self.store.add_prediction(pred)
        self.status["minutes_processed"] += 1
        self.status["last_minute"] = iso(t)

        if alert_started:
            self.incident_id = self.store.open_incident(iso(t), risk, item["run_id"])
            self.store.add_event(iso(t), "alert", f"risk {risk:.2f}")
            self._explain_async(pred, drivers, self.incident_id, t)
        elif self.alert_on and self.incident_id:
            inc = self.store.incident(self.incident_id)
            if inc and risk > (inc["peak_risk"] or 0):
                self.store.update_incident(self.incident_id, peak_risk=risk)
            if self.last_explained is None or (t - self.last_explained) >= pd.Timedelta(minutes=EXPLAIN_EVERY_MIN):
                self._explain_async(pred, drivers, self.incident_id, t)
        elif not self.alert_on and self.incident_id:
            self.store.update_incident(self.incident_id, end=iso(t))
            self.incident_id = None

    def _update_alert(self, risk: float) -> bool:
        f = self.predictor.fusion
        if risk >= f.threshold:
            self.run_up, self.run_down = self.run_up + 1, 0
        else:
            self.run_up, self.run_down = 0, self.run_down + 1
        if not self.alert_on and self.run_up >= f.consecutive:
            self.alert_on = True
            return True
        if self.alert_on and self.run_down >= f.consecutive:
            self.alert_on = False
        return False

    def _components(self, risk: float, drivers: list[dict]) -> dict:
        comps = {"application": 0.0, "database": 0.0, "infrastructure": 0.0}
        for d in drivers:
            c = self.profile.component_of(d["signal"])
            comps[c] = comps.get(c, 0.0) + d["contribution"]
        top = max(comps.values()) or 1.0
        return {c: round(risk * v / top, 3) if v > 0 else 0.0 for c, v in comps.items()}

    def _explain_async(self, pred, drivers, incident_id, t):
        if not self.explaining.acquire(blocking=False):
            return  # one explanation at a time; the next one comes later
        self.last_explained = t

        def work():
            try:
                res = self.explainer.explain(pred, drivers, list(self.recent_lines))
                self.store.update_incident(incident_id, explanation=res["explanation"], facts=res["facts"],
                                           meta=res["meta"], explained_at=pred["t"])
            except Exception as e:
                self.status["last_error"] = f"explainer: {e}"[:300]
            finally:
                self.explaining.release()
        threading.Thread(target=work, daemon=True).start()

    def explain_now(self) -> dict | None:
        """On-demand explanation of the latest minute (dashboard button), synchronous."""
        latest = self.store.latest_prediction()
        if not latest:
            return None
        return self.explainer.explain(latest, latest["drivers"], list(self.recent_lines))

    def forecast_paths(self) -> dict:
        out = {}
        for sig, spec in self.predictor.capacity.items():
            if sig in self.buffer and self.buffer[sig].notna().any():
                path = self.predictor.forecaster.project(self.buffer[sig].dropna().iloc[-30:], 60)
                out[sig] = {"label": spec.get("label", sig), "limit": spec["limit"],
                            "points": [{"t": iso(t), "v": round(v, 4)} for t, v in path]}
        return out
