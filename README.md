# ERP Technical Failure Prediction with ML and an Explainable Local LLM

Code and data for the MSc Computing dissertation *Predicting Technical Failures in ERP Systems Using
Machine Learning and Large Language Models: Design and Evaluation of an Explainable Framework on an
Odoo Testbed* (J K T S Chathuranga, Wrexham University, 2026).

The framework reads standard monitoring data (Prometheus metrics and Loki logs) from an ERP system,
estimates the risk of a technical failure in the next 30 minutes, and explains each alert in plain
language with a small LLM that runs locally. Every explanation is checked against the data before it
is shown. Everything is free software and runs on a 16 GB Windows laptop (WSL2).

## How it works

- **Forecaster** (Holt's method): time until a resource reaches its limit.
- **Anomaly detector** (Isolation Forest): how unusual the current state is, learned from normal operation only.
- **Classifier** (LightGBM): probability of a failure within 30 minutes, with SHAP feature attributions.
- **Fusion**: a weighted risk score with an alert threshold held for three minutes.
- **Explanation layer**: a fact sheet of the top drivers, retrieved runbooks and recent log lines is sent
  to `llama3.2:3b` through Ollama; a validator rejects any number or unknown signal name that is not in
  the fact sheet, with one retry and a template fallback.
- **Service and dashboard**: FastAPI, SQLite and a web dashboard; a `/metrics` endpoint for Grafana.

All ERP-specific settings (queries, limits, runbooks) live in a YAML connector profile
(`config/profiles/odoo.yaml`; an untested IFS Cloud example is included).

## Results in the dissertation

Testbed: Odoo 19 Community and PostgreSQL 16 on a single-node kind cluster, with Prometheus, Loki,
Grafana, Chaos Mesh and Locust. 18 runs were collected in one overnight session (eight fault types,
two runs each, plus two fault-free runs); 10 of the 16 fault runs ended in a failure. On the 5
held-out test runs:

| System | Failures detected | False alarms | Median warning |
| --- | --- | --- | --- |
| Proposed framework | 2 of 3 | 0 | 9.7 min |
| Threshold rules (baseline) | 1 of 3 | 0 | 0.9 min |

All four explanations on the test runs passed the validator (median 64 s on the laptop CPU), but a
manual review found runbook text repeated as evidence, which the validator does not check. In a
questionnaire, 18 engineers rated the explanations above plain alerts (overall p = 0.057). With only
three test failures, none of the hypothesis tests reached significance; see the dissertation for the
full results and limitations. The dataset is small, and the results should be read as indicative.

## Repository layout

```
config/profiles/   ERP connector profiles (Odoo; IFS Cloud example)
deploy/            kind cluster, Helm values, Odoo + PostgreSQL manifests, setup.sh
load/              Locust: simulated ERP users with a business-day load curve
scenarios/         fault injection (F1-F8), failure detection, labels.csv
erpfail/           the framework: collector, features, models, LLM layer, service, API
training/          export_history.py (real data), train.py, synthetic.py (software tests only)
evaluation/        evaluate.py (H1-H3), llm_eval.py, analyse_survey.py, results/
dashboard/         web dashboard served by the API
runbooks/odoo/     failure-type runbooks used by the LLM
tests/             pytest suite (18 tests)
data/              labels.csv and the exported dataset used in the dissertation
artifacts/         trained models, train_report.json, split.json
docs/DESIGN.md     design notes
```

## Reproducing the experiment

1. **Install** (Windows): WSL2 with Ubuntu 24.04 (`.wslconfig`: `memory=10GB`, `processors=6`),
   Docker Desktop with WSL integration, and Ollama for Windows with `OLLAMA_HOST=0.0.0.0:11434`
   (allow TCP port 11434 in Windows Firewall). Then `ollama pull llama3.2:3b` and
   `ollama pull nomic-embed-text`. In Ubuntu, install `make`, `python3-venv`, `kubectl`, `kind` and `helm`.
2. **Set up**:
   ```bash
   python3 -m venv .venv && source .venv/bin/activate
   make install
   make setup        # kind cluster, monitoring stack, Odoo, PostgreSQL, exporters, Chaos Mesh
   ```
   Create the Odoo database `erp` with demo data (admin / admin). Install the Sales and Inventory
   apps from the command line, because the experiment's two-minute request limit stops a browser install:
   ```bash
   kubectl -n erp exec deploy/odoo -- odoo -d erp -i sale_management,stock --stop-after-init --no-http \
     --db_host=postgres --db_user=odoo --db_password=odoo
   ```
3. **Run the experiment** (keep `make load` running in its own terminal):
   ```bash
   make check
   python scenarios/runner.py --runs 16 --normal-min 15 --max-fault-min 20 --recovery-min 5
   python scenarios/runner.py --runs 2 --faults NONE --normal-min 15 --max-fault-min 20 --recovery-min 5
   ```
4. **Evaluate**:
   ```bash
   make export && make train && make evaluate && make llm-eval
   make serve        # dashboard replaying the test runs: http://localhost:8000/dashboard/
   ```

`make tests` runs the automated tests. `make synthetic` generates clearly marked synthetic data for
trying the software; no result in the dissertation comes from synthetic data.

## Using another ERP

Copy `config/profiles/ifs-cloud.example.yaml`, map each signal to your monitoring queries, add
runbooks, and run with `ERP_PROFILE=config/profiles/<yours>.yaml`. Only read from production
systems, with written permission; never inject faults there.

