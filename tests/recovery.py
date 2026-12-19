#!/usr/bin/env python3
"""只操作课程快递系统中的一个副本。每次实验保存 Pod 状态和真实查询结果。"""
import argparse
import csv
import datetime as dt
import json
from pathlib import Path
import re
import subprocess as sp
import threading
import time
import urllib.request

def kub(*args):
    return sp.check_output(["kubectl", "-n", "default", "--request-timeout=8s", *args], text=True)

def pods():
    items = json.loads(kub("get","po","-l","app=flask-app","-o","json"))["items"]
    result = {}
    for p in items:
        meta = p["metadata"]
        if meta.get("deletionTimestamp"):
            continue
        cs = (p["status"].get("containerStatuses") or [{}])[0]
        result[meta["name"]] = (meta["uid"], cs.get("ready",False), cs.get("restartCount",0))
    return result

def now():
    return dt.datetime.now().astimezone().isoformat(timespec="milliseconds")

def query(stop, out, tail, code):
    # 每个请求独立计时。查询必须出现目标编号和取件状态，不能只看 HTTP 状态码。
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    while not stop.is_set():
        start = time.monotonic()
        stamp = now()
        try:
            req = urllib.request.Request("http://delivery.example.com/query?phone="+tail,
                                         headers={"X-Course-Run":"recovery"})
            with opener.open(req, timeout=1.6) as r:
                body = r.read().decode()
                ok = r.status == 200 and code in body and "已取件" in body
                status, who = r.status, r.headers.get("X-Served-By","-")
        except Exception as exc:
            ok, status, who = False, type(exc).__name__, "-"
        out.append([stamp,round((time.monotonic()-start)*1000,1),status,who,int(ok)])
        stop.wait(max(0,0.5-(time.monotonic()-start)))

def write_csv(path, header, rows):
    with path.open("w",encoding="utf-8",newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)

def main():
    a = argparse.ArgumentParser()
    a.add_argument("mode", choices=("stall","delete"))
    a.add_argument("suffix")
    a.add_argument("code")
    a.add_argument("--out", type=Path, required=True)
    x = a.parse_args()
    assert re.fullmatch("[0-9]{4}",x.suffix) and re.fullmatch("[0-9A-Z]{2}-[0-9A-Z]{4}",x.code)
    x.out.mkdir(exist_ok=True,parents=True)
    baseline=pods()
    assert len(baseline)==2 and all(p[1] for p in baseline.values()),"需要两个同时就绪的副本"
    victim=sorted(baseline)[0]
    uid, _, count=baseline[victim]
    print("Before:",victim,"UID",uid,"restarts",count,flush=True)
    stop=threading.Event()
    observations, reqs=[],[]
    t=threading.Thread(target=query,args=(stop,reqs,x.suffix,x.code),daemon=True)
    t.start()
    try:
        time.sleep(2.2)
        assert reqs and all(v[-1] for v in reqs),"先确认测试件已取件"
        start=time.monotonic()
        print("Action:",x.mode,now(),flush=True)
        if x.mode=="stall":
            # 只挂起容器内 PID 文件标出的 Flask 子进程，保留 Pod 及主进程。
            kub("exec",victim,"--","sh","-ec",
                'p=$(cat /tmp/flask.pid); test "$p" -gt 1; grep -aq observe.py /proc/$p/cmdline; kill -STOP "$p"')
        else:
            kub("delete","pod",victim,"--wait=false")
        last=None
        recovered=False
        while time.monotonic()-start < 105:
            cur=pods()
            elapsed=round(time.monotonic()-start,2)
            ready=sum(p[1] for p in cur.values())
            signature=(ready,tuple(sorted(cur.items())))
            observations.append([now(),elapsed,ready,json.dumps(cur,sort_keys=True)])
            if signature != last:
                print(f"{elapsed:6.2f}s ready={ready}",", ".join(f"{n[-5:]}:ready={int(p[1])}/restarts={p[2]}" for n,p in sorted(cur.items())),flush=True)
                last=signature
            if x.mode=="stall":
                recovered=(victim in cur and cur[victim][0]==uid and cur[victim][2]>count and ready==2)
            else:
                recovered=(ready==2 and victim not in cur and bool(set(cur)-set(baseline)))
            if recovered: break
            time.sleep(0.75)
        time.sleep(3.2)
        print("First observed recovery (s):",elapsed if recovered else "timeout")
        assert recovered
    finally:
        stop.set();t.join(3)
        if x.mode=="stall":
            cur=pods().get(victim)
            if cur and cur[0]==uid and cur[2]==count:
                kub("exec",victim,"--","sh","-ec",'kill -CONT "$(cat /tmp/flask.pid)"')
        write_csv(x.out/(x.mode+"-pods.csv"),["time","elapsed_s","ready","pod_state"],observations)
        write_csv(x.out/(x.mode+"-query.csv"),["start","latency_ms","status","pod","correct"],reqs)
        print("Correct:",sum(r[-1] for r in reqs),"/",len(reqs),"Max ms:",max((r[1] for r in reqs),default=0))
if __name__=="__main__":
    main()
