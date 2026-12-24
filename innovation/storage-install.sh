#!/usr/bin/env bash
# 专用教学集群安装 Longhorn，保留原静态卷。不设为默认存储类，不重建磁盘。
set -euo pipefail
cd "$(dirname "$0")"; . ./paths.sh
(cd "$CACHE"; echo 'e302545c8be950c1a3d2b1198ae58bba1316a6745693b1ef90831602625ad2a4  longhorn.yaml' | sha256sum -c -)
if kubectl get namespace longhorn-system >/dev/null 2>&1 && ! test -f "$PRIVATE/owned-longhorn"; then
  echo "Existing storage controller detected. Only apply 01-redis.yaml after checking the driver." >&2; exit 2
fi
command -v iscsiadm >/dev/null
sudo modprobe iscsi_tcp
sudo systemctl start iscsid
systemctl is-active iscsid
touch "$PRIVATE/owned-longhorn"
# 只用 RWO 块卷。单节点不能承诺跨主机容灾。
sed -e 's|storageclass.kubernetes.io/is-default-class: "true"|storageclass.kubernetes.io/is-default-class: "false"|' \
    -e 's|numberOfReplicas: "3"|numberOfReplicas: "1"|' \
    -e 's|reclaimPolicy: "Delete"|reclaimPolicy: "Retain"|' \
    -e '/^    priority-class: longhorn-critical$/a\    default-replica-count: 1\n    allow-collecting-longhorn-usage-metrics: false\n    upgrade-checker: false\n    guaranteed-instance-manager-cpu: 5' \
    -e 's/^  replicas: 2$/  replicas: 1/' \
    -e '/^          - name: CSI_ATTACHER_IMAGE$/i\          - {name: CSI_ATTACHER_REPLICA_COUNT, value: "1"}\n          - {name: CSI_PROVISIONER_REPLICA_COUNT, value: "1"}\n          - {name: CSI_RESIZER_REPLICA_COUNT, value: "1"}\n          - {name: CSI_SNAPSHOTTER_REPLICA_COUNT, value: "1"}' \
    "$CACHE/longhorn.yaml" | kubectl apply --server-side --field-manager=delivery-course -f - > "$PROOF/storage-install.txt"
tail -8 "$PROOF/storage-install.txt"
kubectl get ds,deployment -n longhorn-system
