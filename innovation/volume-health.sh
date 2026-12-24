#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"; . ./paths.sh
for name in redis-data station-events; do
  pv=$(kubectl -n "$NS" get pvc "$name" -o jsonpath='{.spec.volumeName}')
  test -n "$pv"
  kubectl -n longhorn-system get volumes.longhorn.io "$pv" -o json | jq -er --arg name "$name" '
   select(.status.state=="attached" and .status.robustness=="healthy") |
   [$name,.metadata.name,.status.state,.status.robustness,.status.currentNodeID] | @tsv'
done
kubectl -n "$NS" exec deploy/redis -- redis-cli PING | grep -x PONG
kubectl -n "$NS" exec deploy/station -- python -c 'import sqlite3; print("Notification DB:", sqlite3.connect("file:/data/alerts.db?mode=ro",uri=True).execute("PRAGMA quick_check").fetchone()[0])'
