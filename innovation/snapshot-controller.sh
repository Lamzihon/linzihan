#!/usr/bin/env bash
# 仅在没有外部快照控制器的原生 kubeadm 集群中使用，集群已提供时直接跳过。
set -euo pipefail
cd "$(dirname "$0")"; . ./paths.sh
if kubectl get crd volumesnapshots.snapshot.storage.k8s.io >/dev/null 2>&1 &&
   ! test -f "$PRIVATE/owned-snapshot-controller"; then
  echo 'Use the existing CSI snapshot infrastructure.'; exit 0
fi
base=https://raw.githubusercontent.com/kubernetes-csi/external-snapshotter/v8.2.0
mkdir -p "$CACHE/snap"; cd "$CACHE/snap"
while read -r sha path; do
  f=${path##*/}
  if [[ ! -s $f ]];then curl -fsSL --retry 3 -o "$f" "$base/$path";fi
  echo "$sha  $f" |sha256sum -c -
done <<'ASSETS'
99c4ac480b6c9563be0d85599e29cc7b68b25a82d250b0e789726727551e8d38  deploy/kubernetes/snapshot-controller/rbac-snapshot-controller.yaml
faf5c93e57bcbfb0f5831a0ca93d869764980f3d113c8379a7ccb6464d5f910c  deploy/kubernetes/snapshot-controller/setup-snapshot-controller.yaml
75e6565aac2c0f2949ed13ea884bbaa388cb7be576b558b709cf1168e011828d  client/config/crd/snapshot.storage.k8s.io_volumesnapshotclasses.yaml
895a3c1e73b60f06a0deb566dd123d01bdf1b2efc5d5ff5231ff8bbcf42dafc7  client/config/crd/snapshot.storage.k8s.io_volumesnapshotcontents.yaml
b032116e987fb1d7d93cec7d942833adeb9d95c9bdc7e00c10b280c2fe4a6c33  client/config/crd/snapshot.storage.k8s.io_volumesnapshots.yaml
ASSETS
touch "$PRIVATE/owned-snapshot-controller"
for f in snapshot.storage.k8s.io_*.yaml rbac-snapshot-controller.yaml; do
  kubectl apply --server-side --field-manager=delivery-course -f "$f"
done
sed 's/^  replicas: 2$/  replicas: 1/' setup-snapshot-controller.yaml | kubectl apply -f -
