#!/usr/bin/env bash
# 从普通用户的终端运行。仅针对实验四的 Ubuntu 快照，不编辑 fstab 或系统服务的开机策略。
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ "$(hostname -s)" != openstack-vm ]] || ! ip -o -4 addr | grep -q '192\.168\.80\.134/'; then
  echo "与原课程节点不一致，请先核对地址和清单"
  exit 1
fi
if swapon --noheadings --show=NAME | grep -qx /swap.img; then sudo swapoff /swap.img; fi
if swapon --noheadings --show=NAME | grep -q .; then
  echo "发现其他交换设备，请先核对" >&2
  exit 1
fi
# 同一节点的 OpenStack 控制服务与本实验争用 2379 和 80。只停止当前运行实例。
for unit in devstack@etcd apache2; do
  if systemctl is-active --quiet "$unit"; then sudo systemctl stop "$unit"; fi
done
for unit in containerd kubelet; do
  if ! systemctl is-active --quiet "$unit"; then sudo systemctl start "$unit"; fi
done
for ((i=1;i<=75;i++)); do
  if kubectl --request-timeout=3s get --raw /readyz 2>/dev/null | grep -qx ok; then break; fi
  sleep 2
done
kubectl wait --for=condition=Ready node/openstack-vm --timeout=120s
kubectl get nodes
kubectl get pod -A --field-selector=status.phase!=Succeeded -o wide
bash scripts/verify.sh
