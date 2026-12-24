#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"; . ./paths.sh
base="http://$(kubectl -n "$NS" get svc parcel-prom -o jsonpath='{.spec.clusterIP}'):9090/api/v1"
url=/apis/custom.metrics.k8s.io/v1beta1/namespaces/$NS/pods/'*'/http_requests_per_second
echo 'ServiceMonitor / endpoints / state'
curl --noproxy '*' -fsS "$base/targets?state=active" | tee "$PROOF/targets.json" |
  jq -r '.data.activeTargets[] | [.scrapePool,.labels.pod,.health] | @tsv'
echo 'Prometheus rules'
curl --noproxy '*' -fsS "$base/rules" | jq -r '.data.groups[].rules[] | [.name,.health] | @tsv'
echo 'Alertmanager'
curl --noproxy '*' -fsS "$base/alertmanagers" | jq -r '.data.activeAlertmanagers[].url'
echo 'Custom metrics API / per Pod'
kubectl get --raw "$url" | tee "$PROOF/metrics-api.json" | jq -r '.items[]|[.describedObject.name,.metricName,.value]|@tsv'
jq -e '(.data.activeTargets | length >= 3) and all(.data.activeTargets[];.health=="up")' "$PROOF/targets.json" >/dev/null
jq -e '(.items|length)>=3 and all(.items[];.metricName=="http_requests_per_second")' "$PROOF/metrics-api.json" >/dev/null
