#!/usr/bin/env bash
# APIService 只信任本次生成的服务证书。私钥保存在 Kubernetes Secret，不进项目。
set -euo pipefail
cd "$(dirname "$0")"; . ./paths.sh
old=$(kubectl get apiservice v1beta1.custom.metrics.k8s.io --ignore-not-found -o jsonpath='{.spec.service.name}')
[[ -z $old || $old = parcel-adapter ]] || { echo 'Another custom metrics API is installed' >&2; exit 1; }
if ! kubectl -n "$NS" get secret parcel-adapter-tls >/dev/null 2>&1; then
  umask 077
  scratch=$(mktemp -d "$PRIVATE/cert-XXXXXXXX")
  trap 'rm -f "$scratch/key" "$scratch/cert"; rmdir "$scratch"' EXIT
  openssl req -x509 -newkey rsa:2048 -nodes -days 365 \
    -subj '/CN=parcel-adapter.delivery-plus.svc' \
    -addext 'subjectAltName=DNS:parcel-adapter.delivery-plus.svc,DNS:parcel-adapter.delivery-plus.svc.cluster.local' \
    -addext 'extendedKeyUsage=serverAuth' -keyout "$scratch/key" -out "$scratch/cert" 2>/dev/null
  kubectl -n "$NS" create secret tls parcel-adapter-tls --cert="$scratch/cert" --key="$scratch/key"
fi
ca=$(kubectl -n "$NS" get secret parcel-adapter-tls -o jsonpath='{.data.tls\.crt}')
kubectl apply -f 06-adapter.yaml
kubectl -n "$NS" rollout status deployment/prometheus-adapter --timeout=90s
kubectl apply -f - <<EOF
apiVersion: apiregistration.k8s.io/v1
kind: APIService
metadata: {name: v1beta1.custom.metrics.k8s.io}
spec:
  group: custom.metrics.k8s.io
  version: v1beta1
  groupPriorityMinimum: 100
  versionPriority: 100
  service: {name: parcel-adapter, namespace: delivery-plus, port: 443}
  caBundle: $ca
EOF
kubectl wait --for=condition=Available apiservice/v1beta1.custom.metrics.k8s.io --timeout=60s
