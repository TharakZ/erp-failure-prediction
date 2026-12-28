"""Exports the ERP-Fail dataset from Prometheus + Loki using the fault runner's labels.

    python training/export_history.py --labels data/labels.csv --out data/erp_fail.parquet

Run it after each batch of experiments (Prometheus keeps 30 days). Re-running rebuilds the
whole file. Output: one row per minute per run with every profile signal, log_templates,
and the label columns from erpfail.labels. Raw error/warning lines go to
data/log_samples.parquet (used for LLM explanations when replaying runs).
"""
import argparse
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from erpfail import ARTIFACTS  # noqa: E402
from erpfail.collector import Collector  # noqa: E402
from erpfail.labels import label_run  # noqa: E402
from erpfail.logs import TemplateCounter  # noqa: E402
from erpfail.profile import load_profile  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--labels", default="data/labels.csv")
    ap.add_argument("--out", default="data/erp_fail.parquet")
    ap.add_argument("--profile", default=None)
    args = ap.parse_args()

    profile = load_profile(args.profile)
    collector = Collector(profile)
    state = ARTIFACTS / "drain3_state.bin"
    state.unlink(missing_ok=True)  # rebuild templates from scratch, in time order
    templates = TemplateCounter(state)

    labels = pd.read_csv(args.labels, dtype=str).fillna("")
    labels = labels.sort_values("run_start")
    frames, samples = [], []
    for _, row in labels.iterrows():
        try:
            df, lines = collector.collect_range(row["run_start"], row["run_end"], templates, with_lines=True)
            frames.append(label_run(df, row.to_dict()))
            samples += [(t, row["run_id"], line[:400]) for t, line in lines[:3000]]
            missing = [c for c in profile.signal_names if df[c].isna().all()]
            note = f"  (no data: {', '.join(missing)})" if missing else ""
            print(f"ok   {row['run_id']}  {len(df)} min{note}")
        except Exception as e:
            print(f"FAIL {row['run_id']}: {e}")
    if not frames:
        sys.exit("Nothing exported. Is Prometheus reachable, and does labels.csv have runs?")
    data = pd.concat(frames).sort_index()
    data["synthetic"] = False
    data.reset_index().to_parquet(args.out, index=False)
    pd.DataFrame(samples, columns=["timestamp", "run_id", "line"]).to_parquet(
        Path(args.out).with_name("log_samples.parquet"), index=False)

    usable = data[data["usable"]]
    per_fault = labels.assign(failed=labels["failure_start"] != "").groupby("fault")["failed"].agg(["sum", "count"])
    print(f"\nRuns: {data['run_id'].nunique()}   minutes: {len(data)}   usable: {len(usable)}")
    print(f"Positive minutes: {int(usable['label'].sum())} ({usable['label'].mean():.1%})")
    print(f"Drain3 templates learned: {templates.n_templates}")
    print("Failures per fault (failed / runs):")
    print(per_fault.rename(columns={"sum": "failed", "count": "runs"}).to_string())
    miss = usable[profile.signal_names].isna().mean().sort_values(ascending=False)
    miss = miss[miss > 0.2]
    if len(miss):
        print("\nWARNING - signals missing in >20% of minutes (fix the query in the profile):")
        print(miss.map("{:.0%}".format).to_string())


if __name__ == "__main__":
    main()
