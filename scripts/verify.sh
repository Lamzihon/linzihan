#!/usr/bin/env bash
# 只读验收。保留 HTTP 状态校验，避免把 404 或空白页视为正常。
set -euo pipefail
cd "$(dirname "$0")/.."
for target in default/redis default/flask-app ingress-nginx/ingress-nginx-controller monitoring/prometheus monitoring/grafana; do
  kubectl -n "${target%/*}" rollout status deployment/"${target#*/}" --timeout=120s
done
kubectl -n monitoring rollout status ds/node-exporter --timeout=90s
kubectl -n kube-system rollout status deploy/metrics-server --timeout=90s
kubectl wait --for=condition=Available apiservice/v1beta1.metrics.k8s.io --timeout=90s
# 基础环境使用 CPU 20%。业务请求速率策略由 delivery-plus 独立验证。
kubectl -n default get hpa flask-app -o json | jq -e '
  .spec as $h | $h.minReplicas == 2 and $h.maxReplicas == 10
  and $h.scaleTargetRef.name == "flask-app"
  and $h.behavior.scaleDown.stabilizationWindowSeconds == 60
  and ($h.metrics | length) == 1
  and $h.metrics[0].resource.name == "cpu"
  and $h.metrics[0].resource.target.averageUtilization == 20
  and (.status.currentMetrics[0].resource.current.averageUtilization | type) == "number"' >/dev/null
kubectl -n default get deploy flask-app -o json | jq -e '
  .spec.template.spec as $pod | $pod.terminationGracePeriodSeconds == 25 and
  any($pod.containers[]; .name == "flask" and .resources.requests.cpu == "100m" and
    (.lifecycle.preStop.exec.command[-1] | contains("sleep 10")) and
    .livenessProbe.terminationGracePeriodSeconds == 5)' >/dev/null
echo "default: 100m CPU request, 20% target, 2-10 replicas, 60s scale-down window"
kubectl -n default get ingress,pvc,hpa,networkpolicy
kubectl -n default get pvc redis-pvc -o jsonpath='{.status.phase}' | grep -qx Bound
kubectl -n default exec deploy/redis -- redis-cli PING | grep -qx PONG
for name in flask-service nginx-gateway; do
  kubectl -n default get svc "$name" -o jsonpath='{.spec.type}' | grep -qx ClusterIP
done
getent ahostsv4 delivery.example.com | awk 'NR==1{print $1}' | grep -qxF 192.168.80.134
# 每条路径只访问一次，保留首次失败。这里不登记或取走包裹。
for uri in / /register /dashboard /live /health; do
  status=$(curl --noproxy '*' -sS --max-time 6 -o /dev/null -w '%{http_code}' "http://delivery.example.com$uri")
  echo "$uri HTTP $status (retries=0)"
  test "$status" = 200
done
curl --noproxy '*' -sS --max-time 6 -w '%{http_code}' -o /dev/null http://delivery.example.com/no-such-path | grep -qx 404
curl --noproxy '*' -fsS --max-time 6 http://192.168.80.134:30300/api/dashboards/uid/delivery-lab | jq -e '.dashboard.panels | length == 10' >/dev/null
# 新启动后的服务发现可能尚在进行，等监控目标全部可采集。
for ((i=1;i<=24;i++)); do
  targets=$(curl --noproxy '*' -fsS --max-time 5 http://192.168.80.134:30900/api/v1/targets?state=active | jq -c '.data.activeTargets')
  if jq -e 'all(.[];.health=="up") and (map(.labels.job)|unique==["delivery","kubelet-cadvisor","node-exporter"]) and (map(select(.labels.job=="delivery"))|length>=2)' <<<"$targets" >/dev/null; then
    jq -r 'group_by(.labels.job)[] | "\(.[0].labels.job)  \(length) UP"' <<<"$targets"
    echo "Course checks passed"
    exit 0
  fi
  sleep 5
done
echo "请在 Prometheus Targets 检查采集失败原因" >&2
exit 1
