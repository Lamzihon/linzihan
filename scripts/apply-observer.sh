#!/usr/bin/env bash
# 从唯一一份 Python 文件构建 ConfigMap，避免两份实现发生偏差。
set -euo pipefail
cd "$(dirname "$0")/.."
kubectl create configmap delivery-observer --from-file=app/observe.py \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f flask-config.yaml -f deploy.yaml -f hpa.yaml
kubectl rollout status deploy/flask-app --timeout=160s
