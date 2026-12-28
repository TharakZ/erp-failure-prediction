"""Model C: supervised failure classifier.

LightGBM (Ke et al., 2017) estimates the probability that a failure starts within the next
30 minutes. Probabilities are calibrated with isotonic regression on the validation runs, and
each prediction is explained by SHAP contributions (Lundberg and Lee, 2017) computed by
LightGBM itself (pred_contrib=True).
"""
import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.isotonic import IsotonicRegression

PARAMS = dict(objective="binary", learning_rate=0.05, num_leaves=31, min_child_samples=20,
              feature_fraction=0.8, bagging_fraction=0.8, bagging_freq=1, lambda_l2=1.0,
              verbose=-1, seed=42, num_threads=2)


class FailureClassifier:
    def __init__(self, params: dict | None = None):
        self.params = {**PARAMS, **(params or {})}
        self.booster: lgb.Booster | None = None
        self.calibrator: IsotonicRegression | None = None
        self.columns: list[str] = []

    def fit(self, X_train, y_train, X_val, y_val, rounds: int = 600):
        self.columns = list(X_train.columns)
        pos = max(1, int(y_train.sum()))
        params = {**self.params, "scale_pos_weight": max(1.0, (len(y_train) - pos) / pos)}
        dtrain = lgb.Dataset(X_train, y_train)
        dval = lgb.Dataset(X_val.reindex(columns=self.columns), y_val, reference=dtrain)
        self.booster = lgb.train(params, dtrain, num_boost_round=rounds, valid_sets=[dval],
                                 callbacks=[lgb.early_stopping(50, verbose=False)])
        raw_val = self.raw(X_val)
        self.calibrator = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0)
        self.calibrator.fit(raw_val, y_val)
        return self

    def raw(self, X: pd.DataFrame) -> np.ndarray:
        return self.booster.predict(X.reindex(columns=self.columns), num_iteration=self.booster.best_iteration)

    def predict_proba(self, X: pd.DataFrame) -> np.ndarray:
        raw = self.raw(X)
        return self.calibrator.predict(raw) if self.calibrator is not None else raw

    def contributions(self, X: pd.DataFrame) -> pd.DataFrame:
        """SHAP contributions per feature (log-odds), one row per sample."""
        c = self.booster.predict(X.reindex(columns=self.columns), pred_contrib=True,
                                 num_iteration=self.booster.best_iteration)
        return pd.DataFrame(c[:, :-1], index=X.index, columns=self.columns)

    def importance(self, top: int = 20) -> pd.Series:
        imp = pd.Series(self.booster.feature_importance("gain"), index=self.columns)
        return (imp / imp.sum()).sort_values(ascending=False).head(top)
