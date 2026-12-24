#!/usr/bin/env bash
# 前置对照只允许在空库首次部署时运行。上线后仅测拒绝和允许，绝不为重测关闭策略。
set -euo pipefail
cd "$(dirname "$0")/.."; . ./paths.sh
k=(kubectl -n "$NS")
case "${1:-after}" in
  before)
    if "${k[@]}" get networkpolicy redis-from-flask >/dev/null 2>&1;then echo "Policy already enabled. Baseline skipped.";exit 0;fi
    test "$("${k[@]}" exec deploy/redis -- redis-cli DBSIZE)" = 0
    "${k[@]}" create -f tests/client.yaml
    "${k[@]}" wait --for=condition=Ready pod/network-test --timeout=60s
    "${k[@]}" exec network-test -- timeout 3 redis-cli -h redis-service PING | grep -x PONG
    ;;
  after)
    "${k[@]}" get networkpolicy redis-from-flask
    if ! "${k[@]}" get pod network-test >/dev/null 2>&1;then
      "${k[@]}" create -f tests/client.yaml
      "${k[@]}" wait --for=condition=Ready pod/network-test --timeout=60s
    fi
    test "$("${k[@]}" get pod network-test -o jsonpath='{.metadata.labels.app}')" = network-test
    sleep 2
    # 连通 DNS 与普通业务端点，再验证 Redis 目标超时，防止把网络整体中断错判为策略有效。
    "${k[@]}" exec network-test -- sh -c 'wget -q -O- -T 4 http://flask-service/health; echo'
    rc=0
    "${k[@]}" exec network-test -- timeout 3 redis-cli -h redis-service PING 2>&1 || rc=$?
    echo "Network test -> Redis TCP/6379: exit $rc (expected timeout)"
    case $rc in 124|137|143) true ;; *) exit 1 ;; esac
    "${k[@]}" exec deploy/flask-app -- python -c 'import redis;print("Flask -> Redis:",redis.Redis(host="redis-service",socket_connect_timeout=3).ping())'
    "${k[@]}" delete pod network-test --wait=false
    ;;
  *) exit 2 ;;
esac
