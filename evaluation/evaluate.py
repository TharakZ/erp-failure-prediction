"""Evaluates the trained framework on the held-out TEST runs and tests hypotheses H1-H3.

    python evaluation/evaluate.py --data data/erp_fail.parquet

Systems compared (alert thresholds of B1, B2 and the ablations tuned on validation runs only):
  Proposed   fused risk (classifier + anomaly + forecaster), artifacts/model.joblib
  B0         static threshold alerts from the ERP profile (baseline_rules)
  B1         Isolation Forest anomaly score alone
  B2         LightGBM classifier alone
  Ablations  proposed without forecaster / without anomaly detector / without log features

Outputs in evaluation/results/: results.md (all tables, ready to paste), CSV files, PNG charts.
Hypotheses (alpha = 0.05):
  H1  proposed detects more failures than B0          McNemar exact test on paired runs
  H2  proposed warns earlier than B0                  Wilcoxon signed-rank, paired lead times
  H3  log features improve prediction                 paired bootstrap of PR-AUC over runs
"""
import argparse
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from scipy.stats import binomtest, wilcoxon  # noqa: E402
from sklearn.metrics import average_precision_score, precision_recall_curve  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from erpfail import ARTIFACTS  # noqa: E402
from erpfail.metrics import baseline_alerts, evaluate_alerts, tune_threshold  # noqa: E402
from erpfail.models.fusion import Fusion, alert_state  # noqa: E402
from erpfail.pipeline import Predictor, load_dataset  # noqa: E402
from erpfail.profile import load_profile  # noqa: E402

OUT = Path(__file__).resolve().parent / "results"
BLUE, GREY, RED = "#1f4e9c", "#9a9a9a", "#c0392b"
plt.rcParams.update({"font.family": "serif", "font.size": 9, "axes.spines.top": False,
                     "axes.spines.right": False})


def fmt(x, pct=False, nd=2):
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return "–"
    return f"{x:.0%}" if pct else f"{x:.{nd}f}"


def md_table(df: pd.DataFrame) -> str:
    cols = list(df.columns)
    lines = ["| " + " | ".join(map(str, cols)) + " |", "| " + " | ".join("---" for _ in cols) + " |"]
    lines += ["| " + " | ".join(map(str, r)) + " |" for r in df.itertuples(index=False)]
    return "\n".join(lines)


def retune(pred, val_df, val_scores, w_anom_zero=False, w_fore_zero=False):
    from training.train import tune_fusion, weight_grid  # same search as training
    grid = weight_grid(0.1, use_anom=not w_anom_zero, use_fore=not w_fore_zero)
    thresholds = np.round(np.arange(0.2, 0.96, 0.025), 3)
    fusion, _ = tune_fusion(val_df, val_scores, pred.fusion.consecutive, grid, thresholds)
    return fusion


def fused_alerts(fusion: Fusion, scores: pd.DataFrame) -> pd.Series:
    risk = pd.Series(fusion.risk(scores["p_failure"], scores["anomaly"], scores["tte_min"]), index=scores.index)
    return alert_state(risk, fusion.threshold, fusion.consecutive)


def bootstrap_prauc(y, a, b, groups, n=2000, seed=42):
    """Paired bootstrap over runs: difference in PR-AUC (a - b), 95% CI and one-sided p."""
    rng = np.random.default_rng(seed)
    runs = np.unique(groups)
    idx_by_run = {r: np.where(groups == r)[0] for r in runs}
    diffs = []
    for _ in range(n):
        pick = np.concatenate([idx_by_run[r] for r in rng.choice(runs, len(runs), replace=True)])
        if y[pick].sum() == 0:
            continue
        diffs.append(average_precision_score(y[pick], a[pick]) - average_precision_score(y[pick], b[pick]))
    diffs = np.array(diffs)
    return float(np.mean(diffs)), np.percentile(diffs, [2.5, 97.5]).tolist(), float(np.mean(diffs <= 0))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/erp_fail.parquet")
    ap.add_argument("--profile", default=None)
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)

    profile = load_profile(args.profile)
    df = load_dataset(args.data)
    synthetic = bool(df["synthetic"].any())
    pred = Predictor.load(ARTIFACTS / "model.joblib")
    pred_m = Predictor.load(ARTIFACTS / "model_metrics_only.joblib")
    split = json.loads((ARTIFACTS / "split.json").read_text())
    if synthetic:
        print("!" * 78 + "\n  SYNTHETIC TEST DATA - results are meaningless. Do NOT report them.\n" + "!" * 78)

    feats = pred.features(df[[s for s in pred.signals if s in df]], groups=df["run_id"])
    va, te = df["run_id"].isin(split["val"]), df["run_id"].isin(split["test"])
    val_df, test_df = df[va], df[te]
    s_val, s_test = pred.score(feats[va]), pred.score(feats[te])
    sm_val, sm_test = pred_m.score(feats[va]), pred_m.score(feats[te])

    # ------------------------------------------------------------ alert series per system
    th_b1, _ = tune_threshold(val_df, s_val["anomaly"], pred.fusion.consecutive)
    th_b2, _ = tune_threshold(val_df, s_val["p_failure"], pred.fusion.consecutive)
    systems = {
        "Proposed (fused)": fused_alerts(pred.fusion, s_test),
        "B0 threshold rules": baseline_alerts(test_df, profile.baseline_rules),
        "B1 anomaly detector only": alert_state(s_test["anomaly"], th_b1, pred.fusion.consecutive),
        "B2 classifier only": alert_state(s_test["p_failure"], th_b2, pred.fusion.consecutive),
        "Ablation: no forecaster": fused_alerts(retune(pred, val_df, s_val, w_fore_zero=True), s_test),
        "Ablation: no anomaly detector": fused_alerts(retune(pred, val_df, s_val, w_anom_zero=True), s_test),
        "Ablation: no log features": fused_alerts(pred_m.fusion, sm_test),
    }

    rows, run_tables = [], {}
    for name, alerts in systems.items():
        summary, runs = evaluate_alerts(test_df, alerts, include_sudden=False)
        run_tables[name] = runs
        rows.append({"System": name, "Precision": fmt(summary["precision"]), "Recall": fmt(summary["recall"]),
                     "F1": fmt(summary["f1"]), "Detected": f"{summary['detected']}/{summary['failed_runs']}",
                     "False alarms": summary["false_alarms"],
                     "False alarms/day": fmt(summary["false_alarms_per_day"], nd=1),
                     "Median lead (min)": fmt(summary["lead_median"], nd=1)})
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "systems.csv", index=False)

    # ------------------------------------------------------------ per fault (proposed vs B0)
    prop, b0 = run_tables["Proposed (fused)"], run_tables["B0 threshold rules"]
    per_fault = []
    for fault, g in prop.groupby("fault"):
        if fault == "NONE":
            continue
        gb = b0[b0["fault"] == fault]
        failed = g[g["failed"]]
        per_fault.append({"Fault": fault, "Failed runs": len(failed),
                          "Proposed detected": int(failed["detected"].sum()),
                          "Proposed median lead": fmt(failed.loc[failed["detected"], "lead_min"].median(), nd=1),
                          "B0 detected": int(gb[gb["failed"]]["detected"].sum()),
                          "B0 median lead": fmt(gb[gb["failed"] & gb["detected"]]["lead_min"].median(), nd=1)})
    sudden = prop[(prop["sudden"] == 1) & prop["failed"]]
    per_fault_df = pd.DataFrame(per_fault)
    per_fault_df.to_csv(OUT / "per_fault.csv", index=False)

    # ------------------------------------------------------------ H1 McNemar
    paired = prop[prop["failed"] & (prop["sudden"] == 0)][["run_id", "detected", "lead_min"]].merge(
        b0[["run_id", "detected", "lead_min"]], on="run_id", suffixes=("_p", "_b"))
    b = int((paired["detected_p"] & ~paired["detected_b"]).sum())
    c = int((~paired["detected_p"] & paired["detected_b"]).sum())
    h1_p = binomtest(b, b + c, 0.5, alternative="greater").pvalue if b + c else 1.0

    # ------------------------------------------------------------ H2 Wilcoxon on lead times
    both = paired[paired["detected_p"] & paired["detected_b"]]
    lead_p = paired["lead_min_p"].fillna(0.0)   # a missed failure counts as 0 minutes of warning
    lead_b = paired["lead_min_b"].fillna(0.0)
    try:
        h2 = wilcoxon(lead_p, lead_b, alternative="greater", zero_method="wilcox")
        h2_p, h2_stat = float(h2.pvalue), float(h2.statistic)
    except ValueError:
        h2_p, h2_stat = 1.0, float("nan")

    # ------------------------------------------------------------ H3 PR-AUC full vs metrics only
    usable = test_df["usable"].to_numpy()
    y = test_df["label"].to_numpy()[usable]
    groups = test_df["run_id"].to_numpy()[usable]
    a, bb = s_test["p_failure"].to_numpy()[usable], sm_test["p_failure"].to_numpy()[usable]
    ap_full, ap_metrics = average_precision_score(y, a), average_precision_score(y, bb)
    h3_diff, h3_ci, h3_p = bootstrap_prauc(y, a, bb, groups)

    # ------------------------------------------------------------ charts
    fig, ax = plt.subplots(figsize=(6.4, 3.0))
    names = list(systems)
    f1 = [float(r["F1"]) if r["F1"] != "–" else 0 for r in rows]
    colors = [BLUE if n.startswith("Proposed") else (RED if n.startswith("B0") else GREY) for n in names]
    ax.barh(names[::-1], f1[::-1], color=colors[::-1])
    for i, v in enumerate(f1[::-1]):
        ax.text(v + 0.01, i, f"{v:.2f}", va="center", fontsize=8)
    ax.set_xlim(0, 1.1)
    ax.set_xlabel("Event-level F1 on test runs")
    fig.tight_layout()
    fig.savefig(OUT / "fig_f1_by_system.png", dpi=200)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(6.4, 3.0))
    faults = sorted(prop.loc[prop["fault"] != "NONE", "fault"].unique())
    data_p = [prop[(prop.fault == f) & prop.detected]["lead_min"].dropna().to_numpy() for f in faults]
    data_b = [b0[(b0.fault == f) & b0.detected]["lead_min"].dropna().to_numpy() for f in faults]
    pos = np.arange(len(faults))
    for d, off, col, lab in ((data_p, -0.18, BLUE, "Proposed"), (data_b, 0.18, RED, "B0 thresholds")):
        bp = ax.boxplot([x if len(x) else [np.nan] for x in d], positions=pos + off, widths=0.3,
                        patch_artist=True, showfliers=True)
        for box in bp["boxes"]:
            box.set(facecolor=col, alpha=0.35, edgecolor=col)
        for med in bp["medians"]:
            med.set(color=col)
        ax.plot([], [], color=col, lw=6, alpha=0.5, label=lab)
    ax.set_xticks(pos, faults)
    ax.set_ylabel("Warning before failure (min)")
    ax.legend(frameon=False, fontsize=8)
    fig.tight_layout()
    fig.savefig(OUT / "fig_lead_time_by_fault.png", dpi=200)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(3.4, 3.0))
    for scores, lab, col in ((a, f"All signals (AP {ap_full:.2f})", BLUE), (bb, f"Metrics only (AP {ap_metrics:.2f})", GREY)):
        p_, r_, _ = precision_recall_curve(y, scores)
        ax.plot(r_, p_, color=col, label=lab)
    ax.set_xlabel("Recall")
    ax.set_ylabel("Precision")
    ax.legend(frameon=False, fontsize=7, loc="lower left")
    fig.tight_layout()
    fig.savefig(OUT / "fig_pr_curves.png", dpi=200)
    plt.close(fig)

    # example timelines: one test run per fault type that failed
    examples = prop[prop.failed].groupby("fault").head(1)["run_id"].tolist()[:6]
    if examples:
        fig, axes = plt.subplots(len(examples), 1, figsize=(6.4, 1.25 * len(examples)), sharex=False)
        axes = np.atleast_1d(axes)
        risk = pd.Series(pred.fusion.risk(s_test["p_failure"], s_test["anomaly"], s_test["tte_min"]), index=s_test.index)
        for ax, run in zip(axes, examples):
            g = test_df[test_df.run_id == run]
            t = (g.index - g.index[0]).total_seconds() / 60
            ax.plot(t, risk.loc[g.index], color=BLUE, lw=1.2)
            ax.axhline(pred.fusion.threshold, color=GREY, ls="--", lw=0.8)
            ax.axvline((g.fault_start.iloc[0] - g.index[0]).total_seconds() / 60, color="#e69f00", lw=1)
            ax.axvline((g.failure_start.iloc[0] - g.index[0]).total_seconds() / 60, color=RED, lw=1)
            ax.set_ylim(0, 1)
            ax.set_ylabel(g.fault.iloc[0], rotation=0, labelpad=14, va="center")
            ax.tick_params(labelsize=7)
        axes[-1].set_xlabel("Minutes from run start   (orange = fault injected, red = failure, dashed = alert threshold)")
        fig.tight_layout()
        fig.savefig(OUT / "fig_example_runs.png", dpi=200)
        plt.close(fig)

    imp = pred.classifier.importance(15)
    fig, ax = plt.subplots(figsize=(6.4, 3.4))
    ax.barh(imp.index[::-1], imp.values[::-1], color=BLUE)
    ax.set_xlabel("Share of LightGBM gain")
    ax.tick_params(axis="y", labelsize=7)
    fig.tight_layout()
    fig.savefig(OUT / "fig_feature_importance.png", dpi=200)
    plt.close(fig)

    # ------------------------------------------------------------ report
    n_test = test_df["run_id"].nunique()
    verdict = lambda p: "reject H0 (supported)" if p < 0.05 else "cannot reject H0"  # noqa: E731
    md = []
    if synthetic:
        md.append("> **SYNTHETIC TEST DATA. These numbers are meaningless and must not be reported.**\n")
    md += [f"# Evaluation results\n",
           f"Test set: {n_test} held-out runs ({int(test_df.groupby('run_id').failure_start.first().notna().sum())} "
           f"ended in failure). Sudden faults (F7) are excluded from the event metrics and reported separately.\n",
           "## Systems compared (event level)\n", md_table(table), "",
           "## Per fault type: proposed vs threshold rules (B0)\n", md_table(per_fault_df) if len(per_fault_df) else "–", "",
           f"Sudden pod termination (F7, control case): {int(sudden['detected'].sum())} of {len(sudden)} "
           "failures were warned of in advance.\n",
           "## Hypothesis tests (alpha = 0.05)\n",
           f"**H1 – detection.** Of {len(paired)} paired failed runs, {b} were detected only by the proposed "
           f"framework and {c} only by B0. Exact McNemar test (one-sided): p = {h1_p:.4f} → {verdict(h1_p)}.\n",
           f"**H2 – lead time.** Median warning: proposed {fmt(lead_p.median(), nd=1)} min vs B0 "
           f"{fmt(lead_b.median(), nd=1)} min (missed failures counted as 0). Runs detected by both: {len(both)}. "
           f"Wilcoxon signed-rank (one-sided): W = {fmt(h2_stat, nd=1)}, p = {h2_p:.4f} → {verdict(h2_p)}.\n",
           f"**H3 – log features.** Minute-level PR-AUC: all signals {ap_full:.3f}, metrics only {ap_metrics:.3f}. "
           f"Paired bootstrap over runs: difference {h3_diff:+.3f} (95% CI {h3_ci[0]:+.3f} to {h3_ci[1]:+.3f}), "
           f"p = {h3_p:.4f} → {verdict(h3_p)}.\n",
           "H4 (engineer ratings of explanations) is evaluated with the questionnaire; see evaluation/llm_eval.py "
           "for the explanation faithfulness and latency measurements.\n",
           "## Figures\n",
           "- fig_f1_by_system.png – event-level F1 per system",
           "- fig_lead_time_by_fault.png – warning time per fault, proposed vs B0",
           "- fig_pr_curves.png – precision-recall, all signals vs metrics only (H3)",
           "- fig_example_runs.png – risk score over example test runs",
           "- fig_feature_importance.png – top 15 features of the classifier", ""]
    (OUT / "results.md").write_text("\n".join(md))
    json.dump(dict(h1=dict(b=b, c=c, p=h1_p), h2=dict(W=h2_stat, p=h2_p),
                   h3=dict(ap_full=ap_full, ap_metrics=ap_metrics, diff=h3_diff, ci=h3_ci, p=h3_p),
                   systems=rows, synthetic=synthetic),
              open(OUT / "results.json", "w"), indent=1, default=float)
    print("\n".join(md))
    print(f"\nWritten to {OUT}/")


if __name__ == "__main__":
    main()
