# Run `make help` for the list. All commands run from the repository root (Ubuntu/WSL2).
PY ?= python3
DATA ?= data/erp_fail.parquet
RUNS ?= 24

.PHONY: help setup install check load test-faults experiments baseline-runs export train evaluate llm-eval \
        serve live demo-snapshot tests synthetic clean

help:
	@grep -E '^[a-z-]+:.*?## ' Makefile | awk -F':.*?## ' '{printf "  make %-14s %s\n", $$1, $$2}'

install:        ## install Python packages into the active venv
	$(PY) -m pip install -r requirements.txt

setup:          ## create the kind cluster and install Odoo, Prometheus, Loki, Grafana, Chaos Mesh
	bash deploy/setup.sh

check:          ## test every query in the ERP profile against the running stack
	$(PY) -m erpfail.check_profile

load:           ## start the simulated ERP users (keep running in its own terminal)
	locust -f load/locustfile.py --host http://localhost:8069 --autostart

test-faults:    ## one short run of each fault, to check each causes a failure (~3 h)
	$(PY) scenarios/runner.py --runs 8 --normal-min 5 --max-fault-min 20 --recovery-min 5 --out data/test_labels.csv

experiments:    ## fault-injection runs (RUNS=24 is about one day)
	$(PY) scenarios/runner.py --runs $(RUNS)

baseline-runs:  ## fault-free runs, for the false-alarm rate
	$(PY) scenarios/runner.py --runs 8 --faults NONE

export:         ## build data/erp_fail.parquet from Prometheus/Loki + data/labels.csv
	$(PY) training/export_history.py --labels data/labels.csv --out $(DATA)

train:          ## train all models (uses $(DATA))
	$(PY) training/train.py --data $(DATA)

evaluate:       ## test-set results, hypothesis tests H1-H3 and figures -> evaluation/results/
	$(PY) evaluation/evaluate.py --data $(DATA)

llm-eval:       ## explanation faithfulness + latency, and the H4 questionnaire pack
	$(PY) evaluation/llm_eval.py --data $(DATA) --models llama3.2:3b

serve:          ## API + dashboard, replaying the test runs (http://localhost:8000)
	MODE=replay REPLAY_DATA=$(DATA) $(PY) -m uvicorn erpfail.api:app --port 8000

live:           ## API + dashboard on the live ERP
	MODE=live $(PY) -m uvicorn erpfail.api:app --port 8000

demo-snapshot:  ## save the running API's data into dashboard/demo (for Vercel)
	$(PY) evaluation/export_demo.py --api http://localhost:8000

tests:          ## run the automated tests
	$(PY) -m pytest -q

synthetic:      ## SYNTHETIC data to try the software (never report results from it)
	$(PY) training/synthetic.py --runs 120
	$(PY) training/train.py --data data/SYNTHETIC_test_dataset.parquet
	$(PY) evaluation/evaluate.py --data data/SYNTHETIC_test_dataset.parquet

clean:          ## remove trained models, results and the service database
	rm -rf artifacts/*.joblib artifacts/*.json evaluation/results data/service.sqlite
