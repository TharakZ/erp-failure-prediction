"""Event-level evaluation of alerting, as defined in the methodology.

For each run (one fault injection, or a fault-free run):
  detected        an alert episode STARTS between fault start and failure start (failed runs)
  lead time       minutes from the first such alert to the failure
  false alarm     an alert episode that starts in a normal period (before any fault)
Alerts starting after a failure, or in runs where the fault never caused a failure, are not
counted either way; they are reported separately as `other_alerts`.

  precision = detected / (detected + false alarms)
  recall    = detected / failed runs
"""
import numpy as np
import pandas as pd

from .models.fusion import alert_state


def episode_starts(alert: pd.Series) -> pd.Series:
    a = alert.astype(bool)
    return a & ~a.shift(1, fill_value=False)


def per_run(df: pd.DataFrame, alert_col: str) -> pd.DataFrame:
    """One row per run. df needs run_id, fault, sudden, phase, fault_start, failure_start, alert_col."""
    rows = []
    for run_id, g in df.sort_index().groupby("run_id", sort=False):
        starts = episode_starts(g[alert_col])
        start_times = g.index[starts.to_numpy()]
        failure = g["failure_start"].iloc[0]
        fault_start = g["fault_start"].iloc[0]
        failed = failure is not None and not pd.isna(failure)
        normal_starts = [t for t in start_times if g.loc[t, "phase"] == "normal"]
        detected, lead = False, np.nan
        if failed:
            hits = [t for t in start_times if fault_start <= t < failure]
            if hits:
                detected, lead = True, (failure - hits[0]).total_seconds() / 60.0
        rows.append(dict(run_id=run_id, fault=g["fault"].iloc[0], sudden=int(g["sudden"].iloc[0]),
                         failed=failed, detected=detected, lead_min=lead,
                         false_alarms=len(normal_starts),
                         other_alerts=len(start_times) - len(normal_starts) - int(detected),
                         normal_minutes=int((g["phase"] == "normal").sum())))
    return pd.DataFrame(rows)


def summarise(runs: pd.DataFrame, include_sudden: bool = True) -> dict:
    r = runs if include_sudden else runs[runs["sudden"] == 0]
    failed = r[r["failed"]]
    tp = int(failed["detected"].sum())
    fn = int(len(failed) - tp)
    fp = int(r["false_alarms"].sum())
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    normal_days = r["normal_minutes"].sum() / 1440.0
    leads = failed.loc[failed["detected"], "lead_min"]
    return dict(failed_runs=int(len(failed)), detected=tp, missed=fn, false_alarms=fp,
                precision=precision, recall=recall, f1=f1,
                false_alarms_per_day=(fp / normal_days) if normal_days else float("nan"),
                lead_median=float(leads.median()) if len(leads) else float("nan"),
                lead_mean=float(leads.mean()) if len(leads) else float("nan"),
                lead_min=float(leads.min()) if len(leads) else float("nan"),
                lead_max=float(leads.max()) if len(leads) else float("nan"))


def evaluate_alerts(df: pd.DataFrame, alert: pd.Series, include_sudden: bool = True):
    d = df.copy()
    d["_alert"] = alert.reindex(d.index).fillna(False).astype(bool)
    runs = per_run(d, "_alert")
    return summarise(runs, include_sudden), runs


# ------------------------------------------------------------------ baseline B0
def baseline_alerts(df: pd.DataFrame, rules: list[dict]) -> pd.Series:
    """Static threshold alerting: any rule true for its `for_minutes` consecutive minutes."""
    df = df.sort_index()
    fired = pd.Series(False, index=df.index)
    for rule in rules:
        sig = rule["signal"]
        if sig not in df:
            continue
        x = df[sig]
        cond = (x > rule["value"]) if rule["op"] == ">" else (x < rule["value"])
        cond = cond.fillna(False).astype(float)
        fired |= alert_state(cond, 0.5, int(rule.get("for_minutes", 1)))
    return fired


def tune_threshold(df, score: pd.Series, consecutive: int = 3, grid=None, include_sudden=False):
    """Pick the alert threshold that maximises event-level F1 (ties: fewer false alarms)."""
    grid = grid if grid is not None else np.round(np.arange(0.2, 0.96, 0.025), 3)
    best = None
    for th in grid:
        summary, _ = evaluate_alerts(df, alert_state(score, th, consecutive), include_sudden)
        key = (round(summary["f1"], 6), -summary["false_alarms"], th)
        if best is None or key > best[0]:
            best = (key, th, summary)
    return best[1], best[2]
