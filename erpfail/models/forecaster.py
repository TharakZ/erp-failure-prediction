"""Model A: resource-exhaustion forecaster.

Holt's linear trend method (the non-seasonal form of Holt-Winters; Hyndman and
Athanasopoulos, 2021) smooths each capacity signal and projects its trend forward. The output
is the number of minutes until the signal reaches its limit (capped at HORIZON_CAP, meaning
"not within the forecast horizon"). Seasonality is not modelled: experiment runs are far
shorter than any daily cycle.
"""
import numpy as np
import pandas as pd

from ..features import segments

HORIZON_CAP = 120.0  # minutes


def holt(x: np.ndarray, alpha: float, beta: float):
    """Level and trend arrays. Missing values keep the previous state."""
    n = len(x)
    level, trend = np.full(n, np.nan), np.full(n, np.nan)
    lv = tr = None
    for t in range(n):
        v = x[t]
        if np.isnan(v):
            if lv is not None:
                lv = lv + tr
        elif lv is None:
            lv, tr = v, 0.0
        else:
            prev = lv
            lv = alpha * v + (1 - alpha) * (lv + tr)
            tr = beta * (lv - prev) + (1 - beta) * tr
        if lv is not None:
            level[t], trend[t] = lv, tr
    return level, trend


def minutes_to_limit(level, trend, limit):
    with np.errstate(divide="ignore", invalid="ignore"):
        m = np.where(trend > 1e-6, (limit - level) / trend, HORIZON_CAP)
    m = np.where(level >= limit, 0.0, m)
    m = np.where(np.isnan(level), HORIZON_CAP, m)
    return np.clip(m, 0.0, HORIZON_CAP)


class Forecaster:
    def __init__(self, capacity: dict[str, dict], alpha: float = 0.5, beta: float = 0.2):
        self.capacity = capacity
        self.alpha, self.beta = alpha, beta

    def transform(self, df: pd.DataFrame) -> pd.DataFrame:
        """Columns tte__<signal> for each capacity signal, tte_min and tte_signal."""
        df = df.sort_index()
        out = pd.DataFrame(index=df.index)
        seg = segments(df.index)
        for sig, spec in self.capacity.items():
            col = np.full(len(df), HORIZON_CAP)
            if sig in df:
                x = df[sig].astype(float).to_numpy()
                for s in np.unique(seg):
                    m = seg == s
                    lv, tr = holt(x[m], self.alpha, self.beta)
                    col[m] = minutes_to_limit(lv, tr, spec["limit"])
            out[f"tte__{sig}"] = col
        cols = [c for c in out.columns if c.startswith("tte__")]
        out["tte_min"] = out[cols].min(axis=1) if cols else HORIZON_CAP
        out["tte_signal"] = out[cols].idxmin(axis=1).str.removeprefix("tte__") if cols else ""
        return out

    def project(self, series: pd.Series, minutes: int = 60) -> list[tuple[pd.Timestamp, float]]:
        """Forecast path for the dashboard: (time, value) for the next `minutes`."""
        x = series.astype(float).to_numpy()
        if len(x) == 0 or np.all(np.isnan(x)):
            return []
        lv, tr = holt(x, self.alpha, self.beta)
        last_t = series.index[-1]
        return [(last_t + pd.Timedelta(minutes=h), float(lv[-1] + h * tr[-1])) for h in range(0, minutes + 1, 5)]
