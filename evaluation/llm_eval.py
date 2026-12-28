"""Evaluates the LLM explanation layer on the alerts raised for the held-out TEST runs.

    python evaluation/llm_eval.py --data data/erp_fail.parquet --models llama3.2:3b,llama3.1:8b

For every alert (first minute of each alert episode) and every model it records:
  faithful_first   passed the validator on the first attempt
  faithful         passed after at most one retry (otherwise the template fallback was used)
  cause_match      the explanation's likely cause names the injected fault's failure type
  runbook_match    the top retrieved runbook is the one for the injected fault
  latency_s, tokens_per_s, attempts
Also writes the questionnaire pack for H4 to evaluation/survey/.
Stop the load generator first: the laptop needs the memory for the larger model.
"""
import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from erpfail import ARTIFACTS  # noqa: E402
from erpfail.llm.client import OllamaClient  # noqa: E402
from erpfail.llm.explainer import Explainer  # noqa: E402
from erpfail.metrics import episode_starts  # noqa: E402
from erpfail.pipeline import Predictor, load_dataset  # noqa: E402
from erpfail.profile import load_profile  # noqa: E402

OUT = Path(__file__).resolve().parent / "results"
SURVEY = Path(__file__).resolve().parent / "survey"

# fault -> runbook file and words that show the cause was identified
FAULT_INFO = {
    "F1": ("memory-exhaustion.md", r"memory|leak|oom"),
    "F2": ("cpu-saturation.md", r"cpu|processor|compute"),
    "F3": ("db-connection-exhaustion.md", r"connection|max_connections|clients"),
    "F4": ("lock-contention.md", r"lock|transaction|blocking|deadlock"),
    "F5": ("disk-full.md", r"disk|space|storage|filestore"),
    "F6": ("database-latency.md", r"latency|network|slow database|response time|p95"),
    "F7": ("pod-crash.md", r"crash|restart|terminat|pod"),
    "F8": ("batch-overload.md", r"batch|report|export|month-end|workload|load"),
}


def alert_cases(df, pred, samples, max_cases):
    feats = pred.features(df[[s for s in pred.signals if s in df]], groups=df["run_id"])
    scores = pred.score(feats)
    alerts = pred.fusion.alerts(scores["risk"])
    starts = episode_starts(alerts)
    cases = []
    for t in df.index[starts.to_numpy()]:
        row = df.loc[t]
        if row["fault"] == "NONE":
            continue
        drivers = pred.drivers(feats.loc[[t]], df.loc[t])
        s = scores.loc[t]
        prediction = {"risk": float(s["risk"]), "p_failure": float(s["p_failure"]), "anomaly": float(s["anomaly"]),
                      "tte_min": float(s["tte_min"]), "tte_signal": str(s["tte_signal"]), "alert": True,
                      "components": {"application": 1.0}}
        lines = []
        if samples is not None:
            m = (samples.run_id == row["run_id"]) & (samples.timestamp <= t) & (samples.timestamp > t - pd.Timedelta(minutes=10))
            lines = samples.loc[m, "line"].tolist()[-6:]
        cases.append(dict(t=t, run_id=row["run_id"], fault=row["fault"], prediction=prediction,
                          drivers=drivers, lines=lines))
    return cases[:max_cases]


def plain_alert(drivers, rules):
    """What a classic threshold alert would say: the signal furthest outside its normal range."""
    def deviation(d):
        lo, hi, v = d.get("normal_low"), d.get("normal_high"), d.get("value")
        if v is None or lo is None or hi is None:
            return 0.0
        return (v - hi) / max(hi - lo, 1e-6)
    if not drivers:
        return "ALERT: ERP health check degraded."
    d = max(drivers, key=deviation)
    return f"ALERT: {d['signal']} = {d['value']:.3g} (above normal threshold {d['normal_high']:.3g})"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/erp_fail.parquet")
    ap.add_argument("--models", default="llama3.2:3b")
    ap.add_argument("--max-cases", type=int, default=40)
    ap.add_argument("--survey-items", type=int, default=10)
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    SURVEY.mkdir(parents=True, exist_ok=True)

    profile = load_profile()
    pred = Predictor.load(ARTIFACTS / "model.joblib")
    split = json.loads((ARTIFACTS / "split.json").read_text())
    df = load_dataset(args.data)
    synthetic = bool(df["synthetic"].any())
    df = df[df["run_id"].isin(split["test"])]
    sp = Path(args.data).with_name("SYNTHETIC_log_samples.parquet" if synthetic else "log_samples.parquet")
    samples = pd.read_parquet(sp) if sp.exists() else None
    if samples is not None:
        samples["timestamp"] = pd.to_datetime(samples["timestamp"], utc=True)
    cases = alert_cases(df, pred, samples, args.max_cases)
    print(f"{len(cases)} alert cases from {df['run_id'].nunique()} test runs")

    rows, examples = [], []
    for model in args.models.split(","):
        explainer = Explainer(profile, client=OllamaClient(model=model.strip()))
        if not explainer.llm_ok:
            print(f"WARNING: model {model} not available in Ollama - results use the template fallback.")
        for c in cases:
            res = explainer.explain(c["prediction"], c["drivers"], c["lines"])
            e, m = res["explanation"], res["meta"]
            runbook, pattern = FAULT_INFO.get(c["fault"], ("", "^$"))
            rows.append(dict(model=model, run_id=c["run_id"], fault=c["fault"], t=c["t"],
                             source=m["source"], attempts=m.get("attempts", 0),
                             faithful_first=m["source"] == "llm" and m.get("attempts") == 1,
                             faithful=m["source"] == "llm",
                             cause_match=bool(re.search(pattern, (e["likely_cause"] + " " + e["summary"]).lower())),
                             runbook_match=bool(m.get("runbook")) and m["runbook"][0] == runbook,
                             latency_s=m.get("latency_total_s"), tokens_per_s=m.get("tokens_per_s"),
                             problems="; ".join(m.get("problems", []))))
            if model == args.models.split(",")[0]:
                examples.append((c, res))

    res_df = pd.DataFrame(rows)
    res_df.to_csv(OUT / "llm_eval.csv", index=False)
    summary = res_df.groupby("model").agg(
        cases=("run_id", "count"), faithful_first=("faithful_first", "mean"), faithful=("faithful", "mean"),
        cause_match=("cause_match", "mean"), runbook_match=("runbook_match", "mean"),
        latency_median_s=("latency_s", "median"), tokens_per_s=("tokens_per_s", "median")).round(3)
    lines = ["# LLM explanation evaluation\n"]
    if synthetic:
        lines.insert(0, "> **SYNTHETIC TEST DATA. Do not report.**\n")
    lines += ["| Model | Alerts | Faithful (1st try) | Faithful (after retry) | Cause identified | Right runbook | Median latency (s) | Tokens/s |",
              "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for model, r in summary.iterrows():
        lines.append(f"| {model} | {int(r.cases)} | {r.faithful_first:.0%} | {r.faithful:.0%} | {r.cause_match:.0%} | "
                     f"{r.runbook_match:.0%} | {r.latency_median_s if not pd.isna(r.latency_median_s) else '–'} | "
                     f"{r.tokens_per_s if not pd.isna(r.tokens_per_s) else '–'} |")
    (OUT / "llm_eval.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))

    # ---------------------------------------------------------------- survey pack (H4)
    rng = np.random.default_rng(1)
    pick = [examples[i] for i in rng.choice(len(examples), min(args.survey_items, len(examples)), replace=False)] if examples else []
    md = ["# ERP alert explanation questionnaire\n",
          "Thank you for taking part. For each incident you see two messages about the same ERP problem: "
          "a **plain alert** (what a threshold monitoring tool sends) and an **AI explanation**. "
          "Rate each message from 1 (strongly disagree) to 5 (strongly agree). About 15 minutes. "
          "Answers are anonymous; only your job role and years of experience are recorded.\n",
          "Statements to rate for each message:\n",
          "- **Clarity:** I understand what is going wrong.",
          "- **Correctness:** The message seems technically correct for the evidence shown.",
          "- **Actionability:** I know what to do next.\n"]
    for k, (c, res) in enumerate(pick, 1):
        e = res["explanation"]
        md += [f"\n## Incident {k}\n", f"**Plain alert:** {plain_alert(c['drivers'], profile.baseline_rules)}\n",
               f"**AI explanation:** {e['summary']}  ",
               f"*Likely cause:* {e['likely_cause']}  ", f"*Impact:* {e['impact']}  ",
               "*Evidence:* " + "; ".join(e["evidence"]) + "  ",
               "*Recommended actions:* " + " ".join(f"({i}) {a}" for i, a in enumerate(e["actions"], 1)) + "\n",
               "| | Clarity (1-5) | Correctness (1-5) | Actionability (1-5) |", "| --- | --- | --- | --- |",
               "| Plain alert | | | |", "| AI explanation | | | |"]
    md += ["\n## About you\n", "- Job role:", "- Years of experience with ERP or IT operations:",
           "- Any comments on the explanations:"]
    (SURVEY / "questionnaire.md").write_text("\n".join(md) + "\n")
    key = pd.DataFrame([dict(incident=k, run_id=c["run_id"], fault=c["fault"], source=res["meta"]["source"])
                        for k, (c, res) in enumerate(pick, 1)])
    key.to_csv(SURVEY / "answer_key.csv", index=False)
    tmpl = [dict(participant=p, role="", years="", incident=k, message=m, clarity="", correctness="", actionability="")
            for p in ("P1", "P2") for k in range(1, len(pick) + 1) for m in ("plain", "ai")]
    pd.DataFrame(tmpl).to_csv(SURVEY / "responses_template.csv", index=False)
    print(f"\nSurvey pack: {SURVEY}/questionnaire.md (+ responses_template.csv). "
          "Then: python evaluation/analyse_survey.py")


if __name__ == "__main__":
    main()
