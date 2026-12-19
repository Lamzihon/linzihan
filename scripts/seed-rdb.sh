#!/usr/bin/env bash
# 可选。只在一个尚未使用的空目录里将原 Redis RDB 转换成 Redis 7 AOF。
# 原快照只读挂载，不发送到远程仓库。不指定快照时无需运行本脚本。
set -euo pipefail
test "$(id -u)" = 0 || { echo '请通过 sudo 指定原 RDB 文件'; exit 1; }
src=$(realpath "${1:?RDB snapshot required}")
dest=/srv/k8s-advanced/redis
test -s "$src" && test -d "$dest" || exit 1
if test -n "$(ls -A "$dest")"; then echo "拒绝覆盖非空数据目录"; exit 1; fi
docker run --rm --network none --user 0:0 -v "$src:/old.rdb:ro" -v "$dest:/data" --entrypoint sh redis:7-alpine -ec '
  redis-check-rdb /old.rdb | tail -5
  cp /old.rdb /data/dump.rdb
  redis-server --dir /data --daemonize yes --logfile /tmp/redis-import.log --appendonly no
  sleep 1
  echo "Input keys"; redis-cli DBSIZE
  redis-cli CONFIG SET appendonly yes
  i=0
  until redis-cli INFO persistence | grep -q "^aof_rewrite_in_progress:0"; do
    sleep 0.2; i=$((i+1)); test "$i" -lt 100
  done
  redis-cli INFO persistence | grep -E "^aof_(enabled|last_bgrewrite_status|current_size)"
  redis-cli INFO persistence | grep -q "^aof_last_bgrewrite_status:ok"
  test -s /data/appendonlydir/appendonly.aof.manifest
  redis-cli SHUTDOWN SAVE
  chown -R redis:redis /data
'
echo "Redis AOF and RDB ready on $dest"
