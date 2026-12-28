"""Model B: anomaly detector.

An Isolation Forest (Liu, Ting and Zhou, 2008) is trained only on minutes of normal operation,
so it needs no failure labels and can flag fault types it has never seen. Its raw score is
mapped to 0..1: the share of normal training minutes that looked less anomalous.
"""
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest


class AnomalyModel:
    def __init__(self, n_estimators: int = 200, random_state: int = 42):
        self.model = IsolationForest(n_estimators=n_estimators, max_samples=256,
                                     contamination="auto", random_state=random_state, n_jobs=-1)
        self.columns: list[str] = []
        self.medians: pd.Series | None = None
        self.reference: np.ndarray | None = None

    def _prep(self, X: pd.DataFrame) -> np.ndarray:
        return X.reindex(columns=self.columns).fillna(self.medians).fillna(0.0).to_numpy(dtype=float)

    def fit(self, X_normal: pd.DataFrame):
        self.columns = list(X_normal.columns)
        self.medians = X_normal.median(numeric_only=True)
        Z = self._prep(X_normal)
        self.model.fit(Z)
        self.reference = np.sort(-self.model.score_samples(Z))
        return self

    def score(self, X: pd.DataFrame) -> np.ndarray:
        raw = -self.model.score_samples(self._prep(X))
        return np.searchsorted(self.reference, raw, side="right") / len(self.reference)
