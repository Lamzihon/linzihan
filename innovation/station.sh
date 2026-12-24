#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"; . ./paths.sh
kubectl -n "$NS" create configmap station-code --from-file=station --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f 07-station.yaml
