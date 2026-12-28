"""SYNTHETIC data generator - FOR TESTING THE SOFTWARE ONLY.

    python training/synthetic.py --runs 120 --out data/SYNTHETIC_test_dataset.parquet

Produces a dataset with exactly the same columns as training/export_history.py, using
hand-written fault patterns, so the whole pipeline (training, evaluation, API, dashboard)
can be run before real experiments exist.

!!! NEVER report results computed from this data in the dissertation. !!!
Every row carries synthetic=True and the training/evaluation scripts print a warning.
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from erpfail.labels import label_run  # noqa: E402

FAULTS = ["F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8"]
LOG_LINES = {
    "F1": "ERROR erp odoo.service.server: Worker (1234) virtual memory limit (812345678 > 805306368) reached.",
    "F2": "WARNING erp odoo.service.server: Worker (1234) CPU time limit (60) reached.",
    "F3": "ERROR erp odoo.sql_db: Connection to the database failed: FATAL: sorry, too many clients already",
    "F4": "ERROR erp odoo.sql_db: bad query: could not obtain lock on row in relation \"sale_order\"",
    "F5": "ERROR erp odoo.addons.base.models.ir_attachment: _file_write: OSError: [Errno 28] No space left on device",
    "F6": "WARNING erp odoo.http: request took 8.4 seconds: /web/dataset/call_kw/sale.order/search_read",
    "F7": "INFO erp odoo.service.server: Initiating shutdown",
    "F8": "WARNING erp odoo.models: Large export of 5000 records on sale.order.line",
}


def baseline(n, rng, t0):
    """Normal ERP behaviour with a slow load wave and noise."""
    phase = (np.arange(n) + t0) / 120 * 2 * np.pi
    load = 0.55 + 0.35 * np.clip(np.sin(phase), 0, None) + rng.normal(0, 0.05, n)
    load = np.clip(load, 0.15, 1.1)
    d = {
        "app_cpu_cores": 0.25 + 0.35 * load + rng.normal(0, 0.03, n),
        "app_mem_ratio": 0.42 + 0.08 * load + rng.normal(0, 0.01, n),
        "app_disk_ratio": 0.18 + rng.normal(0, 0.003, n),
        "app_restarts": np.zeros(n),
        "app_probe_seconds": 0.05 + 0.04 * load + np.abs(rng.normal(0, 0.01, n)),
        "app_probe_success": np.ones(n),
        "app_requests": np.round(220 * load + rng.normal(0, 15, n)).clip(0),
        "app_5xx": rng.poisson(0.05, n).astype(float),
        "app_p95_seconds": 0.35 + 0.45 * load + np.abs(rng.normal(0, 0.06, n)),
        "db_conn_ratio": 0.18 + 0.12 * load + rng.normal(0, 0.015, n),
        "db_idle_in_tx": rng.poisson(0.3, n).astype(float),
        "db_locks": np.round(8 + 14 * load + rng.normal(0, 2, n)).clip(0),
        "db_longest_tx_seconds": np.abs(rng.normal(0.4, 0.3, n)),
        "db_deadlocks_rate": np.zeros(n),
        "node_cpu_busy": 0.30 + 0.25 * load + rng.normal(0, 0.03, n),
        "node_mem_used_ratio": 0.62 + 0.05 * load + rng.normal(0, 0.01, n),
        "log_errors": rng.poisson(0.1, n).astype(float),
        "log_warnings": rng.poisson(0.6, n).astype(float),
        "log_db_errors": np.zeros(n),
        "log_memory_errors": np.zeros(n),
        "log_timeouts": rng.poisson(0.05, n).astype(float),
        "log_templates": rng.poisson(0.5, n).astype(float),
    }
    return pd.DataFrame(d)


def ramp(k, total):
    return np.clip(np.arange(k) / max(total, 1), 0, 1)


def make_run(fault, rng, start, t0, normal_min=30):
    """One run: normal period, fault until failure (or 25 min), 2 failed minutes, recovery."""
    if fault == "NONE":
        n = 60
        df = baseline(n, rng, t0)
        idx = pd.date_range(start, periods=n, freq="min", tz="UTC")
        df.index = idx
        row = dict(run_id=f"{start:%Y%m%dT%H%M%S}_NONE", fault="NONE", sudden=0,
                   fault_start="", failure_start="", fault_end="")
        return df, row

    dur = {"F1": rng.integers(8, 21), "F2": rng.integers(10, 22), "F3": rng.integers(8, 18),
           "F4": rng.integers(10, 22), "F5": rng.integers(10, 24), "F6": rng.integers(10, 22),
           "F7": rng.integers(1, 11), "F8": rng.integers(12, 24)}[fault]
    fails = rng.random() > (0.35 if fault == "F8" else 0.1)
    fault_len = int(dur) if fails else 25
    n = normal_min + fault_len + 2 + 8
    df = baseline(n, rng, t0)
    f0, f1 = normal_min, normal_min + fault_len           # fault window [f0, f1)
    k = fault_len
    r = ramp(k, dur)
    sl = slice(f0, f1)
    if fault == "F1":
        df.iloc[sl, df.columns.get_loc("app_mem_ratio")] += r * 0.58 * (1 if fails else 0.75)
        df.iloc[sl, df.columns.get_loc("log_memory_errors")] += (r > 0.85) * rng.poisson(2, k)
        df.iloc[sl, df.columns.get_loc("app_p95_seconds")] *= 1 + r * 0.5
    elif fault == "F2":
        df.iloc[sl, df.columns.get_loc("app_cpu_cores")] = np.minimum(1.0, df.iloc[sl, df.columns.get_loc("app_cpu_cores")] + r * 0.6)
        df.iloc[sl, df.columns.get_loc("app_p95_seconds")] += (r ** 2) * 11
        df.iloc[sl, df.columns.get_loc("log_timeouts")] += (r > 0.6) * rng.poisson(3, k)
    elif fault == "F3":
        df.iloc[sl, df.columns.get_loc("db_conn_ratio")] += r * 0.85
        df.iloc[sl, df.columns.get_loc("log_db_errors")] += (r > 0.85) * rng.poisson(4, k)
    elif fault == "F4":
        df.iloc[sl, df.columns.get_loc("db_longest_tx_seconds")] += r * 55
        df.iloc[sl, df.columns.get_loc("db_locks")] += r * 60
        df.iloc[sl, df.columns.get_loc("db_idle_in_tx")] += np.round(r * 3)
        df.iloc[sl, df.columns.get_loc("app_p95_seconds")] += (r ** 1.5) * 10
        df.iloc[sl, df.columns.get_loc("log_db_errors")] += (r > 0.5) * rng.poisson(2, k)
    elif fault == "F5":
        df.iloc[sl, df.columns.get_loc("app_disk_ratio")] += r * 0.85
        df.iloc[sl, df.columns.get_loc("log_errors")] += (r > 0.9) * rng.poisson(3, k)
    elif fault == "F6":
        df.iloc[sl, df.columns.get_loc("app_p95_seconds")] += r * 11
        df.iloc[sl, df.columns.get_loc("app_probe_seconds")] += r * 1.5
        df.iloc[sl, df.columns.get_loc("log_warnings")] += (r > 0.4) * rng.poisson(4, k)
    elif fault == "F8":
        df.iloc[sl, df.columns.get_loc("app_cpu_cores")] = np.minimum(1.0, df.iloc[sl, df.columns.get_loc("app_cpu_cores")] + 0.3 + r * 0.3)
        df.iloc[sl, df.columns.get_loc("app_p95_seconds")] += r * (11 if fails else 4)
        df.iloc[sl, df.columns.get_loc("db_locks")] += 25 + r * 20
        df.iloc[sl, df.columns.get_loc("app_mem_ratio")] += r * 0.12
    if fault != "F7":
        df.iloc[sl, df.columns.get_loc("log_errors")] += (r > 0.7) * rng.poisson(2, k)
        df.iloc[sl, df.columns.get_loc("log_templates")] += (r > 0.7) * rng.integers(1, 4, k)
    # failure and recovery
    if fails:
        fail_sl = slice(f1, f1 + 2)
        df.iloc[fail_sl, df.columns.get_loc("app_probe_success")] = 0
        df.iloc[fail_sl, df.columns.get_loc("app_5xx")] += 40
        df.iloc[fail_sl, df.columns.get_loc("log_errors")] += 25
        df.iloc[fail_sl, df.columns.get_loc("log_templates")] += 4
        if fault in ("F1", "F5", "F7"):
            df.loc[f1:, "app_restarts"] = 1
            df.loc[f1:, "app_mem_ratio"] = 0.40 + rng.normal(0, 0.01, n - f1)
            df.loc[f1:, "app_disk_ratio"] = 0.18
    df = df.clip(lower=0)
    df["app_mem_ratio"] = df["app_mem_ratio"].clip(upper=1.0)
    df["app_disk_ratio"] = df["app_disk_ratio"].clip(upper=1.0)
    df["db_conn_ratio"] = df["db_conn_ratio"].clip(upper=1.0)
    idx = pd.date_range(start, periods=n, freq="min", tz="UTC")
    df.index = idx
    row = dict(run_id=f"{start:%Y%m%dT%H%M%S}_{fault}", fault=fault, sudden=int(fault == "F7"),
               fault_start=str(idx[f0]), failure_start=str(idx[f1]) if fails else "",
               fault_end=str(idx[min(f1 + 1, n - 1)]) if fails else str(idx[f1 - 1]))
    return df, row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=120)
    ap.add_argument("--none-share", type=float, default=0.15)
    ap.add_argument("--out", default="data/SYNTHETIC_test_dataset.parquet")
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()
    rng = np.random.default_rng(args.seed)
    n_none = int(round(args.runs * args.none_share))
    plan = (FAULTS * (args.runs // len(FAULTS) + 1))[: args.runs - n_none] + ["NONE"] * n_none
    rng.shuffle(plan)
    t = pd.Timestamp("2026-12-23 00:00", tz="UTC")
    frames, samples, t0 = [], [], 0
    for fault in plan:
        df, row = make_run(fault, rng, t, t0)
        lab = label_run(df, row)
        frames.append(lab)
        if fault != "NONE":
            bad = lab.index[(lab["phase"] == "fault") & (lab["log_errors"] > 0)]
            for ts in bad[-6:]:
                samples.append((ts, row["run_id"], f"{ts:%Y-%m-%d %H:%M:%S},000 42 {LOG_LINES[fault]}"))
        t = df.index[-1] + pd.Timedelta(minutes=1)
        t0 += len(df)
    data = pd.concat(frames)
    data["synthetic"] = True
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    data.reset_index(names="timestamp").to_parquet(out, index=False)
    pd.DataFrame(samples, columns=["timestamp", "run_id", "line"]).to_parquet(
        out.with_name("SYNTHETIC_log_samples.parquet"), index=False)
    print(f"SYNTHETIC test data: {len(plan)} runs, {len(data)} minutes -> {out}")
    print("For testing the software only. Do not report these results.")


if __name__ == "__main__":
    main()
