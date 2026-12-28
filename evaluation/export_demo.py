"""Saves a snapshot of a running API into dashboard/demo/, so the dashboard works without the API
(for example deployed on Vercel for examiners, or opened as dashboard/index.html?demo).

    MODE=replay uvicorn erpfail.api:app --port 8000      # let it replay the test runs first
    python evaluation/export_demo.py --api http://localhost:8000
"""
import argparse
import json
from pathlib import Path

import httpx

OUT = Path(__file__).resolve().parent.parent / "dashboard" / "demo"
ENDPOINTS = {"status": "/api/status", "timeline": "/api/timeline?points=1440", "signals": "/api/signals?points=240",
             "incidents": "/api/incidents?limit=50", "model": "/api/model"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:8000")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    with httpx.Client(timeout=30) as http:
        for name, path in ENDPOINTS.items():
            data = http.get(args.api + path).raise_for_status().json()
            (OUT / f"{name}.json").write_text(json.dumps(data))
            print(f"saved {name}.json")
    print(f"Snapshot in {OUT}. Open dashboard/index.html?demo or deploy the dashboard folder.")


if __name__ == "__main__":
    main()
