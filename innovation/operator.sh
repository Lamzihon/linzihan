#!/usr/bin/env bash
# 使用上游 CRD。只让控制器管理本实验的命名空间，不接管原有 Prometheus。
set -euo pipefail
cd "$(dirname "$0")"; . ./paths.sh
(cd "$CACHE"; echo 'fa1ab6d78e787a128110d5e26f6f9b37324e907930d46d26349e6da1d97ab3b6  operator.yaml' | sha256sum -c -)
# 有其他团队管理的 Operator 或 CRD 时必须先评估版本，避免争用。
if kubectl get crd prometheuses.monitoring.coreos.com >/dev/null 2>&1 &&
   ! kubectl -n "$NS" get deploy prometheus-operator >/dev/null 2>&1 &&
   ! test -e "$PRIVATE/managed-operator"; then
  echo 'An existing Prometheus Operator was found. Reuse its CRDs instead.' >&2; exit 2
fi
touch "$PRIVATE/managed-operator"
sed -e 's/namespace: default$/namespace: delivery-plus/' \
    -e 's|--kubelet-service=kube-system/kubelet|--namespaces=delivery-plus|' \
    "$CACHE/operator.yaml" | kubectl apply --server-side --field-manager=delivery-course -f -
kubectl -n "$NS" get deploy/prometheus-operator
