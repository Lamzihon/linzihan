#!/usr/bin/env python3
"""按 AB 的真实时间戳导出 Prometheus 证据。避免把同名旧容器的最后读数重复相加。"""
import argparse
import csv
import datetime as dt
import json
import math
from pathlib import Path
from statistics import mean
import urllib.parse
import urllib.request

PANEL_KEYS = {1: "up", 2: "req_s", 3: "host_cpu_pct", 4: "non2xx_s", 5: "cpu_m",
              6: "pod_req_s", 7: "mem_MiB", 9: "rx_B_s", 10: "tx_B_s"}
direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def query(expr, start, end):
    args = urllib.parse.urlencode(dict(query=expr, start=start, end=end, step=5))
    with direct.open("http://192.168.80.134:30900/api/v1/query_range?" + args, timeout=30) as r:
        data = json.load(r)
    if data["status"] != "success":
        raise RuntimeError(data.get("error"))
    return data["data"]["result"]


def save(out, dashboard):
    result = json.loads((out/"result.json").read_text(encoding="utf-8"))
    a, b = result["start"], result["end"]
    start = (math.floor(a/5)-13)*5
    end = (math.floor(b/5)+1)*5
    exprs = {PANEL_KEYS[p["id"]]: p["targets"][0]["expr"] for p in dashboard["panels"]
             if p["id"] in PANEL_KEYS}
    rows = []
    for key, expr in exprs.items():
        # Grafana 展示平滑的 1 分钟速率，定量对比缩为 20 秒，以覆盖短于 1 分钟的负载。
        exprs[key] = expr.replace("[1m]", "[20s]")
        for series in query(exprs[key], start, end):
            pod = series["metric"].get("pod", "all")
            for time, value in series["values"]:
                if not math.isfinite(float(value)):
                    continue
                period = "idle" if a-45 <= time <= a-5 else "active" if a+25 <= time < b else "edge"
                stamp = dt.datetime.fromtimestamp(time, dt.timezone(dt.timedelta(hours=8))).isoformat()
                rows.append([stamp, round(time-a,3), period, key, pod, float(value)])
    if not rows:
        raise RuntimeError("无可用样本，请在监控数据过期前导出")
    (out/"queries.json").write_text(json.dumps(exprs,ensure_ascii=False,indent=2), encoding="utf-8")
    with (out/"metrics.csv").open("w", newline="",encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["timestamp","elapsed_s","period","metric","pod","value"])
        w.writerows(rows)
    # 分项保留样本数。新扩容的副本可能没有空载样本，空缺表示未观测到。
    with (out/"means.csv").open("w", newline="",encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["pod","metric","idle_n","idle_mean","active_n","active_mean"])
        for pod, key in sorted({(r[4],r[3]) for r in rows}):
            values = []
            for period in ("idle","active"):
                x = [v for t,e,p,k,n,v in rows if n == pod and k == key and p == period]
                values.extend([len(x), round(mean(x),4) if x else ""])
            w.writerow([pod,key,*values])
    print(out.name, len(rows), "samples", len(result["ok"]), "pods", sum(result["ok"].values()), "2xx")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("results", type=Path, nargs="+", help="包含 result.json 的目录，可以一次指定多组")
    args = p.parse_args()
    path = Path(__file__).resolve().parents[1] / "dashboards" / "delivery.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    for folder in args.results:
        save(folder, config)