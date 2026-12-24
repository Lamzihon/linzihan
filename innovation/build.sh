#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"; . ./paths.sh
wheel=prometheus_client-0.21.1-py3-none-any.whl
(cd "$CACHE"; echo "594b45c410d6f4f8888940fe80b5cc2521b305a1fafe1c58609ef715a001f301  $wheel" | sha256sum -c -)
mkdir -p "$CACHE/build"
cp "app/serve.py" "app/Dockerfile" "$CACHE/$wheel" "$CACHE/build/"
sudo docker build --network none --pull=false -t delivery-plus:1.0 "$CACHE/build"
sudo docker save delivery-plus:1.0 | sudo ctr -n k8s.io images import -
sudo crictl -r unix:///run/containerd/containerd.sock images | grep delivery-plus
