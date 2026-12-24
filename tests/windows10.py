"""固定十副本的整批分流、十副本共同在线窗口，以及弹性扩缩容的交叉核验。"""
import concurrent.futures
import csv
import gzip
import http.client
import json
import math
import os
import re
import statistics
import subprocess
import time

from transition import active, bounds, endpoints, ensure, pods, save, stable

METRIC = re.compile(r'^delivery_http_requests_total\{stage="elastic",result="(ok|other)"\} (\d+)$', re.M)


def read_one(pair):
    name, pod = pair
    c = http.client.HTTPConnection(pod["ip"], 9101, timeout=2)
    try:
        begin = time.time()
        c.request("GET", "/metrics")
        r = c.getresponse()
        body = r.read().decode("ascii")
        end = time.time()
        data = dict(METRIC.findall(body))
        ensure(r.status == 200 and set(data) == {"ok", "other"}, "metric read")
        return name, {"begin":begin, "end":end, "ok":int(data["ok"]), "other":int(data["other"])}
    finally:
        c.close()


def snapshot(ps):
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        return dict(pool.map(read_one, sorted(ps.items())))


def window(out, p, proc):
    ensure(proc.poll() is None and len(p) == len(active(p)) == 10, "ten active required")
    a = snapshot(p)
    time.sleep(8)
    b = snapshot(p)
    ensure(proc.poll() is None and pods() == p and active(endpoints()) == active(p), "changed during window")
    save(out, "window.json", {"pods":p, "first":a, "last":b})
    rows = []
    for n in sorted(p):
        delta = b[n]["ok"] - a[n]["ok"]
        err = b[n]["other"] - a[n]["other"]
        interval = (b[n]["end"]+b[n]["begin"]-a[n]["end"]-a[n]["begin"])/2
        ensure(delta >= 0 and err >= 0 and interval > 0, "counter reset")
        rows.append([n, a[n]["ok"], b[n]["ok"], delta, err, round(interval,6), round(delta/interval,4)])
    with (out/"window.csv").open("x", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["pod", "before", "after", "delta", "other", "interval_s", "ok_s"])
        w.writerows(rows)
    v = [r[3] for r in rows]
    ensure(sum(v) > 0, "empty sample")
    print("10-Pod window | successful %d | min %d max %d | CV %.4f%%" %
          (sum(v), min(v), max(v), statistics.pstdev(v)*100/statistics.mean(v)), flush=True)


def ab_summary(out, n):
    text = (out/"ab.txt").read_text()
    fields = {}
    for name in ("Complete requests","Failed requests","Concurrency Level","Non-2xx responses",
                 "Time taken for tests","Requests per second"):
        m = re.search("^" + name + r":\s+([.\d]+)",text,re.M)
        ensure(m or name == "Non-2xx responses", name)
        fields[name] = float(m[1]) if m else 0
    ensure(fields["Complete requests"] == n and fields["Concurrency Level"] == 100, "AB volume")
    source = out/"times.tsv"
    values = []
    with source.open("rb") as f, gzip.open(out/"times.tsv.gz","xb",compresslevel=3) as z:
        header = f.readline()
        z.write(header)
        col = header.decode().strip().split("\t").index("ttime")
        for line in f:
            z.write(line)
            values.append(int(line.split(b"\t")[col]))
    ensure(len(values)==n,"latency rows")
    with gzip.open(out/"times.tsv.gz","rb") as f:
        ensure(f.read()==source.read_bytes(), "compressed latency mismatch")
    source.unlink()
    values.sort()
    fields["p95_ms"] = values[math.ceil(.95*n)-1]
    save(out,"ab.json",fields)
    print("AB complete %d  failed %d  non2xx %d  rate %.2f/s  P95 %d ms" %
          (n,fields["Failed requests"],fields["Non-2xx responses"],fields["Requests per second"],fields["p95_ms"]),flush=True)
    return fields


def start_load(mode, stage, number, out, two):
    ensure(mode in ("shrink","elastic"), "load mode")
    fixed = mode == "shrink"
    if fixed:
        bounds(10,10)
        print("Temporary bounds 10..10; wait for ten steady endpoints", flush=True)
        ready = stable(10, seconds=15)
    else:
        ready = stable(2, seconds=20)
    n = 100000 if fixed else 600000
    first = snapshot(ready)
    save(out, "start.json", {"pods": ready, "counts":first})
    cmd = ["ab","-n",str(n),"-c","100","-H","X-Course-Run: elastic","-g","times.tsv",
           "http://delivery.example.com/"]
    print(" ".join(cmd),flush=True)
    obs = []
    t0 = time.time()
    seen = None
    complete = False
    with (out/"ab.txt").open("x") as so, (out/"progress.txt").open("x") as se:
        proc = subprocess.Popen(cmd, cwd=out, stdout=so, stderr=se, env={**os.environ,"LC_ALL":"C"})
        try:
            previous = None
            while proc.poll() is None:
                ensure(time.time()-t0 < 420,"AB timeout")
                p = pods()
                names = active(p)
                at = time.time()
                obs.append(dict(at=at, pods=p))
                if len(names) != previous:
                    print("  %.2fs ready %d / %d" % (at-t0, len(names), len(p)), flush=True)
                    previous = len(names)
                if len(names)==len(p)==10 and not complete:
                    if seen is None:
                        seen = at
                    elif at-seen >= 3.0 and names==active(endpoints()):
                        window(out, p, proc)
                        complete = True
                if len(names)!=10:
                    seen = None
                try:
                    proc.wait(timeout=0.85 if fixed else 1.8)
                except subprocess.TimeoutExpired:
                    pass
            ensure(proc.returncode==0 and complete, "incomplete AB or window")
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=20)
    end = time.time()
    final = pods()
    ensure(len(final) == len(active(final)) == 10, "ten replicas at load end")
    ensure(all(final.get(k)==v for k,v in ready.items()), "starting set changed")
    ensure(all(v == final[k] for k,v in json.loads((out/"window.json").read_text())["pods"].items()), "common window changed")
    last = snapshot(final)
    save(out,"load.json",{"t0":t0,"end":end,"samples":obs,"final":final,"counts":last})
    fields = ab_summary(out, n)
    totals = {k:last[k]["ok"]-first.get(k,{"ok":0})["ok"] for k in final}
    save(out,"pod_totals.json",totals)
    print("Pod 2xx sum %d  range %d..%d" % (sum(totals.values()), min(totals.values()),max(totals.values())),flush=True)
    ensure(sum(totals.values())==n-fields["Non-2xx responses"],"client and application counts differ")
    # 等最后一批压测访问日志完成轮换，再单独记录缩容请求。
    if fixed:
        ensure(stable(10, seconds=12) == final,"replicas changed before contraction")
    else:
        ensure(stable(10, seconds=14) == final, "replicas changed before HPA observation")
    return final
