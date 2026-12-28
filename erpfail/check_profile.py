"""Tests every query in the ERP profile against the live stack.

    python -m erpfail.check_profile [--minutes 15]

For each signal it prints how many of the last N minutes returned data and the latest value.
Fix any signal marked MISSING in config/profiles/<erp>.yaml before collecting data.
"""
import argparse
from datetime import datetime, timezone

import pandas as pd

from .collector import Collector
from .logs import TemplateCounter
from .profile import load_profile


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=int, default=15)
    ap.add_argument("--profile", default=None)
    args = ap.parse_args()
    p = load_profile(args.profile)
    c = Collector(p)
    end = datetime.now(timezone.utc)
    df = c.collect_range(end - pd.Timedelta(minutes=args.minutes), end, templates=TemplateCounter())
    print(f"Profile: {p.display_name}   Prometheus: {p.prometheus_url}   Loki: {p.loki_url}\n")
    bad = 0
    for col in df.columns:
        s = df[col]
        ok = s.notna().sum()
        status = "OK" if ok >= len(s) * 0.8 else ("PARTIAL" if ok else "MISSING")
        bad += status == "MISSING"
        last = s.dropna().iloc[-1] if ok else None
        err = f"  error: {c.errors[col]}" if col in c.errors else ""
        print(f"{status:8} {col:24} {ok:3}/{len(s)} minutes   latest={last}{err}")
    if "log_lines" in c.errors:
        print(f"\nlog_lines query failed: {c.errors['log_lines']}")
    print(f"\n{bad} signal(s) missing." if bad else "\nAll signals returned data.")
    print("Note: signals with fill: 0 (log counts) show OK even when nothing matched; "
          "check them in Grafana Explore during a fault test.")


if __name__ == "__main__":
    main()
