#!/usr/bin/env bash
# 先完成 cpu1 与 qps1，再按 Q→C、C→Q 顺序交叉复测。一次只运行一项。
set -euo pipefail
cd "$(dirname "$0")/.."
. ./paths.sh
for first in cpu1 qps1; do
  test "$(tail -n 1 "$PROOF/$first.log")" = 'exit=0'
done
for label in qps2 cpu2 cpu3 qps3; do
  if [[ -f "$PROOF/$label.log" ]]; then
    test "$(tail -n 1 "$PROOF/$label.log")" = 'exit=0'
    echo "$label already checked"
    continue
  fi
  bash tests/start.sh "$label"
  ok=0
  for ((i=0;i<240;i++)); do
    if grep -q '^exit=' "$PROOF/$label.log"; then
      tail -n 4 "$PROOF/$label.log"
      test "$(tail -n 1 "$PROOF/$label.log")" = 'exit=0'
      ok=1
      break
    fi
    sleep 2
  done
  test "$ok" = 1
done
python3 -B tests/review.py "$PROOF"
