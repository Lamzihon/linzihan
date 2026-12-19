#!/usr/bin/env bash
# 课程虚拟机中 Docker 和 kubelet 使用不同的镜像存储，按需导入缺失镜像。
set -euo pipefail
images=(
  registry.aliyuncs.com/google_containers/nginx-ingress-controller:v1.13.9
  registry.aliyuncs.com/google_containers/kube-webhook-certgen:v1.6.9
  prom/prometheus:v2.47.0 grafana/grafana:10.2.2 prom/node-exporter:v1.7.0
)
for image in "${images[@]}"; do
  if sudo ctr -n k8s.io images ls -q | grep -Fx -e "$image" -e "docker.io/$image" >/dev/null; then
    echo "Cached $image"; continue
  fi
  sudo docker image inspect "$image" >/dev/null 2>&1 || sudo docker pull "$image"
  sudo docker save "$image" | sudo ctr -n k8s.io images import -
done
