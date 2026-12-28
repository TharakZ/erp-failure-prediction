#!/usr/bin/env bash
# One-shot set-up of the whole testbed on a kind cluster (run inside Ubuntu/WSL2).
# Prerequisites: Docker Desktop (WSL2 engine), kind, kubectl, helm  — see README step 1.
# Safe to re-run: existing releases are upgraded instead of failing.
set -euo pipefail
cd "$(dirname "$0")"

say() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }

say "Creating kind cluster 'erp' (skipped if it exists)"
kind get clusters | grep -qx erp || kind create cluster --config kind.yaml

say "Adding Helm repositories"
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts >/dev/null
helm repo add grafana https://grafana.github.io/helm-charts >/dev/null
helm repo add chaos-mesh https://charts.chaos-mesh.org >/dev/null
helm repo update >/dev/null

say "Installing Prometheus + Grafana (kube-prometheus-stack)"
helm upgrade --install kps prometheus-community/kube-prometheus-stack \
  -n monitoring --create-namespace -f monitoring/kps-values.yaml --wait --timeout 10m

say "Installing Loki + Alloy"
helm upgrade --install loki grafana/loki -n monitoring -f monitoring/loki-values.yaml --wait --timeout 10m
helm upgrade --install alloy grafana/alloy -n monitoring -f monitoring/alloy-values.yaml --wait --timeout 5m

say "Deploying PostgreSQL + Odoo"
kubectl get ns erp >/dev/null 2>&1 || kubectl create namespace erp
kubectl apply -f erp/postgres.yaml
kubectl -n erp rollout status statefulset/postgres --timeout=5m
kubectl apply -f erp/odoo.yaml
kubectl -n erp rollout status deploy/odoo --timeout=10m || true

say "Installing exporters (PostgreSQL + blackbox health probe)"
helm upgrade --install pgexp prometheus-community/prometheus-postgres-exporter -n erp \
  --set config.datasource.host=postgres.erp.svc.cluster.local \
  --set config.datasource.user=odoo --set config.datasource.password=odoo \
  --set config.datasource.database=postgres \
  --set serviceMonitor.enabled=true --wait
helm upgrade --install bbox prometheus-community/prometheus-blackbox-exporter -n monitoring \
  --set serviceMonitor.enabled=true \
  --set serviceMonitor.defaults.interval=15s \
  --set "serviceMonitor.targets[0].name=odoo" \
  --set "serviceMonitor.targets[0].url=http://odoo.erp.svc.cluster.local:8069/web/health" \
  --wait

say "Installing Chaos Mesh"
helm upgrade --install chaos-mesh chaos-mesh/chaos-mesh -n chaos-mesh --create-namespace \
  --set chaosDaemon.runtime=containerd \
  --set chaosDaemon.socketPath=/run/containerd/containerd.sock \
  --set dashboard.create=false --wait --timeout 10m

cat <<'EOF'

Done. Next:
  1. Open http://localhost:8069 and create database "erp" WITH demo data
     (master password: any; login admin / admin). Install Sales, Inventory, Invoicing.
  2. Grafana:    http://localhost:3000   (admin / admin)
     Prometheus: http://localhost:9090/targets  -> postgres + blackbox targets should be UP
  3. Run:  python -m erpfail.check_profile   to test every query in the ERP profile.
EOF
