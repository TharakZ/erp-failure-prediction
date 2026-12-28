"""Ground-truth labelling of one-minute samples (the rule stated in the methodology).

label = 1        the fault has started AND a failure starts within the next HORIZON minutes
phase            normal | fault | failure | recovery
usable = True    the minute may be used for training and alert evaluation:
                 everything before the failure (or before the fault ends, if nothing failed).
                 Failure and recovery minutes are excluded: the model must predict, not detect.
"""
import pandas as pd

HORIZON_MIN = 30

LABEL_COLUMNS = ["run_id", "fault", "sudden", "fault_start", "failure_start", "fault_end",
                 "phase", "label", "usable", "minutes_to_failure"]


def _ts(v):
    if v is None or (isinstance(v, float) and pd.isna(v)) or v == "":
        return None
    return pd.Timestamp(v).tz_convert("UTC") if pd.Timestamp(v).tzinfo else pd.Timestamp(v, tz="UTC")


def label_run(df: pd.DataFrame, row: dict, horizon: int = HORIZON_MIN) -> pd.DataFrame:
    """Adds the label columns to the minutes of one run (index = UTC timestamps)."""
    out = df.copy()
    t = out.index
    fault_start, failure, fault_end = _ts(row.get("fault_start")), _ts(row.get("failure_start")), _ts(row.get("fault_end"))
    out["run_id"] = row["run_id"]
    out["fault"] = row.get("fault", "NONE") or "NONE"
    out["sudden"] = int(row.get("sudden", 0) or 0)
    out["fault_start"], out["failure_start"], out["fault_end"] = fault_start, failure, fault_end

    phase = pd.Series("normal", index=t)
    if fault_start is not None:
        phase[t >= fault_start] = "fault"
    if failure is not None:
        phase[t >= failure] = "failure"
    end_of_fault = fault_end or failure
    if end_of_fault is not None:
        phase[t > end_of_fault] = "recovery"
    out["phase"] = phase.values

    out["label"] = 0
    out["minutes_to_failure"] = float("nan")
    if failure is not None:
        mins = (failure - t).total_seconds() / 60.0
        out["minutes_to_failure"] = pd.Series(mins, index=t).where(mins > 0).values
        positive = (mins > 0) & (mins <= horizon) & (t >= fault_start)
        out.loc[positive, "label"] = 1
    out["usable"] = out["phase"].isin(["normal", "fault"])
    return out
