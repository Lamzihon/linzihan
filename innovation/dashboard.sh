#!/usr/bin/env bash
# 课程所需的归档版 Dashboard 独立放在 ClusterIP 后。按需临时转发，绝不启用匿名登录。
set -euo pipefail
cd "$(dirname "$0")"; . ./paths.sh
(cd "$CACHE"; echo "cb785a5ff62b5204d7d51a43387c0d48909779889ad419df82bf6fa0ce7c48f0  kubernetes-dashboard-7.10.0.tgz" | sha256sum -c -)
"$HELM" upgrade --install kubernetes-dashboard "$CACHE/kubernetes-dashboard-7.10.0.tgz" \
 -n kubernetes-dashboard --create-namespace --set kong.proxy.type=ClusterIP \
 --set app.ingress.enabled=false --set metrics-server.enabled=false --hide-notes
kubectl apply -f dashboard-reader.yaml
kubectl -n kubernetes-dashboard get svc kubernetes-dashboard-kong-proxy
