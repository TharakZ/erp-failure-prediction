"""Collects ERP signals from Prometheus and Loki at one-minute resolution.

The same function (collect_range) is used to export training history and, every minute,
to collect live data, so features are always computed from identically collected data.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone

import httpx
import pandas as pd

from .profile import Profile

STEP = 60  # seconds


def to_ts(t) -> pd.Timestamp:
    t = pd.Timestamp(t)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


def floor_minute(t) -> pd.Timestamp:
    return to_ts(t).floor("min")


def _series(values, name) -> pd.Series:
    if not values:
        return pd.Series(dtype="float64", name=name)
    idx = pd.to_datetime([float(v[0]) for v in values], unit="s", utc=True).round("min")
    vals = pd.to_numeric(pd.Series([v[1] for v in values]), errors="coerce").to_numpy()
    s = pd.Series(vals, index=idx, name=name)
    return s[~s.index.duplicated(keep="last")]


class Collector:
    def __init__(self, profile: Profile, timeout: float = 30.0, retries: int = 2):
        self.p = profile
        self.http = httpx.Client(timeout=timeout)
        self.retries = retries
        self.errors: dict[str, str] = {}

    def _get(self, url, params):
        last = None
        for attempt in range(self.retries + 1):
            try:
                r = self.http.get(url, params=params)
                r.raise_for_status()
                return r.json()
            except Exception as e:  # network blip or query error
                last = e
                time.sleep(0.5 * (attempt + 1))
        raise last

    # ------------------------------------------------------------ Prometheus
    def prom_range(self, query, start, end, name) -> pd.Series:
        data = self._get(f"{self.p.prometheus_url}/api/v1/query_range", {
            "query": query, "start": start.timestamp(), "end": end.timestamp(), "step": STEP})
        result = data["data"]["result"]
        return _series(result[0]["values"] if result else [], name)

    # ------------------------------------------------------------ Loki
    def loki_metric_range(self, query, start, end, name) -> pd.Series:
        data = self._get(f"{self.p.loki_url}/loki/api/v1/query_range", {
            "query": query, "start": int(start.timestamp() * 1e9), "end": int(end.timestamp() * 1e9),
            "step": f"{STEP}s"})
        result = data["data"]["result"]
        return _series(result[0]["values"] if result else [], name)

    def loki_lines(self, query, start, end, limit=5000) -> list[tuple[pd.Timestamp, str]]:
        """Raw log lines in [start, end], paging forward in time."""
        out, cursor = [], int(start.timestamp() * 1e9)
        end_ns = int(end.timestamp() * 1e9)
        while cursor < end_ns:
            data = self._get(f"{self.p.loki_url}/loki/api/v1/query_range", {
                "query": query, "start": cursor, "end": end_ns, "limit": limit, "direction": "forward"})
            batch = [(int(ts), line) for stream in data["data"]["result"] for ts, line in stream["values"]]
            if not batch:
                break
            batch.sort()
            out += [(pd.Timestamp(ts, unit="ns", tz="UTC"), line) for ts, line in batch]
            if len(batch) < limit:
                break
            cursor = batch[-1][0] + 1
        return out

    # ------------------------------------------------------------ all signals
    def collect_range(self, start, end, templates=None, with_lines=False):
        """DataFrame (one row per minute in [start, end]) with one column per signal.

        templates: a logs.TemplateCounter to add the log_templates column.
        with_lines: also return the raw error/warning lines (for explanations).
        """
        start, end = floor_minute(start), floor_minute(end)
        cols, self.errors = [], {}
        for sig in self.p.signals.values():
            try:
                fn = self.prom_range if sig.source == "prometheus" else self.loki_metric_range
                s = fn(sig.query, start, end, sig.name)
            except Exception as e:
                self.errors[sig.name] = str(e)[:200]
                s = pd.Series(dtype="float64", name=sig.name)
            cols.append(s)
        index = pd.date_range(start, end, freq="min", tz="UTC")
        df = pd.concat(cols, axis=1).reindex(index) if cols else pd.DataFrame(index=index)
        for sig in self.p.signals.values():
            if sig.fill is not None:
                df[sig.name] = df[sig.name].fillna(sig.fill)
        lines = []
        if self.p.log_lines and (templates is not None or with_lines):
            try:
                lines = self.loki_lines(self.p.log_lines["query"], start, end + pd.Timedelta(seconds=59))
            except Exception as e:
                self.errors["log_lines"] = str(e)[:200]
        if templates is not None:
            df["log_templates"] = templates.per_minute(lines).reindex(index).fillna(0.0)
        df.index.name = "timestamp"
        return (df, lines) if with_lines else df

    def collect_latest(self, templates=None, now=None):
        """The last complete minute, plus recent raw lines, for live prediction."""
        now = floor_minute(now or datetime.now(timezone.utc)) - pd.Timedelta(minutes=1)
        df, lines = self.collect_range(now - pd.Timedelta(minutes=1), now, templates, with_lines=True)
        return df.iloc[[-1]], lines
