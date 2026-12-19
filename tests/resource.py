#!/usr/bin/env python3
"""按 cAdvisor 的原始时间戳计算每个 Pod 在测前与测中的资源用量，不做重复采样。"""
import argparse
import csv
import json
import math
from pathlib import Path
from statistics import mean
import urllib.parse
import urllib.request

# 对固定副本使用整个时段内实际存在的首末点。新加入的副本可能只有一条读数。
MEASURES = {
    "cpu_m": ("container_cpu_usage_seconds_total", 'container="flask"', 1000),
    "memory_MiB": ("container_memory_working_set_bytes", 'container="flask"', 1 / 1048576),
    "rx_KiB_s": ("container_network_receive_bytes_total", 'interface="eth0"', 1 / 1024),
    "tx_KiB_s": ("container_network_transmit_bytes_total", 'interface="eth0"', 1 / 1024),
}
direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def raw(query, end):
    args = urllib.parse.urlencode({"query":query, "time":end})
    with direct.open("http://192.168.80.134:30900/api/v1/query?" + args, timeout=25) as r:
        data = json.load(r)
    if data.get("status") != "success":
        raise RuntimeError(data)
    return data["data"]["result"]


def value(key, data, scale):
    if not data:
        return ""
    if key == "memory_MiB":
        return round(mean(v for t, v in data)*scale, 4)
    if len(data) < 2 or any(b[1] < a[1] for a,b in zip(data, data[1:])):
        return ""
    return round((data[-1][1]-data[0][1])*scale/(data[-1][0]-data[0][0]), 4)


def export(folder):
    result = json.loads((folder/"result.json").read_text(encoding="utf-8"))
    start, end = result["start"], result["end"]
    seconds = math.ceil(end-start)+70
    selected = set(result["ok"])
    lines = []
    points = []
    for key, (metric, selector, scale) in MEASURES.items():
        expr = metric + '{namespace="default",pod=~"flask-app-.*",' + selector + '}['+str(seconds)+'s]'
        series = raw(expr, end)
        for name in sorted(selected):
            rows = [item for item in series if item["metric"].get("pod")==name]
            if len(rows) > 1:
                raise RuntimeError(f"{name} 出现多个容器序列，请先排查重启与重复抓取")
            samples = [(float(a),float(b)) for a,b in rows[0]["values"]] if rows else []
            for a,b in samples:
                points.append([name,key,a,round(a-start,4),b])
            for stage,left,right in (("idle",start-65,start-5),("active",start,end)):
                data = [(a,b) for a,b in samples if left<=a<=right]
                elapsed = round(data[-1][0]-data[0][0],3) if data else 0
                lines.append([name,key,stage,len(data),elapsed,value(key,data,scale)])
    for filename, head, data in [
        ("cadvisor.csv",["pod","metric","timestamp","elapsed_s","raw_value"],points),
        ("resource.csv",["pod","metric","period","samples","observed_s","value"],lines)]:
        with (folder/filename).open("w",encoding="utf8",newline="") as f:
            writer = csv.writer(f)
            writer.writerow(head)
            writer.writerows(data)
    print(folder.name,len(points),"raw samples",len(selected),"Pod(s)")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("results",nargs="+",type=Path)
    for directory in parser.parse_args().results:
        export(directory)