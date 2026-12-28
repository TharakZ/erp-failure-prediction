# ERP Technical Failure Prediction — ML + LLM framework

Predicts technical failures of an ERP system 5–30 minutes ahead from Prometheus metrics and
Loki logs, explains each alert in plain language with a local LLM, and shows everything on a
dashboard. Built and evaluated on Odoo 19 running on a local Kubernetes (kind) cluster.

> **Everything here is free and runs on a 16 GB Windows laptop (WSL2).**
> `docs/DESIGN.md` explains every design decision (use it for the Design chapter).

```
config/profiles/   ERP connector profiles (Odoo; IFS Cloud example)
deploy/            kind cluster, Helm values, Odoo + PostgreSQL manifests, setup.sh
load/              Locust: simulated ERP users with a business-day load curve
scenarios/         fault injection (F1–F8) + automatic failure detection + labels.csv
erpfail/           the middleware: collector, features, models, LLM layer, service, API
training/          export_history.py (real data), train.py, synthetic.py (software tests only)
evaluation/        evaluate.py (H1–H3), llm_eval.py (explanations + survey pack), analyse_survey.py (H4)
dashboard/         web dashboard (served by the API; demo mode for Vercel)
runbooks/odoo/     what each failure type means and what to do (used by the LLM)
tests/             pytest suite + dashboard screenshot script
```

---

## Compressed schedule (deadline 29 December)

| Day | Do | Command(s) |
| --- | --- | --- |
| **Mon 22** | Install tools, build the testbed, check every query | steps 1–4 below |
| **Tue 23** | Short test of each fault (~3 h), fix anything that does not fail; start experiments | `make test-faults`, then `make experiments RUNS=24` |
| **23 → 26** | Laptop runs experiments 24 h/day (≈ 24 runs/day). Write chapters meanwhile. Add one block of fault-free runs. | `make experiments RUNS=24` (repeat), `make baseline-runs` |
| **Sat 26** | Export, train, evaluate | `make export train evaluate` |
| **Sun 27** | LLM evaluation + survey; dashboard screenshots; demo snapshot | `make llm-eval`, `make serve`, screenshots |
| **28–29** | Results, discussion, conclusion, proofread, submit | – |

Aim for **≥ 60 fault runs + 8 fault-free runs**. With fewer, the method still works; report the
sample size honestly as a limitation.

---

## 1. Install (once)

Windows (PowerShell as admin): `wsl --install -d Ubuntu-24.04`, restart. Create
`C:\Users\<you>\.wslconfig`:

```
[wsl2]
memory=10GB
processors=6
swap=4GB
networkingMode=mirrored
```

Install **Docker Desktop** (WSL2 engine, enable Ubuntu integration) and **Ollama for Windows**;
set the user environment variable `OLLAMA_HOST=0.0.0.0:11434`, restart Ollama, then in PowerShell:

```
ollama pull llama3.2:3b
ollama pull nomic-embed-text
```

In Ubuntu:

```bash
sudo apt update && sudo apt install -y git make python3-venv python3-pip
curl -LO "https://dl.k8s.io/release/$(curl -Ls https://dl.k8s.io/release/stable.txt)/bin/linux/amd64/kubectl" && sudo install kubectl /usr/local/bin/
curl -Lo kind https://kind.sigs.k8s.io/dl/v0.30.0/kind-linux-amd64 && sudo install kind /usr/local/bin/
curl -fsSL https://raw.githubusercontent.com/helm/helm/main/scripts/get-helm-3 | bash

cd erp-failure-prediction
python3 -m venv .venv && source .venv/bin/activate
make install
```

## 2. Build the testbed (≈ 30 min)

```bash
make setup          # kind cluster, Prometheus, Grafana, Loki, Alloy, Odoo, PostgreSQL, exporters, Chaos Mesh
```

Open http://localhost:8069 → create database **erp**, tick **Demo data**, login `admin`/`admin`
(use the same password you set). Install **Sales**, **Inventory**, **Invoicing**.

## 3. Start the simulated users (own terminal, leave running)

```bash
source .venv/bin/activate && make load        # Locust web UI: http://localhost:8089
```

## 4. Check the data

```bash
make check          # every signal should say OK after ~10 minutes of load
```

Fix any `MISSING` signal in `config/profiles/odoo.yaml` (Prometheus → Graph shows the real metric
names). Log counts show OK even when nothing matched; check them in Grafana → Explore → Loki
while a fault test runs.

## 5. Run the experiments

```bash
make test-faults                 # one short run of each fault -> data/test_labels.csv (~3 h)
make experiments RUNS=24         # ~1 day; repeat until you have enough runs
make baseline-runs               # 8 fault-free runs for the false-alarm rate
```

Each run appends a row to `data/labels.csv`. Watch Grafana during the first runs: every fault
except F7 should show a build-up before the failure. If a fault never causes a failure, make it
stronger in `scenarios/runner.py` (for example a larger `size_mb` for F1).
If the laptop sleeps, runs break: set Windows power options to never sleep while plugged in.

## 6. Build the dataset, train, evaluate

```bash
make export      # data/erp_fail.parquet + data/log_samples.parquet (re-run any time; rebuilds all)
make train       # artifacts/model.joblib (+ metrics-only variant), about 1–3 min
make evaluate    # evaluation/results/results.md, CSVs and figures - paste into the Results chapter
```

## 7. Explanations and the questionnaire (H4)

Stop Locust first (the LLM needs the memory), then:

```bash
make llm-eval                                    # faithfulness, cause match, latency -> results/llm_eval.md
# optional 3B vs 8B comparison:
ollama pull llama3.1:8b
python evaluation/llm_eval.py --models llama3.2:3b,llama3.1:8b
```

Send `evaluation/survey/questionnaire.md` (with the consent form from your ethics approval) to
3–10 engineers. Enter answers in `evaluation/survey/responses.csv` (same columns as
`responses_template.csv`), then `python evaluation/analyse_survey.py`.

## 8. Dashboard

```bash
make serve                       # replays the test runs: http://localhost:8000
make live                        # or: predictions on the live ERP every minute
```

Screenshots for the dissertation: `python tests/screenshot_dashboard.py --out docs/screenshots`.
Grafana: add a panel with the query `erp_failure_risk` after adding a Prometheus scrape of
`host.docker.internal:8000/metrics` (optional).

**Vercel (examiner demo):** while `make serve` is running, `make demo-snapshot`, then deploy the
`dashboard` folder (Vercel → New Project → root directory `dashboard`, framework "Other").
The page shows the recorded snapshot when no API is reachable.

---

## Trying the software before you have data

```bash
make synthetic      # SYNTHETIC data -> train -> evaluate; then `make serve`
```

**Never report results computed from synthetic data.** Every synthetic row is marked, and the
scripts, results files and dashboard display a warning.

## Tests

```bash
make tests          # 18 tests: labels, features, forecaster, alerts, metrics, validator, LLM retry/fallback, end-to-end
```

## Using another ERP

Copy `config/profiles/ifs-cloud.example.yaml`, map each signal to your monitoring queries, add
runbooks, and run with `ERP_PROFILE=config/profiles/<yours>.yaml`. Only read from production
systems, with written permission; never inject faults there.
