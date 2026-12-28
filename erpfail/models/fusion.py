"""Fusion of the three models into one risk score, and the alert rule.

    R = w1 * P(failure) + w2 * anomaly score + w3 * (1 - min(1, minutes to exhaustion / 30))

An alert starts when R stays at or above the threshold for `consecutive` minutes and ends
when it stays below for the same number of minutes. Weights and threshold are tuned on the
validation runs only.
"""
from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..features import segments


def exhaustion_score(tte_min) -> np.ndarray:
    return 1.0 - np.minimum(1.0, np.asarray(tte_min, dtype=float) / 30.0)


@dataclass
class Fusion:
    w_clf: float = 0.6
    w_anom: float = 0.2
    w_fore: float = 0.2
    threshold: float = 0.5
    consecutive: int = 3

    def risk(self, p, s, tte_min) -> np.ndarray:
        r = self.w_clf * np.asarray(p) + self.w_anom * np.asarray(s) + self.w_fore * exhaustion_score(tte_min)
        return np.clip(r, 0.0, 1.0)

    def alerts(self, risk: pd.Series) -> pd.Series:
        return alert_state(risk, self.threshold, self.consecutive)


def alert_state(score: pd.Series, threshold: float, consecutive: int = 3) -> pd.Series:
    """Boolean alert state with on/off hysteresis of `consecutive` minutes, per time segment."""
    score = score.sort_index()
    above = (score.to_numpy() >= threshold)
    out = np.zeros(len(score), dtype=bool)
    seg = segments(score.index)
    on, run_up, run_down, prev_seg = False, 0, 0, None
    for i in range(len(score)):
        if seg[i] != prev_seg:
            on, run_up, run_down, prev_seg = False, 0, 0, seg[i]
        if above[i]:
            run_up, run_down = run_up + 1, 0
        else:
            run_up, run_down = 0, run_down + 1
        if not on and run_up >= consecutive:
            on = True
        elif on and run_down >= consecutive:
            on = False
        out[i] = on
    return pd.Series(out, index=score.index)
