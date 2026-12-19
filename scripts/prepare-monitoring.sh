#!/usr/bin/env bash
# 只在部署或更新监控组件时运行。kubelet.crt 是公开证书，私钥不离开节点。
set -euo pipefail
cd "$(dirname "$0")/.."
sudo install -d -o 65534 -g 65534 -m 750 /srv/k8s-advanced/prometheus
sudo install -d -o 472 -g 0 -m 750 /srv/k8s-advanced/grafana
kubectl apply -f monitoring.yaml
kubectl -n monitoring create configmap kubelet-public-cert \
  --from-file=/var/lib/kubelet/pki/kubelet.crt --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f node-exporter.yaml -f prometheus.yaml
kubectl -n monitoring rollout status ds/node-exporter --timeout=120s
kubectl -n monitoring rollout status deploy/prometheus --timeout=120s
bash scripts/apply-grafana.sh
