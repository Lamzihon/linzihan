#!/usr/bin/env bash
# 不把实验四源代码、敏感配置或整棵项目目录作为构建上下文。运行时不依赖外网。
set -euo pipefail
cd "$(dirname "$0")/.."
image=delivery-lab-wsgi:3.0.2
wheel=waitress-3.0.2-py3-none-any.whl
sha=c56d67fd6e87c2ee598b76abdd4e96cfad1f24cacdea5078d382b1f9d7b5ed2e
url=https://files.pythonhosted.org/packages/8d/57/a27182528c90ef38d82b636a11f606b0cbb0e17588ed205435f8affe3368
docker image inspect delivery-app:v1 --format 'Local parent {{.Id}}'
work=$(mktemp -d)
trap 'rm -f -- "$work/$wheel" "$work/Dockerfile"; rmdir "$work"' EXIT
cp app/Dockerfile "$work/"
curl -fsS --proto '=https' --retry 2 --max-time 45 "$url/$wheel" -o "$work/$wheel"
(cd "$work" && printf '%s  %s\n' "$sha" "$wheel" | sha256sum -c -)
docker build --network=none -q -t "$image" "$work"
docker run --rm --network none --entrypoint python "$image" -c 'from importlib.metadata import version; print("Waitress",version("waitress"))'
docker save "$image" | ctr -n k8s.io images import - | tail -2
ctr -n k8s.io images ls -q | grep -F "docker.io/library/$image"
