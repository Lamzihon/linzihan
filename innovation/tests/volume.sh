#!/usr/bin/env bash
# 仅供独立实验命名空间。快照先留存 before，再写 after，验证两个挂载点的隔离。
set -euo pipefail
cd "$(dirname "$0")/.."
. ./paths.sh
k() { kubectl -n "$NS" "$@"; }
redis() { local app=$1; shift; k exec "deploy/$app" -- redis-cli --raw "$@"; }
podid() { k get pod -l app=redis -o jsonpath='{.items[0].metadata.uid}'; }
pv() { k get pvc "$1" -o jsonpath='{.spec.volumeName}'; }
verify() {
  local app=$1 marker=$2 expected code shelf current
  code=$(cat "$PROOF/test-parcel.txt")
  shelf=$(redis "$app" HGET "pkg:$code" shelf)
  current=$(redis "$app" GET course:snapshot)
  expected=$(redis "$app" HGET "pkg:$code" status)
  echo "$app   marker=$current   parcel=$code   shelf=$shelf   state=$expected"
  test "$shelf" = 'T区-04层' && test "$expected" = pending && test "$marker" = "$current" || return 1
}
test "$(k get pvc redis-data -o jsonpath='{.spec.storageClassName}')" = course-longhorn
case "$1" in
  snap)
    if [ -n "$(k get volumesnapshot parcel-before --ignore-not-found -o name)" ]; then
      echo 'Existing snapshot preserved. Use check or restore.'; exit 1
    fi
    test "$(redis redis ZCARD packages:pending)" = 1
    code=$(redis redis ZRANGE packages:pending 0 0)
    test "$(redis redis HGET "pkg:$code" shelf)" = 'T区-04层'
    test "$(redis redis EXISTS course:snapshot)" = 0
    echo "$code" > "$PROOF/test-parcel.txt"
    podid > "$PROOF/redis-before.uid"
    pv redis-data > "$PROOF/redis-before.pv"
    echo "original UID    $(podid)"
    echo "volume          $(pv redis-data)"
    redis redis SET course:snapshot before NX | grep -x OK
    redis redis SAVE | grep -x OK
    sleep 2
    verify redis before
    kubectl apply -f tests/snapshot.yaml
    k wait --for=jsonpath='{.status.readyToUse}'=true volumesnapshot/parcel-before --timeout=180s
    k get volumesnapshot parcel-before -o json | tee "$PROOF/snapshot.json" |
      jq -r '[.metadata.name,.spec.source.persistentVolumeClaimName,.status.readyToUse,.status.restoreSize] | @tsv'
    ;;
  restart)
    test "$(k get volumesnapshot parcel-before -o jsonpath='{.status.readyToUse}')" = true
    test "$(pv redis-data)" = "$(cat "$PROOF/redis-before.pv")"
    verify redis before
    redis redis SET course:snapshot after XX | grep -x OK
    redis redis SAVE | grep -x OK
    sleep 2
    k rollout restart deployment/redis
    k rollout status deployment/redis --timeout=240s
    echo "original UID    $(cat "$PROOF/redis-before.uid")"
    echo "new UID         $(podid)"
    echo "same volume     $(pv redis-data)"
    test "$(podid)" != "$(cat "$PROOF/redis-before.uid")"
    test "$(pv redis-data)" = "$(cat "$PROOF/redis-before.pv")"
    verify redis after
    ;;
  restore)
    test "$(k get volumesnapshot parcel-before -o jsonpath='{.status.readyToUse}')" = true
    verify redis after
    kubectl apply -f tests/restore.yaml
    k scale deployment/restore-check --replicas=1
    k rollout status deployment/restore-check --timeout=300s
    echo "source volume   $(pv redis-data)"
    echo "restore volume  $(pv restore-check)"
    test -n "$(pv restore-check)"
    test "$(pv redis-data)" != "$(pv restore-check)"
    verify redis after
    verify restore-check before
    k scale deployment/restore-check --replicas=0
    ;;
  check)
    verify redis after
    k get volumesnapshot parcel-before -o custom-columns='NAME:.metadata.name,READY:.status.readyToUse,SIZE:.status.restoreSize'
    k get pvc -o custom-columns='PVC:.metadata.name,CLASS:.spec.storageClassName,PHASE:.status.phase'
    ;;
  *) echo "usage: bash tests/volume.sh snap|restart|restore|check"; exit 2 ;;
esac
