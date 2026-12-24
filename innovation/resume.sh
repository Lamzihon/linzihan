#!/usr/bin/env bash
# 仅用于已安装创新组件的原实验四虚拟机。原项目脚本恢复控制面、Ingress 和基础应用。
set -euo pipefail
cd "$(dirname "$0")"
test "$(hostname -s)" = openstack-vm
ip -o -4 addr | grep -q '192\.168\.80\.134/'
sudo modprobe iscsi_tcp
sudo systemctl start iscsid
bash ../scripts/resume.sh
. ./paths.sh
bash storage-ready.sh
for app in redis station flask-app flask-app-v2 prometheus-operator prometheus-adapter parcel-alertmanager; do
  kubectl -n "$NS" rollout status deployment/"$app" --timeout=240s
done
for ((n=0; n<45; n++)); do
  if bash verify.sh; then exit 0; fi
  sleep 5
done
echo "Check metrics readiness, current HPA and canary weight before changing any resources." >&2
exit 1
