#!/usr/bin/env bash
# 首次启动才生成管理员口令，直接通过管道提交给集群，不写入源码、终端或截图。
set -euo pipefail
cd "$(dirname "$0")/.."
if ! kubectl -n monitoring get secret course-grafana-admin >/dev/null 2>&1; then
  openssl rand -hex 24 | tr -d '\n' | kubectl -n monitoring create secret generic course-grafana-admin --from-file=password=/dev/stdin
fi
python3 -m json.tool dashboards/delivery.json >/dev/null
kubectl -n monitoring create configmap delivery-dashboard --from-file=dashboards/delivery.json --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f grafana.yaml
kubectl -n monitoring rollout status deploy/grafana --timeout=120s
