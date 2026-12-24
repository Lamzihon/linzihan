#!/usr/bin/env bash
# 服务端试运行只能核验定义，不代替运行时验证。
set -euo pipefail
cd "$(dirname "$0")/.."; . ./paths.sh
for f in *.sh tests/*.sh; do bash -n "$f"; done
python3 -B - <<'PY'
import ast
from pathlib import Path
paths = sorted(Path('.').rglob('*.py'))
for p in paths:
    ast.parse(p.read_text(encoding='utf8'), str(p))
print('Python syntax:',len(paths),'OK')
print('Bash syntax:',len(list(Path('.').rglob('*.sh'))),'OK')
PY
n=0
for f in *.yaml tests/*.yaml; do
  result=$(kubectl apply --dry-run=server -f "$f" -o name)
  count=$(echo "$result" | wc -l)
  printf '%-26s   %2d objects\n' "$f" "$count"
  ((n+=count))
done
echo "Kubernetes server dry run: $n objects accepted"
