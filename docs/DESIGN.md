# Framework design

Source material for the Design and Implementation chapters. Every decision below is implemented
in the code named in brackets.

## 1. Architecture

```
 ERP testbed (kind Kubernetes)                      Observability
 ┌──────────┐ ┌────────────┐ ┌────────┐ ┌──────────┐   ┌────────────┐ ┌──────┐ ┌─────────┐
 │ Odoo 19  │ │ PostgreSQL │ │ Locust │ │ Chaos    │──▶│ Prometheus │ │ Loki │ │ Grafana │
 │ 2 workers│ │ 16         │ │ users  │ │ Mesh     │   └─────┬──────┘ └──┬───┘ └────▲────┘
 └──────────┘ └────────────┘ └────────┘ └──────────┘         │ PromQL    │ LogQL     │ /metrics
                                                              ▼           ▼           │
 Prediction middleware (erpfail/, FastAPI)                                            │
 ┌─────────────┐   ┌──────────┐   ┌────────────────────────────┐   ┌────────────────┐ │
 │ Collector   │──▶│ Features │──▶│ A Holt forecaster          │──▶│ LLM explainer  │ │
 │ ERP profile │   │ windows, │   │ B Isolation Forest         │   │ fact sheet,    │ │
 │ (YAML)      │   │ Drain3   │   │ C LightGBM (+ SHAP)        │   │ runbook RAG,   │ │
 └─────────────┘   └──────────┘   │ → fused risk, alert rule   │   │ validator      │ │
                                  └──────────────┬─────────────┘   └───────┬────────┘ │
                                                 ▼                         ▼          │
                                  ┌──────────────────────────────────────────────┐   │
                                  │ SQLite store · REST API · /metrics ───────────┼───┘
                                  └───────────────────────┬──────────────────────┘
                                                          ▼
                                           Web dashboard (local or Vercel demo)
```

## 2. ERP-agnostic design: connector profiles  [config/profiles/*.yaml, erpfail/profile.py]

Everything ERP-specific is in one YAML profile: the PromQL/LogQL query for each signal, the
component it belongs to (application, database, infrastructure), the capacity limits used by
the forecaster, the baseline threshold rules (B0) and the runbook folder. The models, API and
dashboard only see signal names. Connecting another ERP means writing a new profile and
runbooks, not changing code; `ifs-cloud.example.yaml` shows the mapping for IFS Cloud (Oracle
instead of PostgreSQL). Ratios (e.g. memory as a fraction of its limit) are preferred over
absolute values so that thresholds and models transfer between systems.

The Odoo profile collects 22 signals: CPU, memory, disk, restarts and health probe of the
application; request rate, 5xx errors and p95 latency parsed from Odoo's access log; database
connections, idle-in-transaction sessions, locks, longest transaction and deadlocks; node CPU
and memory; and five log-pattern counts. A 23rd signal, `log_templates`, is the number of
distinct error/warning templates per minute found by Drain3 (He et al., 2017).

## 3. Data collection and labelling  [erpfail/collector.py, scenarios/runner.py, erpfail/labels.py]

* One-minute resolution. The same `collect_range` function exports training history and
  collects live data, so training and production features cannot drift apart.
* Each experiment run: 30 min normal load → one fault ramps up until the ERP fails (max 25 min)
  → recovery. The runner detects failure itself with an objective rule (health check down 30 s,
  container restart/replacement, user errors > 5 % or p95 > 10 s for 2 min) and records times.
* Label = 1 when the fault has started and a failure begins within 30 minutes. Minutes after
  the failure are excluded from training and evaluation: the task is prediction, not detection.
* F7 (sudden pod kill) has no precursors by design; it is a control case reported separately.

## 4. Features  [erpfail/features.py]

For each signal and windows of 5, 15 and 60 minutes: mean, maximum, standard deviation and
least-squares slope, plus the current value; restart counters become increases over 5 and 60
minutes (≈ 280 features). Windows restart at every experiment run so that a window never
contains the previous run's failure. Time-of-day features are deliberately excluded:
experiments run around the clock, so such features would only learn spurious patterns.

## 5. Models  [erpfail/models/]

| Model | Method | Trained on | Why |
| --- | --- | --- | --- |
| A Forecaster | Holt's linear trend (α = 0.5, β = 0.2) per capacity signal → minutes until limit | no training | explainable, handles leaks and gradual exhaustion, works from the first minute |
| B Anomaly detector | Isolation Forest, 200 trees, score mapped to 0–1 against normal data | normal minutes only | needs no labels; can flag fault types never seen |
| C Classifier | LightGBM, class-weighted, early stopping, isotonic calibration | usable labelled minutes | strong on tabular data, fast on a CPU, SHAP explanations built in |

**Fusion** [models/fusion.py]: `risk = w1·P + w2·anomaly + w3·(1 − min(1, TTE/30))`.
An alert starts after 3 consecutive minutes at or above the threshold and ends after 3 minutes
below. Weights (grid, step 0.1, w1 ≥ 0.2) and threshold are chosen on validation runs to
maximise event-level F1, ties broken by fewer false alarms, then longer lead time.

## 6. LLM explanation layer  [erpfail/llm/]

1. **Fact sheet** – risk, probability, anomaly score, forecast, the top 5 signals by SHAP
   contribution with current value, normal range (5th–95th percentile of normal training data)
   and trend, recent error lines, and the best-matching runbook's actions.
2. **Retrieval** – runbook sections ranked by embedding similarity (`nomic-embed-text`), or
   TF-IDF when embeddings are unavailable; at most one section per runbook (Lewis et al., 2020).
3. **Generation** – Ollama `llama3.2:3b` (temperature 0.1) with a JSON schema: summary, likely
   cause, evidence, impact, actions, confidence. The LLM never computes numbers.
4. **Validation** – every number must appear in the fact sheet (allowing the rounding its
   written precision implies, and percentage forms); every snake_case name must be a real
   signal; fields must be complete. Failure → one retry with the problems listed → otherwise a
   deterministic template built from the same facts. "Faithful" = passed the validator.

Explanations run in a background thread when an alert starts and every 5 minutes while it
lasts, so the one-minute prediction loop never waits for the LLM.

## 7. Service, API and dashboard  [erpfail/service.py, erpfail/api.py, dashboard/]

* `MODE=live` reads Prometheus/Loki every minute; `MODE=replay` plays back recorded runs (by
  default the held-out test runs) faster than real time, for demonstrations and screenshots.
* SQLite stores signals, predictions, incidents (alert episodes with their explanation) and
  ground-truth events (fault injected, failure) for the timeline.
* REST: `/api/status`, `/api/timeline`, `/api/signals`, `/api/incidents[/id]`, `POST /api/explain`,
  `/api/model`; Prometheus exposition at `/metrics` (`erp_failure_risk{component=…}` etc.) so
  Grafana can plot predicted risk next to the raw metrics.
* Dashboard (HTML + Chart.js, no build step): overview with risk, component traffic lights,
  drivers and explanation; risk timeline with events; capacity forecasts; incident list with the
  exact fact sheet given to the LLM; model and evaluation page. A demo mode reads a JSON
  snapshot, so the same folder can be deployed to Vercel without the API.
  The proposal planned Next.js; a dependency-free static page was chosen instead because it
  needs no build step, runs offline and deploys to Vercel unchanged.

## 8. Evaluation design  [evaluation/]

* Split by run (60/20/20, stratified by fault, seed 42); test runs are used once, at the end.
* Event-level metrics: detected failures, lead time, false alarms per day of normal operation.
* Baselines: B0 threshold rules from the profile; B1 anomaly detector alone; B2 classifier
  alone. Ablations: without forecaster, without anomaly detector, without log features.
* H1 exact McNemar test (paired detection); H2 one-sided Wilcoxon signed-rank on paired lead
  times (missed = 0 min); H3 paired bootstrap over runs of minute-level PR-AUC (2,000 samples);
  H4 one-sided Wilcoxon on per-participant questionnaire ratings.

## 9. Known limitations (for the discussion chapter)

* One ERP in a laboratory; simulated users and faults; runs of about an hour.
* Labels depend on the failure rule; a different rule shifts lead times.
* The fallback template is used whenever the LLM is unavailable; its rate is reported.
* A 3B-parameter model is a trade-off for a 16 GB laptop; the 8B comparison quantifies it.
