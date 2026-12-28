"""Unit and integration tests.   Run:  pytest -q"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from erpfail.features import build_features  # noqa: E402
from erpfail.labels import label_run  # noqa: E402
from erpfail.llm.explainer import Explainer  # noqa: E402
from erpfail.llm.prompts import fact_sheet  # noqa: E402
from erpfail.llm.validator import template_explanation, validate  # noqa: E402
from erpfail.metrics import baseline_alerts, evaluate_alerts  # noqa: E402
from erpfail.models.forecaster import Forecaster  # noqa: E402
from erpfail.models.fusion import Fusion, alert_state  # noqa: E402
from erpfail.profile import load_profile  # noqa: E402

T0 = pd.Timestamp("2026-12-23 00:00", tz="UTC")


def minutes(n, start=T0):
    return pd.date_range(start, periods=n, freq="min", tz="UTC")


# ------------------------------------------------------------------ profile
def test_profile_loads_and_has_capacity_signals():
    p = load_profile()
    assert p.erp == "odoo"
    assert {"app_mem_ratio", "db_conn_ratio", "app_disk_ratio"} <= set(p.signals)
    assert all(sig in p.signals for sig in p.capacity)
    assert p.component_of("db_conn_ratio") == "database"


def test_ifs_example_profile_parses():
    p = load_profile(ROOT / "config/profiles/ifs-cloud.example.yaml")
    assert p.erp == "ifs-cloud" and "db_conn_ratio" in p.signals


# ------------------------------------------------------------------ labels
def test_label_run_marks_horizon_after_fault_only():
    df = pd.DataFrame({"x": np.arange(100.0)}, index=minutes(100))
    row = dict(run_id="r", fault="F1", sudden=0, fault_start=str(T0 + pd.Timedelta(minutes=50)),
               failure_start=str(T0 + pd.Timedelta(minutes=70)), fault_end=str(T0 + pd.Timedelta(minutes=72)))
    out = label_run(df, row)
    pos = out.index[out["label"] == 1]
    assert pos.min() == T0 + pd.Timedelta(minutes=50)      # not before the fault, even within 30 min
    assert pos.max() == T0 + pd.Timedelta(minutes=69)
    assert not out.loc[T0 + pd.Timedelta(minutes=70), "usable"]   # failure minutes excluded
    assert out.loc[T0 + pd.Timedelta(minutes=80), "phase"] == "recovery"


def test_label_run_without_failure_has_no_positives():
    df = pd.DataFrame({"x": np.zeros(40)}, index=minutes(40))
    out = label_run(df, dict(run_id="n", fault="NONE", fault_start="", failure_start="", fault_end=""))
    assert out["label"].sum() == 0 and out["usable"].all()


# ------------------------------------------------------------------ features + forecaster
def test_slope_feature_recovers_linear_trend():
    df = pd.DataFrame({"a": 2.0 * np.arange(80) + 5}, index=minutes(80))
    f = build_features(df, ["a"])
    assert f["a__slope15"].iloc[-1] == pytest.approx(2.0, abs=1e-6)
    assert f["a__mean5"].iloc[-1] == pytest.approx(np.mean(2.0 * np.arange(75, 80) + 5))


def test_features_restart_after_gap():
    idx = minutes(30).append(minutes(30, T0 + pd.Timedelta(hours=3)))
    df = pd.DataFrame({"a": np.r_[np.full(30, 100.0), np.zeros(30)]}, index=idx)
    f = build_features(df, ["a"])
    assert f["a__max60"].iloc[-1] == 0.0        # the earlier segment does not leak in


def test_forecaster_time_to_limit():
    x = 0.5 + 0.01 * np.arange(40)               # +0.01/min, reaches 0.95 at minute 45
    df = pd.DataFrame({"app_mem_ratio": x}, index=minutes(40))
    out = Forecaster({"app_mem_ratio": {"limit": 0.95}}, alpha=0.8, beta=0.5).transform(df)
    assert out["tte__app_mem_ratio"].iloc[-1] == pytest.approx(6.0, abs=1.5)
    assert out["tte_signal"].iloc[-1] == "app_mem_ratio"


# ------------------------------------------------------------------ fusion + metrics
def test_alert_needs_consecutive_minutes_and_has_hysteresis():
    s = pd.Series([0, .9, 0, .9, .9, .9, .9, .1, .9, .1, .1, .1], index=minutes(12), dtype=float)
    a = alert_state(s, 0.5, 3)
    assert not a.iloc[4] and a.iloc[5]          # on after 3 minutes above
    assert a.iloc[8] and a.iloc[10] and not a.iloc[11]   # off only after 3 minutes below


def test_fusion_weights():
    f = Fusion(0.5, 0.3, 0.2, threshold=0.5)
    assert f.risk([1.0], [0.0], [120.0])[0] == pytest.approx(0.5)
    assert f.risk([0.0], [0.0], [0.0])[0] == pytest.approx(0.2)


def _two_runs():
    a = label_run(pd.DataFrame({"m": np.zeros(60)}, index=minutes(60)),
                  dict(run_id="A", fault="F1", sudden=0, fault_start=str(T0 + pd.Timedelta(minutes=30)),
                       failure_start=str(T0 + pd.Timedelta(minutes=50)), fault_end=str(T0 + pd.Timedelta(minutes=51))))
    t1 = T0 + pd.Timedelta(hours=2)
    b = label_run(pd.DataFrame({"m": np.zeros(60)}, index=minutes(60, t1)),
                  dict(run_id="B", fault="NONE", fault_start="", failure_start="", fault_end=""))
    return pd.concat([a, b])


def test_event_metrics_detection_lead_and_false_alarm():
    df = _two_runs()
    alert = pd.Series(False, index=df.index)
    alert[T0 + pd.Timedelta(minutes=40): T0 + pd.Timedelta(minutes=45)] = True          # 10 min before failure
    t1 = T0 + pd.Timedelta(hours=2)
    alert[t1 + pd.Timedelta(minutes=10): t1 + pd.Timedelta(minutes=12)] = True          # false alarm
    summary, runs = evaluate_alerts(df, alert)
    assert summary["detected"] == 1 and summary["false_alarms"] == 1
    assert summary["lead_median"] == pytest.approx(10.0)
    assert summary["precision"] == pytest.approx(0.5) and summary["recall"] == pytest.approx(1.0)


def test_baseline_rules():
    df = pd.DataFrame({"app_mem_ratio": [0.5, 0.95, 0.95, 0.95, 0.5]}, index=minutes(5))
    a = baseline_alerts(df, [{"signal": "app_mem_ratio", "op": ">", "value": 0.9, "for_minutes": 2}])
    assert list(a) == [False, False, True, True, True]


# ------------------------------------------------------------------ LLM layer
@pytest.fixture
def facts():
    p = load_profile()
    pred = {"risk": 0.82, "p_failure": 0.77, "anomaly": 0.91, "tte_min": 6.4, "tte_signal": "app_mem_ratio",
            "alert": True, "components": {"application": 0.82, "database": 0.1}}
    drivers = [{"signal": "app_mem_ratio", "value": 0.913, "normal_low": 0.45, "normal_high": 0.52,
                "trend_per_min": 0.021, "contribution": 1.2}]
    return fact_sheet(p, pred, drivers, ["ERROR erp odoo.service.server: virtual memory limit reached"], [])


GOOD = {"summary": "Odoo will likely run out of memory within 6.4 minutes.",
        "likely_cause": "A memory leak: app_mem_ratio is 0.913, far above normal.",
        "evidence": ["app_mem_ratio is 0.913 (normal 0.45-0.52)", "risk score 0.82"],
        "impact": "Users will lose sessions when the worker is killed.",
        "actions": ["Find the request using memory", "Restart Odoo in a quiet period"], "confidence": "high"}


def test_validator_accepts_faithful_explanation(facts):
    assert validate(GOOD, facts) == []


def test_validator_rejects_invented_numbers_and_signals(facts):
    bad = dict(GOOD, likely_cause="CPU at 97% on cpu_steal_time.")
    problems = validate(bad, facts)
    assert any("numbers not in the fact sheet" in p for p in problems)
    assert any("unknown signal names" in p for p in problems)


def test_template_explanation_is_valid(facts):
    assert validate(template_explanation(facts), facts) == []


class FakeClient:
    model = "fake"

    def __init__(self, answers):
        self.answers = list(answers)

    def available(self):
        return True

    def embed(self, texts):
        raise RuntimeError("no embeddings")      # forces TF-IDF retrieval

    def chat_json(self, system, user, schema):
        return self.answers.pop(0), {"latency_s": 0.1, "model": "fake"}


def _explain(answers):
    p = load_profile()
    ex = Explainer(p, client=FakeClient(answers))
    pred = {"risk": 0.82, "p_failure": 0.77, "anomaly": 0.91, "tte_min": 6.4, "tte_signal": "app_mem_ratio",
            "alert": True, "components": {"application": 0.82}}
    drivers = [{"signal": "app_mem_ratio", "value": 0.913, "normal_low": 0.45, "normal_high": 0.52,
                "trend_per_min": 0.021, "contribution": 1.2}]
    return ex.explain(pred, drivers, ["virtual memory limit reached"])


def test_explainer_accepts_good_llm_answer():
    r = _explain([GOOD])
    assert r["meta"]["source"] == "llm" and r["meta"]["attempts"] == 1
    assert r["meta"]["runbook"][0] == "memory-exhaustion.md"


def test_explainer_retries_then_succeeds():
    bad = dict(GOOD, summary="Memory at 99.9 percent.")
    r = _explain([bad, GOOD])
    assert r["meta"]["source"] == "llm" and r["meta"]["attempts"] == 2


def test_explainer_falls_back_to_template():
    bad = dict(GOOD, summary="Memory at 99.9 percent.")
    r = _explain([bad, bad])
    assert r["meta"]["source"] == "template" and r["meta"]["problems"]


# ------------------------------------------------------------------ end to end (synthetic data)
@pytest.mark.slow
def test_end_to_end_training_on_synthetic(tmp_path):
    import subprocess
    data = tmp_path / "SYNTHETIC_small.parquet"
    subprocess.run([sys.executable, str(ROOT / "training/synthetic.py"), "--runs", "40", "--out", str(data)], check=True)
    from erpfail.pipeline import Predictor, all_signals, load_dataset, split_runs
    from erpfail.models.forecaster import Forecaster as F
    from training.train import train_predictor
    p = load_profile()
    df = load_dataset(data)
    signals = [s for s in all_signals(p) if s in df]
    split = split_runs(df)
    feats = Predictor(signals=signals, capacity=p.capacity, forecaster=F(p.capacity)).features(df[signals], groups=df["run_id"])
    cols = [c for c in feats.columns if c != "tte_signal"]
    pred, summary = train_predictor(p, df, split, feats, signals, cols, 3)
    assert 0 <= pred.fusion.threshold <= 1 and summary["failed_runs"] > 0
    feats_one, scores = pred.predict(df[signals].iloc[:90])
    assert scores["risk"].between(0, 1).all()
