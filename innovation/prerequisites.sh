#!/usr/bin/env bash
# 在实验四虚拟机用普通账号执行。只缓存已锁定版本，并在使用前逐个校验。
set -euo pipefail
cd "$(dirname "$0")"
. ./paths.sh
fetch() {
  local name=$1 url=$2 digest=$3
  if ! test -s "$CACHE/$name"; then
    curl -fsSL --retry 3 --max-time 300 -o "$CACHE/$name.tmp" "$url"
    echo "$digest  $CACHE/$name.tmp" | sha256sum -c -
    mv -- "$CACHE/$name.tmp" "$CACHE/$name"
  fi
  (cd "$CACHE"; echo "$digest  $name" | sha256sum -c -)
}
fetch helm.tgz https://get.helm.sh/helm-v3.16.4-linux-amd64.tar.gz fc307327959aa38ed8f9f7e66d45492bb022a66c3e5da6063958254b9767d179
fetch kubernetes-dashboard-7.10.0.tgz https://github.com/kubernetes/dashboard/releases/download/kubernetes-dashboard-7.10.0/kubernetes-dashboard-7.10.0.tgz cb785a5ff62b5204d7d51a43387c0d48909779889ad419df82bf6fa0ce7c48f0
fetch operator.yaml https://raw.githubusercontent.com/prometheus-operator/prometheus-operator/v0.75.2/bundle.yaml fa1ab6d78e787a128110d5e26f6f9b37324e907930d46d26349e6da1d97ab3b6
fetch longhorn.yaml https://raw.githubusercontent.com/longhorn/longhorn/v1.8.2/deploy/longhorn.yaml e302545c8be950c1a3d2b1198ae58bba1316a6745693b1ef90831602625ad2a4
fetch prometheus_client-0.21.1-py3-none-any.whl https://files.pythonhosted.org/packages/ff/c2/ab7d37426c179ceb9aeb109a85cda8948bb269b7561a0be870cc656eefe4/prometheus_client-0.21.1-py3-none-any.whl 594b45c410d6f4f8888940fe80b5cc2521b305a1fafe1c58609ef715a001f301
tar -C "$CACHE" -xzf "$CACHE/helm.tgz" linux-amd64/helm
"$HELM" version --short
kubectl get nodes
kubectl apply -f 00-namespace.yaml
