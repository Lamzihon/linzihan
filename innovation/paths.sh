# 在项目外保存缓存、证书和测试结果，不放进 Git。
set -euo pipefail
export CACHE="$HOME/course-1224/cache"
export PROOF="$HOME/course-1224/proof"
export PRIVATE="$HOME/course-1224/private"
export HELM="$CACHE/linux-amd64/helm"
export NS=delivery-plus
mkdir -p "$CACHE" "$PROOF" "$PRIVATE"
chmod 700 "$PRIVATE"
test "$(hostname -s)" = openstack-vm
test "$(kubectl get node openstack-vm -o jsonpath='{.status.addresses[?(@.type=="InternalIP")].address}')" = 192.168.80.134
