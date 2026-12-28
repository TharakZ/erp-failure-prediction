# Evaluation results

Test set: 5 held-out runs (3 ended in failure). Sudden faults (F7) are excluded from the event metrics and reported separately.

## Systems compared (event level)

| System | Precision | Recall | F1 | Detected | False alarms | False alarms/day | Median lead (min) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Proposed (fused) | 1.00 | 0.67 | 0.80 | 2/3 | 0 | 0.0 | 9.7 |
| B0 threshold rules | 1.00 | 0.33 | 0.50 | 1/3 | 0 | 0.0 | 0.9 |
| B1 anomaly detector only | 1.00 | 0.67 | 0.80 | 2/3 | 0 | 0.0 | 10.7 |
| B2 classifier only | 0.00 | 0.00 | 0.00 | 0/3 | 0 | 0.0 | – |
| Ablation: no forecaster | 1.00 | 0.67 | 0.80 | 2/3 | 0 | 0.0 | 9.7 |
| Ablation: no anomaly detector | 1.00 | 0.33 | 0.50 | 1/3 | 0 | 0.0 | 9.9 |
| Ablation: no log features | 1.00 | 0.67 | 0.80 | 2/3 | 0 | 0.0 | 6.2 |

## Per fault type: proposed vs threshold rules (B0)

| Fault | Failed runs | Proposed detected | Proposed median lead | B0 detected | B0 median lead |
| --- | --- | --- | --- | --- | --- |
| F1 | 1 | 1 | 11.9 | 1 | 0.9 |
| F3 | 0 | 0 | – | 0 | – |
| F5 | 1 | 0 | – | 0 | – |
| F8 | 1 | 1 | 7.5 | 0 | – |

Sudden pod termination (F7, control case): 0 of 0 failures were warned of in advance.

## Hypothesis tests (alpha = 0.05)

**H1 – detection.** Of 3 paired failed runs, 1 were detected only by the proposed framework and 0 only by B0. Exact McNemar test (one-sided): p = 0.5000 → cannot reject H0.

**H2 – lead time.** Median warning: proposed 7.5 min vs B0 0.0 min (missed failures counted as 0). Runs detected by both: 1. Wilcoxon signed-rank (one-sided): W = 3.0, p = 0.2500 → cannot reject H0.

**H3 – log features.** Minute-level PR-AUC: all signals 0.271, metrics only 0.271. Paired bootstrap over runs: difference +0.000 (95% CI +0.000 to +0.000), p = 1.0000 → cannot reject H0.

H4 (engineer ratings of explanations) is evaluated with the questionnaire; see evaluation/llm_eval.py for the explanation faithfulness and latency measurements.

## Figures

- fig_f1_by_system.png – event-level F1 per system
- fig_lead_time_by_fault.png – warning time per fault, proposed vs B0
- fig_pr_curves.png – precision-recall, all signals vs metrics only (H3)
- fig_example_runs.png – risk score over example test runs
- fig_feature_importance.png – top 15 features of the classifier
