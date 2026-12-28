"""Hypothesis H4: engineers rate AI explanations as more useful than plain alerts.

    python evaluation/analyse_survey.py --responses evaluation/survey/responses.csv

responses.csv columns: participant, role, years, incident, message (plain|ai),
                       clarity, correctness, actionability   (Likert 1-5)
Each participant's ratings are averaged per message type, then compared with a one-sided
Wilcoxon signed-rank test (paired by participant). Writes evaluation/results/survey.md.
"""
import argparse
from pathlib import Path

import pandas as pd
from scipy.stats import wilcoxon

OUT = Path(__file__).resolve().parent / "results"
ASPECTS = ["clarity", "correctness", "actionability"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--responses", default=str(Path(__file__).resolve().parent / "survey" / "responses.csv"))
    args = ap.parse_args()
    df = pd.read_csv(args.responses).dropna(subset=ASPECTS)
    df["overall"] = df[ASPECTS].mean(axis=1)
    per = df.groupby(["participant", "message"])[ASPECTS + ["overall"]].mean().unstack("message")
    n = per.shape[0]
    lines = [f"# Questionnaire results (H4)\n", f"Participants: {n}. Ratings 1–5, averaged per participant.\n",
             "| Aspect | Plain alert (median) | AI explanation (median) | Wilcoxon W | p (one-sided) |",
             "| --- | --- | --- | --- | --- |"]
    for a in ASPECTS + ["overall"]:
        plain, ai = per[(a, "plain")], per[(a, "ai")]
        try:
            w = wilcoxon(ai, plain, alternative="greater")
            stat, p = f"{w.statistic:.1f}", f"{w.pvalue:.4f}"
        except ValueError:
            stat, p = "–", "–"
        lines.append(f"| {a} | {plain.median():.2f} | {ai.median():.2f} | {stat} | {p} |")
    if n < 6:
        lines.append(f"\nWith {n} participants the test has little power; report medians and comments "
                     "descriptively and treat the test as indicative only.")
    roles = df.drop_duplicates("participant")["role"].value_counts().to_dict()
    lines.append(f"\nRoles: {roles}")
    OUT.mkdir(exist_ok=True)
    (OUT / "survey.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
