"""The prediction pipeline: signals -> features -> models A, B, C -> fused risk.

A trained Predictor is saved as artifacts/model.joblib and used unchanged by the evaluation
script and the live/replay service, so every component sees identical computations.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import joblib
import numpy as np
import pandas as pd

from .features import build_features, signal_of
from .models.anomaly import AnomalyModel
from .models.classifier import FailureClassifier
from .models.forecaster import Forecaster
from .models.fusion import Fusion
from .profile import Profile

LABEL_COLS = ["run_id", "fault", "sudden", "fault_start", "failure_start", "fault_end",
              "phase", "label", "usable", "minutes_to_failure", "synthetic"]


def all_signals(profile: Profile) -> list[str]:
    sigs = list(profile.signal_names)
    if profile.log_lines:
        sigs.append("log_templates")
    return sigs


def log_signals(profile: Profile) -> set[str]:
    """Signals that come from logs (Loki) rather than metrics (Prometheus) - for hypothesis H3."""
    out = {s for s, spec in profile.signals.items() if spec.source == "loki"}
    if profile.log_lines:
        out.add("log_templates")
    return out


def load_dataset(path) -> pd.DataFrame:
    df = pd.read_parquet(path)
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    df = df.set_index("timestamp").sort_index()
    for c in ("fault_start", "failure_start", "fault_end"):
        df[c] = pd.to_datetime(df[c], utc=True)
    df["fault"] = df["fault"].fillna("NONE")
    if "synthetic" not in df:
        df["synthetic"] = False
    return df


def split_runs(df: pd.DataFrame, seed: int = 42, val: float = 0.2, test: float = 0.2) -> dict[str, list[str]]:
    """Whole runs go to train / validation / test, stratified by fault type.

    A fault type with three or more runs is split by the val/test shares. With only two
    runs, one goes to training and the other is held out; the held-out runs alternate
    between test and validation, separately for fault types that ended in a failure and
    for those that did not (fault-free runs first, so the test set measures false alarms).
    """
    rng = np.random.default_rng(seed)
    runs = df.groupby("run_id").agg(fault=("fault", "first"), fails=("label", "max"))
    out = {"train": [], "val": [], "test": []}
    held = []
    for fault, g in runs.groupby("fault"):
        ids = list(g.index)
        rng.shuffle(ids)
        n = len(ids)
        if n >= 3:
            n_test = max(1, int(round(n * test)))
            n_val = max(1, int(round(n * val)))
            out["test"] += ids[:n_test]
            out["val"] += ids[n_test:n_test + n_val]
            out["train"] += ids[n_test + n_val:]
        else:
            out["train"].append(ids[0])
            if n == 2:
                held.append((fault, ids[1], bool(g["fails"].max() > 0)))
    failing = sorted(h for h in held if h[2])
    quiet = sorted((h for h in held if not h[2]), key=lambda h: (h[0] != "NONE", h[0]))
    for group in (failing, quiet):
        for i, (_, run_id, _) in enumerate(group):
            out["test" if i % 2 == 0 else "val"].append(run_id)
    return out


@dataclass
class Predictor:
    signals: list[str]
    capacity: dict
    forecaster: Forecaster
    feature_cols: list[str] = field(default_factory=list)
    anomaly: AnomalyModel | None = None
    classifier: FailureClassifier | None = None
    fusion: Fusion = field(default_factory=Fusion)
    normal_stats: dict = field(default_factory=dict)   # signal -> {p5, p50, p95}
    info: dict = field(default_factory=dict)

    # ----------------------------------------------------------- features
    def features(self, signals_df: pd.DataFrame, groups: pd.Series | None = None) -> pd.DataFrame:
        """Features per minute. With `groups` (e.g. run_id) each group is computed on its own,
        so rolling windows never reach back into the previous experiment run."""
        if groups is not None:
            parts = [self.features(part) for _, part in signals_df.groupby(groups, sort=False)]
            return pd.concat(parts).reindex(signals_df.index)
        feats = build_features(signals_df[[c for c in self.signals if c in signals_df]].copy(), self.signals)
        fore = self.forecaster.transform(signals_df)
        return pd.concat([feats, fore], axis=1)

    def model_matrix(self, feats: pd.DataFrame) -> pd.DataFrame:
        return feats.reindex(columns=self.feature_cols)

    # ----------------------------------------------------------- scoring
    def score(self, feats: pd.DataFrame) -> pd.DataFrame:
        X = self.model_matrix(feats)
        out = pd.DataFrame(index=feats.index)
        out["p_failure"] = self.classifier.predict_proba(X) if self.classifier else 0.0
        out["anomaly"] = self.anomaly.score(X) if self.anomaly else 0.0
        out["tte_min"] = feats["tte_min"].to_numpy()
        out["tte_signal"] = feats["tte_signal"].to_numpy()
        out["risk"] = self.fusion.risk(out["p_failure"], out["anomaly"], out["tte_min"])
        return out

    def predict(self, signals_df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
        feats = self.features(signals_df)
        return feats, self.score(feats)

    # ----------------------------------------------------------- explanation input
    def drivers(self, feats_row: pd.DataFrame, signals_row: pd.Series, top: int = 5) -> list[dict]:
        """Top contributing signals for one minute, with current value and normal range."""
        if self.classifier is None:
            return []
        contrib = self.classifier.contributions(self.model_matrix(feats_row)).iloc[0]
        by_signal = contrib.groupby(contrib.index.map(signal_of)).sum()
        by_signal = by_signal[by_signal > 0].sort_values(ascending=False).head(top)
        out = []
        for sig, val in by_signal.items():
            if sig in ("tte_min", "tte_signal") or sig.startswith("tte"):
                continue
            best_feat = contrib[contrib.index.map(signal_of) == sig].idxmax()
            stats = self.normal_stats.get(sig, {})
            cur = signals_row.get(sig, np.nan)
            slope = feats_row.get(f"{sig}__slope15")
            out.append(dict(signal=sig, contribution=round(float(val), 3), feature=best_feat,
                            value=None if pd.isna(cur) else float(cur),
                            trend_per_min=None if slope is None or pd.isna(slope.iloc[0]) else float(slope.iloc[0]),
                            normal_low=stats.get("p5"), normal_high=stats.get("p95")))
        return out

    def save(self, path):
        joblib.dump(self, path)

    @staticmethod
    def load(path) -> "Predictor":
        return joblib.load(path)


def normal_statistics(df: pd.DataFrame, signals: list[str]) -> dict:
    normal = df[df["phase"] == "normal"]
    stats = {}
    for s in signals:
        if s in normal and normal[s].notna().any():
            q = normal[s].quantile([0.05, 0.5, 0.95])
            stats[s] = {"p5": round(float(q[0.05]), 4), "p50": round(float(q[0.5]), 4),
                        "p95": round(float(q[0.95]), 4)}
    return stats
