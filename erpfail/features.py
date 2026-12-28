"""Feature engineering on one-minute signals.

For each signal and each window (5, 15, 60 minutes): mean, max, standard deviation and slope
(least-squares trend per minute), plus the current value. Restart counters become
"restarts in the last 5 minutes". Time-of-day features are deliberately NOT used: experiments
run at arbitrary hours, so they would only add spurious patterns.

The same function serves training (whole timeline) and live prediction (rolling buffer).
"""
import numpy as np
import pandas as pd

WINDOWS = (5, 15, 60)
COUNTERS = {"app_restarts"}          # cumulative counters -> increase over 5 minutes
SEGMENT_GAP = pd.Timedelta(minutes=5)  # a gap longer than this starts a new segment


def segments(index: pd.DatetimeIndex) -> np.ndarray:
    """Segment id per row: consecutive minutes belong to the same segment."""
    if len(index) == 0:
        return np.array([], dtype=int)
    gaps = np.r_[False, np.diff(index.values) > SEGMENT_GAP.to_timedelta64()]
    return np.cumsum(gaps)


def _rolling_slope(x: pd.Series, w: int) -> pd.Series:
    """Least-squares slope over the last w minutes (handles missing values)."""
    i = pd.Series(np.arange(len(x), dtype=float), index=x.index)
    valid = x.notna()
    xi = x.where(valid)
    ii = i.where(valid)
    mp = max(3, w // 3)
    n = valid.astype(float).rolling(w, min_periods=1).sum()
    sx = xi.rolling(w, min_periods=mp).sum()
    si = ii.rolling(w, min_periods=mp).sum()
    sxi = (xi * ii).rolling(w, min_periods=mp).sum()
    sii = (ii * ii).rolling(w, min_periods=mp).sum()
    denom = n * sii - si * si
    slope = (n * sxi - si * sx) / denom.replace(0, np.nan)
    return slope


def _segment_features(df: pd.DataFrame, signals: list[str]) -> pd.DataFrame:
    feats = {}
    for s in signals:
        x = df[s].astype(float)
        if s in COUNTERS:
            inc = x.diff().clip(lower=0).fillna(0)
            feats[f"{s}__5m"] = inc.rolling(5, min_periods=1).sum()
            feats[f"{s}__60m"] = inc.rolling(60, min_periods=1).sum()
            continue
        x = x.ffill(limit=3)
        feats[f"{s}__now"] = x
        for w in WINDOWS:
            r = x.rolling(w, min_periods=1)
            feats[f"{s}__mean{w}"] = r.mean()
            feats[f"{s}__max{w}"] = r.max()
            feats[f"{s}__std{w}"] = x.rolling(w, min_periods=3).std()
            feats[f"{s}__slope{w}"] = _rolling_slope(x, w)
    return pd.DataFrame(feats, index=df.index)


def build_features(df: pd.DataFrame, signals: list[str]) -> pd.DataFrame:
    """Features for every row of df (index = UTC minutes, sorted). Missing signals become NaN."""
    df = df.sort_index()
    for s in signals:
        if s not in df:
            df[s] = np.nan
    seg = segments(df.index)
    parts = [_segment_features(part, signals) for _, part in df.groupby(seg, sort=False)]
    return pd.concat(parts).reindex(df.index) if parts else pd.DataFrame(index=df.index)


def signal_of(feature: str) -> str:
    return feature.split("__", 1)[0]


def describe_feature(feature: str) -> str:
    sig, _, kind = feature.partition("__")
    names = {"now": "current value", "5m": "increase over 5 min", "60m": "increase over 60 min"}
    for k, label in (("mean", "average"), ("max", "maximum"), ("std", "variability"), ("slope", "trend per minute")):
        if kind.startswith(k):
            return f"{sig} {label} over {kind[len(k):]} min"
    return f"{sig} {names.get(kind, kind)}"
