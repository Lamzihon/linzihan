#!/usr/bin/env bash
# 现场检查只做读取。保留缓存及测试结果，禁止重放写入和故障。
set -euo pipefail
cd "$(dirname "$0")"; . ./paths.sh
k() { kubectl -n "$NS" "$@"; }
for app in flask-app flask-app-v2 redis station prometheus-adapter prometheus-operator parcel-alertmanager; do
  k get deployment "$app" -o json | jq -e '
    .status.availableReplicas >= 1 and .status.availableReplicas == .spec.replicas
    and .status.updatedReplicas == .spec.replicas' >/dev/null
done
echo 'Ready: both releases, Redis, station, adapter, operator and Alertmanager'
python3 -B tests/routes.py
k get networkpolicy redis-from-flask station-ingress -o name
bash volume-health.sh
id=system:serviceaccount:delivery-plus:course-viewer
kubectl auth can-i list pods -n "$NS" --as="$id" --quiet
for perm in "get secrets" "delete pods"; do
  if v=$(kubectl auth can-i $perm -n "$NS" --as="$id"); then echo "Unexpected grant: $perm"; exit 1; fi
  test "$v" = no
done
kubectl -n kubernetes-dashboard get deploy -o json |
  jq -er 'select((.items | length)>=5 and all(.items[];.status.availableReplicas>=1)) |
          "Dashboard: \(.items|length) ready, viewer may list pods, cannot get secrets or delete pods"'
k get ingress parcel-canary -o json | jq -er '.metadata.annotations["nginx.ingress.kubernetes.io/canary-weight"] |
  select(. == "0") | "canary weight: "+.'
kubectl get apiservice v1beta1.custom.metrics.k8s.io -o json |
  jq -e 'any(.status.conditions[]; .type=="Available" and .status=="True")' >/dev/null
k get hpa flask-app -o json | jq -er 'select(.spec.metrics[0].pods.metric.name=="http_requests_per_second"
  and .spec.metrics[0].pods.target.averageValue=="15" and .status.currentMetrics[0].pods.current.averageValue!=null
  and any(.status.conditions[]; .type=="ScalingActive" and .status=="True")) |
  "HPA http_requests_per_second: \(.status.currentMetrics[0].pods.current.averageValue)/15, replicas: \(.status.currentReplicas)"'
base="http://$(k get svc parcel-prom -o jsonpath='{.spec.clusterIP}'):9090/api/v1"
curl --noproxy '*' -fsS "$base/targets?state=active" |
  jq -er 'select((.data.activeTargets|length)>=3 and all(.data.activeTargets[];.health=="up")) |
          "ServiceMonitor: \(.data.activeTargets|length) targets up"'
curl --noproxy '*' -fsS "$base/rules" |
  jq -er '.data.groups[].rules[] | select(.name=="ParcelTrafficHigh" and .health=="ok") | "Alert rule \(.name): \(.state)"'
curl --noproxy '*' -fsS "$base/alertmanagers" | jq -e '.data.activeAlertmanagers | length >= 1' >/dev/null
echo 'delivery-plus verification passed'
