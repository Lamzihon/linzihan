#!/usr/bin/env bash
# 在 SSH 终端发起一个实验，阻止同机的两种压测相互干扰。
set -euo pipefail
cd "$(dirname "$0")/.."
. ./paths.sh
name=$1
case "$name" in
  canary) job=(python3 -B -u tests/canary.py) ;;
  cpu[1-9]|qps[1-9]) job=(python3 -B -u tests/compare.py "$name") ;;
  *) echo "Use canary, cpu1, qps1, ..."; exit 2 ;;
esac
test -r "${job[3]}"
exec 9>"$PRIVATE/traffic.lock"
flock -n 9 || { echo 'Another test is active.'; exit 1; }
if test -s "$PROOF/$name.log"; then
  echo "Existing evidence preserved. Choose another run or archive the old evidence first."
  exit 1
fi
nohup bash -c '"$@"; rc=$?; echo "exit=$rc"; exit "$rc"' -- "${job[@]}" \
  < /dev/null > "$PROOF/$name.log" 2>&1 &
echo "$name started pid=$!"
echo "tail -n 12 $PROOF/$name.log"
