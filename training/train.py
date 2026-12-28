"""Trains the prediction framework.

    python training/train.py --data data/erp_fail.parquet

Steps
 1. Features for every minute (rolling windows + Holt forecaster), computed separately for
    each run so that windows never include the previous run's failure.
 2. Whole runs split into train (60%) / validation (20%) / test (20%), stratified by fault.
 3. Model B (Isolation Forest) on normal minutes of the training runs.
 4. Model C (LightGBM) on usable training minutes; calibrated on validation runs.
    A metrics-only variant (no log features) is trained too, for hypothesis H3.
 5. Fusion weights and alert threshold tuned on validation runs (event-level F1).
Outputs: artifacts/model.joblib, artifacts/model_metrics_only.joblib, artifacts/split.json,
         artifacts/train_report.json. The test runs are NOT touched (see evaluation/evaluate.py).
"""
import argparse
import itertools
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from erpfail import ARTIFACTS  # noqa: E402
from erpfail.features import signal_of  # noqa: E402
from erpfail.metrics import evaluate_alerts  # noqa: E402
from erpfail.models.anomaly import AnomalyModel  # noqa: E402
from erpfail.models.classifier import FailureClassifier  # noqa: E402
from erpfail.models.forecaster import Forecaster  # noqa: E402
from erpfail.models.fusion import Fusion, alert_state  # noqa: E402
from erpfail.pipeline import (LABEL_COLS, Predictor, all_signals, load_dataset,  # noqa: E402
                              log_signals, normal_statistics, split_runs)
from erpfail.profile import load_profile  # noqa: E402

BANNER = "!" * 78


def warn_if_synthetic(df):
    if bool(df["synthetic"].any()):
        print(f"{BANNER}\n  SYNTHETIC TEST DATA - results are meaningless. Do NOT report them.\n{BANNER}")


def tune_fusion(df_val, scores, consecutive, weights_grid, thresholds):
    """Grid search on validation runs for the weights + threshold with the best event F1."""
    best = None
    for w in weights_grid:
        f = Fusion(*w, threshold=0.5, consecutive=consecutive)
        risk = pd.Series(f.risk(scores["p_failure"], scores["anomaly"], scores["tte_min"]), index=scores.index)
        for th in thresholds:
            summary, _ = evaluate_alerts(df_val, alert_state(risk, th, consecutive), include_sudden=False)
            key = (round(summary["f1"], 6), -summary["false_alarms"], summary["lead_median"] or 0)
            if best is None or key > best[0]:
                best = (key, Fusion(*w, threshold=float(th), consecutive=consecutive), summary)
    return best[1], best[2]


def weight_grid(step=0.1, use_anom=True, use_fore=True):
    vals = np.round(np.arange(0, 1 + 1e-9, step), 2)
    out = []
    for a, b in itertools.product(vals, vals):
        c = round(1 - a - b, 2)
        if c < -1e-9 or a < 0.2:  # the classifier always carries weight
            continue
        if (not use_anom and b > 0) or (not use_fore and c > 0):
            continue
        out.append((float(a), float(b), float(max(c, 0.0))))
    return out


def train_predictor(profile, df, split, feats, signals, feature_cols, consecutive, tune=True,
                    use_anom=True, use_fore=True, fusion=None):
    tr, va = df["run_id"].isin(split["train"]), df["run_id"].isin(split["val"])
    usable = df["usable"]
    X = feats[feature_cols]
    clf = FailureClassifier().fit(X[tr & usable], df.loc[tr & usable, "label"],
                                  X[va & usable], df.loc[va & usable, "label"])
    anom = AnomalyModel().fit(X[tr & (df["phase"] == "normal")])
    pred = Predictor(signals=signals, capacity=profile.capacity, forecaster=Forecaster(profile.capacity),
                     feature_cols=feature_cols, anomaly=anom, classifier=clf,
                     normal_stats=normal_statistics(df[tr], signals))
    val_df = df[va]
    val_scores = pred.score(feats[va])
    if fusion is not None:
        pred.fusion = fusion
        summary, _ = evaluate_alerts(val_df, alert_state(
            pd.Series(fusion.risk(val_scores.p_failure, val_scores.anomaly, val_scores.tte_min), index=val_scores.index),
            fusion.threshold, consecutive), include_sudden=False)
    else:
        thresholds = np.round(np.arange(0.2, 0.96, 0.025), 3)
        pred.fusion, summary = tune_fusion(val_df, val_scores, consecutive,
                                           weight_grid(0.1, use_anom, use_fore), thresholds)
    return pred, summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/erp_fail.parquet")
    ap.add_argument("--profile", default=None)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--consecutive", type=int, default=3)
    args = ap.parse_args()
    t_start = time.time()

    profile = load_profile(args.profile)
    df = load_dataset(args.data)
    warn_if_synthetic(df)
    signals = [s for s in all_signals(profile) if s in df.columns]
    missing = sorted(set(all_signals(profile)) - set(signals))
    if missing:
        print(f"Signals not in the dataset (ignored): {', '.join(missing)}")

    print(f"Dataset: {df['run_id'].nunique()} runs, {len(df)} minutes")
    split = split_runs(df, seed=args.seed)
    print({k: len(v) for k, v in split.items()}, "runs in train/val/test")

    pred0 = Predictor(signals=signals, capacity=profile.capacity, forecaster=Forecaster(profile.capacity))
    feats = pred0.features(df[signals], groups=df["run_id"])  # windows restart at each run
    feature_cols = [c for c in feats.columns if c != "tte_signal"]
    logs = log_signals(profile)
    metric_cols = [c for c in feature_cols if signal_of(c) not in logs]
    print(f"Features: {len(feature_cols)} (metrics only: {len(metric_cols)})")

    print("Training the full model (all signals)...")
    full, val_summary = train_predictor(profile, df, split, feats, signals, feature_cols, args.consecutive)
    print("Training the metrics-only variant (H3)...")
    metrics_only, val_summary_m = train_predictor(profile, df, split, feats, signals, metric_cols, args.consecutive)

    ARTIFACTS.mkdir(exist_ok=True)
    info = dict(trained_at=pd.Timestamp.now(tz="UTC").isoformat(), data=str(args.data),
                synthetic=bool(df["synthetic"].any()), erp=profile.erp, runs=int(df["run_id"].nunique()),
                split_sizes={k: len(v) for k, v in split.items()},
                fusion=vars(full.fusion), validation=val_summary,
                top_features=full.classifier.importance(15).round(4).to_dict(),
                best_iteration=int(full.classifier.booster.best_iteration or 0),
                seconds=round(time.time() - t_start, 1))
    full.info = info
    metrics_only.info = {**info, "fusion": vars(metrics_only.fusion), "validation": val_summary_m,
                         "variant": "metrics_only"}
    full.save(ARTIFACTS / "model.joblib")
    metrics_only.save(ARTIFACTS / "model_metrics_only.joblib")
    (ARTIFACTS / "split.json").write_text(json.dumps(split, indent=1))
    (ARTIFACTS / "train_report.json").write_text(json.dumps(info, indent=1, default=str))

    f = full.fusion
    print(f"\nFusion: risk = {f.w_clf:.1f}*P + {f.w_anom:.1f}*anomaly + {f.w_fore:.1f}*exhaustion; "
          f"alert at {f.threshold:.3f} for {f.consecutive} min")
    print("Validation (event level, excluding sudden faults): "
          f"precision {val_summary['precision']:.2f}, recall {val_summary['recall']:.2f}, "
          f"F1 {val_summary['f1']:.2f}, median lead {val_summary['lead_median']:.1f} min")
    print("Top features:")
    for k, v in list(info["top_features"].items())[:8]:
        print(f"  {v:6.1%}  {k}")
    print(f"\nSaved models to {ARTIFACTS}/ in {info['seconds']} s. Next: python evaluation/evaluate.py")
    warn_if_synthetic(df)


if __name__ == "__main__":
    main()
