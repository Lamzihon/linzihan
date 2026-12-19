#!/usr/bin/env python3
"""单节点课程实验。限定站点、并发和请求数，每次只运行一个有限批次。"""
import argparse
import csv
import datetime as dt
import gzip
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import subprocess as sp
import time
import urllib.request

SITE = "http://delivery.example.com/"
N, C = 100000, 100
direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def kub(*args):
    return sp.check_output(["kubectl", "-n", "default", "--request-timeout=8s", *args], text=True)


def stamp():
    return dt.datetime.now().astimezone().isoformat(timespec="milliseconds")


def state():
    """按 Pod 名、IP、就绪标记和重启次数存档，排除正在终止的副本。"""
    items = json.loads(kub("get", "pods", "-l", "app=flask-app", "-o", "json"))["items"]
    out = {}
    for pod in items:
        if pod["metadata"].get("deletionTimestamp"):
            continue
        status = pod["status"]
        c = (status.get("containerStatuses") or [{}])[0]
        out[pod["metadata"]["name"]] = dict(ip=status.get("podIP"), ready=c.get("ready", False),
                                             restarts=c.get("restartCount", 0))
    return out


def hpa():
    h = json.loads(kub("get", "hpa", "flask-app", "-o", "json"))
    spec, status = h["spec"], h["status"]
    metrics = status.get("currentMetrics") or [{}]
    return dict(lo=spec["minReplicas"], hi=spec["maxReplicas"],
                desired=status.get("desiredReplicas"),
                cpu=metrics[0].get("resource", {}).get("current", {}).get("averageUtilization"))


def bounds(lo, hi):
    patch = json.dumps({"spec": {"minReplicas": lo, "maxReplicas": hi}})
    print(kub("patch", "hpa", "flask-app", "--type=merge", "-p", patch).strip(), lo, hi, flush=True)


def hits(pods, stage):
    """读取本组的业务计数器。扩容后新加入的 Pod 起点为零。"""
    result = {}
    for name, data in pods.items():
        if not data["ip"]:
            continue
        try:
            with direct.open("http://" + data["ip"] + ":9101/metrics", timeout=2) as response:
                body = response.read().decode()
            vals = re.findall('^delivery_http_requests_total\\{stage="' + stage +
                              '",result="(ok|other)"\\} ([0-9]+)$', body, re.M)
            if len(vals) == 2:
                result[name] = {key: int(val) for key, val in vals}
        except OSError:
            pass
    return result


def baseline(wanted):
    """连续 70 秒端点不变且网站可用，隔离前一批 HPA 延迟和缩容瞬间的路由变化。"""
    last = None
    since = time.monotonic()
    until = since + 420
    while time.monotonic() < until:
        pods = state()
        live = len(pods) == wanted and all(x["ready"] for x in pods.values())
        if live:
            try:
                req = urllib.request.Request(SITE, headers={"X-Course-Run": "check"})
                with direct.open(req, timeout=3) as r:
                    live = (r.status == 200 and r.headers.get("X-Served-By") in pods and
                            len(r.read()) > 500)
            except OSError:
                live = False
        if not live or last != pods:
            since = time.monotonic()
        if live and time.monotonic() - since >= 70:
            return pods
        last = pods
        time.sleep(5)
    raise TimeoutError("连续 70 秒就绪检查未通过")


def run(stage, out, sustained=False):
    count_limit = 400000 if sustained else N
    # 只允许访问本机单节点课程集群。先核对 DNS、节点地址和已有 HPA 策略。
    ip = socket.gethostbyname("delivery.example.com")
    nodes = json.loads(kub("get", "nodes", "-o", "json"))["items"]
    assert len(nodes) == 1 and any(x["type"] == "InternalIP" and x["address"] == ip
                                    for x in nodes[0]["status"]["addresses"])
    assert ip.startswith("192.168.") and shutil.which("ab")
    before = hpa()
    if (before["lo"], before["hi"]) != (2, 10):
        raise RuntimeError("请先核对并恢复 hpa.yaml")
    out.mkdir(parents=True, exist_ok=False)
    print("Run", stage, "at", ip, "| HPA", before, flush=True)
    target = 1 if stage == "single" else 2
    fixed = stage != "elastic"
    ab = None
    try:
        if fixed:
            bounds(target, target)
            kub("scale", "deploy/flask-app", "--replicas=" + str(target))
        print("70 s stable endpoints + homepage precheck", flush=True)
        p0 = baseline(target)
        a = hits(p0, stage)
        assert len(a) == target
        cmd = ["ab", "-n", str(count_limit), "-c", str(C), "-H", "X-Course-Run: " + stage,
               "-e", "percentiles.csv", "-g", "times.tsv", SITE]
        print(" ".join(cmd[:6]), '"' + cmd[6] + '"', " ".join(cmd[7:]), flush=True)
        start = time.time()
        begin = stamp()
        print("Start", begin, flush=True)
        (out / "start.json").write_text(json.dumps(dict(stage=stage,start=start,before=a,
            replicas=p0,cmd=cmd),indent=2))
        with (out / "ab.txt").open("w") as log, (out / "progress.txt").open("w") as err, \
                (out / "pods.csv").open("w", newline="") as history:
            w = csv.writer(history)
            w.writerow(["time", "seconds", "ready", "total", "desired", "hpa_cpu_pct", "pods"])
            ab = sp.Popen(cmd, cwd=out, stdout=log, stderr=err, env={**os.environ,"LC_ALL":"C"})
            last = None
            peak = 0
            stopped = False
            while True:
                p = state()
                now = hpa()
                count = sum(x["ready"] for x in p.values())
                peak = max(peak, count)
                elapsed = round(time.time()-start, 2)
                w.writerow([stamp(), elapsed, count, len(p), now["desired"], now["cpu"], json.dumps(p)])
                history.flush()
                if (count, len(p)) != last:
                    print(f"+{elapsed:6.2f} s  ready {count}/{len(p)}   HPA CPU {now['cpu']}%",flush=True)
                    last = (count, len(p))
                if not stopped:
                    if elapsed > 600:
                        raise TimeoutError("单次压测上限为 600 秒")
                    try:
                        rc = ab.wait(timeout=4.6)
                    except sp.TimeoutExpired:
                        continue
                    end = time.time()
                    stopped = True
                    print("End", stamp(), "exit", rc, flush=True)
                    if rc:
                        raise RuntimeError("检查 progress.txt")
                    p1 = state()
                    b = hits(p1, stage)
                    # 缺失、重启或缩容会导致计数不完整，由总量和 Pod 状态两项校验。
                    delta = {n: b[n]["ok"]-a.get(n, {}).get("ok", 0) for n in b}
                    other = sum(b[n]["other"]-a.get(n, {}).get("other",0) for n in b)
                    result = dict(stage=stage,n=count_limit,concurrency=C,start=start,end=end,before=a,after=b,
                                  ok=delta,other=other,pods_before=p0,pods_after=p1)
                    (out/"result.json").write_text(json.dumps(result,indent=2))
                    for line in (out/"ab.txt").read_text().splitlines():
                        if re.search("Time taken|Complete requests|Failed requests|Non-2xx|Requests per second|^ +(?:50|95|99)%",line):
                            print(line)
                    print("Per-Pod 2xx (suffix)"," ".join(k[-5:]+"="+str(v) for k,v in sorted(delta.items())))
                    print("Total 2xx",sum(delta.values()),"other",other,flush=True)
                    if stage != "elastic":
                        break
                if time.time()-end >= 240 or (time.time()-end > 35 and len(p) == count == 2):
                    break
                time.sleep(4.6)
        print("Peak ready:",peak)
        with (out/"times.tsv").open("rb") as raw, gzip.open(out/"times.tsv.gz","wb") as gz:
            shutil.copyfileobj(raw, gz)
        (out/"times.tsv").unlink()
    finally:
        if ab is not None and ab.poll() is None:
            ab.terminate()
            ab.wait(timeout=10)
        if fixed:
            bounds(before["lo"], before["hi"])
        print("After", hpa(), flush=True)


if __name__ == "__main__":
    def interrupt(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGHUP, interrupt)
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=["single", "double", "elastic"])
    parser.add_argument("--out", type=Path, required=True, help="新的结果目录，不可重复使用")
    parser.add_argument("--sustained", action="store_true", help="仅用于弹性组，将请求上限从十万改为四十万")
    args = parser.parse_args()
    if args.sustained and args.stage != "elastic":
        parser.error("仅弹性组允许延长压力窗口")
    run(args.stage, args.out.expanduser().resolve(), args.sustained)