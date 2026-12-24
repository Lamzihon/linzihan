#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"; . ./paths.sh
# 等待 CSI、引擎与实例管理器同时可用，避免控制面就绪但没有可调度的卷副本。
lh=(kubectl -n longhorn-system)
for ((t=0;t<240;t++)); do
  if kubectl get csidriver driver.longhorn.io >/dev/null 2>&1 &&
     "${lh[@]}" get ds longhorn-csi-plugin -o json | jq -e '.status.numberReady>=1' >/dev/null &&
     "${lh[@]}" get engineimages.longhorn.io -o json | jq -e 'any(.items[]; .status.state=="deployed" and .status.nodeDeploymentMap["openstack-vm"]==true)' >/dev/null &&
     "${lh[@]}" get instancemanagers.longhorn.io -o json | jq -e 'any(.items[]; .status.currentState=="running" and .spec.nodeID=="openstack-vm")' >/dev/null; then
    echo 'Longhorn CSI, engine and instance manager ready'
    "${lh[@]}" get instancemanagers.longhorn.io
    exit 0
  fi
  sleep 5
done
echo "Storage stack is not ready" >&2; exit 1
