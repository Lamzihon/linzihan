#!/usr/bin/env python3
"""离线复算每一批 AB 记录。仅用标准库，无需访问集群或导入 Kubernetes 凭据。"""
import argparse
import csv
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import json
import math
from pathlib import Path
import re
from statistics import mean, median

PLAN = (
    ("wait20", "wait50", "wait-elastic", "wait-double", "wait-single",
     "werk-single", "werk-double", "werk-elastic"),
    ("werk-elastic", "werk-double", "werk-single", "wait-single", "wait-double",
     "wait-elastic", "wait50", "wait20"),
    ("wait50", "wait20", "werk-double", "werk-elastic", "werk-single",
     "wait-single", "wait-elastic", "wait-double"),
)
ORDER = ("werk-single", "wait-single", "werk-double", "wait-double",
         "werk-elastic", "wait-elastic", "wait50", "wait20")
EXPECTED = {"start.json", "result.json", "ab.txt", "progress.txt", "percentiles.csv",
            "times.tsv.gz", "pods.csv", "cadvisor.csv", "resource.csv", "metrics.csv",
            "means.csv", "queries.json"}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def rows(folder, filename):
    with (folder / filename).open(encoding="utf-8-sig", newline="") as fd:
        return list(csv.DictReader(fd))


def field(text, label, optional=False):
    match = re.search(r"^" + re.escape(label) + r":\s+([0-9.]+)", text, re.M)
    if match is None and optional:
        return 0
    check(match is not None, "缺少 AB 字段 " + label)
    return float(match[1]) if "." in match[1] else int(match[1])


def latency(folder, report, n):
    """对原始 ttime 使用最近秩。另保存 AB 自带的三个分位，恰好落在边界时可能差一个序位。"""
    with gzip.open(folder / "times.tsv.gz", "rt", newline="") as fd:
        tab = csv.reader(fd, delimiter="\t")
        header = next(tab)
        col = header.index("ttime")
        xs = sorted(int(row[col]) for row in tab)
    check(len(xs) == n and xs[0] >= 0, "逐请求时间条数或取值不符")
    out = {}
    for p in (50, 95, 99):
        nearest = math.ceil(p * n / 100) - 1
        match = re.search(r"^\s*" + str(p) + r"%\s+(\d+)", report, re.M)
        check(match is not None, f"AB 缺 P{p}")
        ab = int(match[1])
        check(ab in (xs[nearest], xs[nearest+1]), f"P{p} 与原始值不一致")
        out[f"p{p}_ms"] = xs[nearest]
        out[f"ab_p{p}_ms"] = ab
    return out


def track(folder, res):
    """按每行 Pod 的就绪布尔值重算采样。停压后的就绪数不计入发压期峰值。"""
    trace = rows(folder, "pods.csv")
    duration = res["end"] - res["start"]
    check(duration > 0, "起止时刻不合法")
    last = -1
    active, post, steps, restarts = [], [], [], {}
    gaps = []
    for s in trace:
        sec = float(s["seconds"])
        check(sec > last and abs(datetime.fromisoformat(s["time"]).timestamp()
                                 - res["start"] - sec) < 0.25, "采样时间错序")
        if last >= 0:
            gaps.append(round(sec-last, 2))
        last = sec
        pods = json.loads(s["pods"])
        ready = sum(int(p["ready"]) for p in pods.values())
        check((ready, len(pods)) == (int(s["ready"]), int(s["total"])), "就绪数不符")
        if sec < duration:
            active.append((sec, ready))
            for name, data in pods.items():
                restarts.setdefault(name, set()).add(data["restarts"])
        else:
            post.append((sec, ready, len(pods)))
        if not steps or (ready, len(pods)) != tuple(steps[-1][1:]):
            steps.append([sec, ready, len(pods)])
    check(active, "缺少压测采样")
    peak = max(r for _, r in active)
    result = dict(first_ready=active[0][1], peak_ready=peak,
                  low_ready=min(r for _, r in active),
                  peak_including_cooldown=max(r for _, r, _ in steps),
                  pod_restarts=sum(max(q)-min(q) for q in restarts.values()),
                  ready_steps=steps, samples=len(trace), max_gap_s=max(gaps, default=0),
                  observation_s=round(duration, 3))
    for limit in (3, 6, 10):
        result[f"to_{limit}_s"] = next((s for s, v in active if v >= limit), None)
    first_expanded = next((s for s, v, total in steps if total > 2), None)
    result["back_to_2_s"] = next((round(s-duration, 2) for s, r, t in post
                                   if r == t == 2 and first_expanded is not None
                                   and s > first_expanded), None)
    return result


def resources(folder, result, raw):
    """按真实时间戳另算两段用量，保留每个副本与成功数的对应关系，缺失不补零。"""
    factor = {"cpu_m": 1000, "memory_MiB": 1/1048576, "rx_KiB_s": 1/1024, "tx_KiB_s": 1/1024}
    start, end = result["start"], result["end"]
    source = rows(folder, "resource.csv")
    book = {(v["pod"], v["metric"], v["period"]): v for v in source}
    check(len(source) == len(book) == len(result["ok"])*8, "缺少资源指标或存在重复")
    output = []
    for pod, count in sorted(result["ok"].items(), key=lambda pair: (-pair[1], pair[0])):
        entry = {"ok": count}
        for period, a, b in (("idle", start-65, start-5), ("active", start, end)):
            snap = {}
            for label, scale in factor.items():
                values = [(float(r["timestamp"]), float(r["raw_value"])) for r in raw
                          if r["pod"] == pod and r["metric"] == label
                          and a <= float(r["timestamp"]) <= b]
                row = book[pod, label, period]
                span = values[-1][0] - values[0][0] if values else 0
                check(int(row["samples"]) == len(values) and
                      float(row["observed_s"]) == round(span, 3), "资源采样条数或跨度有差异")
                value = None
                if label == "memory_MiB" and values:
                    value = round(mean(v for _, v in values)*scale, 4)
                elif span > 0 and all(u[1] <= v[1] for u, v in zip(values, values[1:])):
                    value = round((values[-1][1]-values[0][1])*scale/span, 4)
                check(value == (float(row["value"]) if row["value"] else None), "资源计算值有差异")
                snap[label] = value
                if label == "cpu_m":
                    snap["cpu_samples"] = len(values)
                    snap["cpu_span_s"] = round(span, 3)
            entry[period] = snap
        output.append(entry)
    return output


def batch(folder, run, seq, label):
    """一行对应一个完整批次。对照 AB 报告、业务成功数、就绪记录和监控时序。"""
    check(EXPECTED.issubset({p.name for p in folder.iterdir()}), "缺少原始文件")
    res = json.loads((folder / "result.json").read_text("utf-8"))
    start = json.loads((folder / "start.json").read_text("utf-8"))
    ab = (folder / "ab.txt").read_text("utf-8")
    stage = label.split("-")[-1] if "-" in label else "elastic"
    n = 100000 if "-" in label else 400000
    cmd = ["ab", "-n", str(n), "-c", "100", "-H", "X-Course-Run: "+stage,
           "-e", "percentiles.csv", "-g", "times.tsv", "http://delivery.example.com/"]
    check(start["cmd"] == cmd and start["stage"] == res["stage"] == stage, "试验参数不符")
    check(start["before"] == res["before"] and start["replicas"] == res["pods_before"]
          and start["start"] == res["start"], "起点不一致")
    check(res["n"] == n == field(ab, "Complete requests")
          and res["concurrency"] == 100 == field(ab, "Concurrency Level"), "规模不符")
    check(len(res["pods_before"]) == (1 if stage == "single" else 2)
          and all(v["ready"] for v in res["pods_before"].values()), "起始副本未就绪")
    non = field(ab, "Non-2xx responses", optional=True)
    failed = field(ab, "Failed requests")
    seconds = field(ab, "Time taken for tests")
    total_rps = field(ab, "Requests per second")
    check(abs(total_rps*seconds-n) < 0.006*seconds+0.0006*total_rps,
          "AB 吞吐与用时不一致")
    detail = re.search(r"Connect: (\d+), Receive: (\d+), Length: (\d+), Exceptions: (\d+)", ab)
    failures = list(map(int, detail.groups())) if detail else [0, 0, 0, 0]
    check(sum(failures) == failed, "AB 失败分类不一致")
    progress = (folder / "progress.txt").read_text(encoding="utf-8")
    check(f"Finished {n} requests" in progress, "没有 AB 完成记录")
    if run:
        log = folder.with_suffix(".log").read_bytes()
        transcript = log.decode("utf-8")
        check(" exit 0" in transcript and "After {'lo': 2, 'hi': 10" in transcript,
              "本批未正常结束或没有恢复策略范围")
    check(abs(res["end"]-res["start"]-seconds) < 5, "进程计时与 AB 不符")
    labels = {"ok": {}, "other": {}}
    for name, item in res["after"].items():
        for key, d in labels.items():
            d[name] = item[key] - res["before"].get(name, {}).get(key, 0)
    success = sum(labels["ok"].values())
    check(labels["ok"] == res["ok"] and sum(labels["other"].values()) == res["other"],
          "应用计数增量错误")
    check(min(labels["ok"].values()) >= 0 and success + non == n,
          f"AB与应用不吻合，请检查重启、缺失计数或连接失败 ({success}+{non}!={n})")
    check(0 <= res["other"] <= non, "应用非成功计数异常")
    digest = hashlib.sha256()
    if run:
        check(f"Total 2xx {success} other {res['other']}" in transcript, "日志成功计数不一致")
        digest.update(hashlib.sha256(log).digest())
    for name in sorted(EXPECTED):
        digest.update(name.encode("utf8") + b"\x00")
        digest.update(hashlib.sha256((folder / name).read_bytes()).digest())
    metrics = rows(folder, "metrics.csv")
    raw = rows(folder, "cadvisor.csv")
    check(metrics and raw and any(r["metric"] == "pod_req_s" for r in metrics), "缺少监控数据")
    stats = dict(round=run, sequence=seq, case=label,
                 server="Werkzeug" if label.startswith("werk-") else "Waitress",
                 cpu_target_pct=(20 if label == "wait20" else 50) if stage == "elastic" else None,
                 n=n, ok=success, non2xx=non, ab_failed=failed, duration_s=seconds,
                 ab_rps=total_rps, achieved_pct=round(100*success/n, 4),
                 ok_rps=round(success*total_rps/n, 2), app_other=res["other"],
                 failed_by_type=dict(zip(("connect", "receive", "length", "exceptions"), failures)),
                 pod_2xx_sorted=sorted(labels["ok"].values(), reverse=True),
                 initial_pod_2xx=sum(res["ok"].get(p, 0) for p in res["pods_before"]),
                 serving_pods=sum(v > 0 for v in res["ok"].values()),
                 metric_rows=len(metrics), raw_resource_rows=len(raw),
                 source_sha256=digest.hexdigest())
    stats["resources_by_2xx"] = resources(folder, res, raw)
    stats.update(latency(folder, ab, n))
    stats.update(track(folder, res))
    check(not any(seconds <= p[0] < stats["observation_s"] for p in stats["ready_steps"]),
          "AB 与监测停止边界之间出现就绪变化，需单独核对")
    if stage == "double":
        check(len(res["ok"]) == 2, "双副本计数不完整")
        stats["double_gap"] = max(res["ok"].values()) - min(res["ok"].values())
    return stats, res["start"], res["end"]


def ingress(report, root, directory):
    """仅检查已保存的、按秒聚合的入口状态码。轮转导致的片段保持单独标识。"""
    seen = set()
    for row in report["data"]:
        rel = Path(f"r{row['round']}") / row["case"]
        path = (directory / rel).with_suffix(".tsv")
        if not path.is_file():
            path = (directory / rel).with_suffix(".partial.tsv")
        if not path.is_file():
            continue
        source = json.loads((root / rel / "result.json").read_text(encoding="utf-8"))
        counts, pairs, timeline = {}, set(), []
        with path.open(encoding="utf-8", newline="") as f:
            for point in csv.DictReader(f, delimiter="\t"):
                when = datetime.fromisoformat(point["local_time"])
                stamp = when.replace(tzinfo=timezone(timedelta(hours=8))).timestamp()
                key, val = point["status"], int(point["count"])
                check(source["start"] - 3 <= stamp <= source["end"] + 3, "日志时段不符")
                check(re.fullmatch("[1-5][0-9]{2}", key) and val > 0, "状态码或计数不合法")
                check((stamp, key) not in pairs, "入口样本重复")
                pairs.add((stamp, key))
                timeline.append([int(stamp)-math.floor(source["start"]), key, val])
                counts[key] = counts.get(key, 0) + val
        total = sum(counts.values())
        complete = total == row["n"]
        check(0 < total <= row["n"] and complete == (".partial." not in path.name),
              "入口日志覆盖标记不符")
        ok = sum(v for k, v in counts.items() if k[0] == "2")
        check(ok <= row["ok"] and total - ok <= row["non2xx"], "入口和 AB 计数冲突")
        row["ingress"] = dict(complete=complete, status=dict(sorted(counts.items())),
                              sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        row["ingress"]["seconds"] = sorted(timeline)
        row["ingress"]["start_fraction"] = round(source["start"] % 1, 4)
        seen.add(path)
    check(seen and seen == set(directory.glob("r[123]/*.tsv")), "入口采样文件有遗漏")


def prechecks(root):
    """独立核验策略恢复后的三次短检查，不计入正式 24 批。"""
    small = []
    for i in range(1, 4):
        folder = root / f"r{i}"
        text = (folder / "ab.txt").read_text(encoding="utf-8")
        n = field(text, "Complete requests")
        check(n == 1000 and field(text, "Concurrency Level") == 100, "预检规模不符")
        check(re.search(r"^Document Path:\s+/\s*$", text, re.M) and
              re.search(r"^Server Hostname:\s+delivery\.example\.com\s*$", text, re.M),
              "预检目标不符")
        entry = dict(round=i, n=n, duration_s=field(text, "Time taken for tests"),
                     document_bytes=field(text, "Document Length"),
                     ab_failed=field(text, "Failed requests"),
                     non2xx=field(text, "Non-2xx responses", optional=True))
        entry.update(latency(folder, text, n))
        entry["times_sha256"] = hashlib.sha256((folder/"times.tsv.gz").read_bytes()).hexdigest()
        before, after = [json.loads((folder / k).read_text(encoding="utf-8"))
                         for k in ("before.json", "after.json")]
        check(before and before.keys() <= after.keys(), "短检查的计数端点缺失")
        inc = [v["ok"]-before.get(p, {}).get("ok", 0) for p, v in after.items()]
        other = sum(v["other"]-before.get(p, {}).get("other", 0) for p, v in after.items())
        check(min(inc) >= 0 and sum(inc) == n-entry["non2xx"]
              and 0 <= other <= entry["non2xx"], "短检查的客户端和应用成功数不符")
        entry.update(app_ok=sum(inc), app_other=other, pod_2xx_sorted=sorted(inc, reverse=True))
        small.append(entry)
    return small


def history(root):
    """读取首测，仅做独立参照。初始七组和后来的 20% 试验分别保存。"""
    early = root / "原始记录"
    folders = {f"werk-{m}": early / m for m in ("single", "double", "elastic")}
    folders.update({f"wait-{m}": early / "wsgi" / m for m in ("single", "double", "elastic")})
    folders.update(wait50=early / "wsgi" / "sustained", wait20=root / "CPU20实测")
    past = [batch(path, 0, i, key)[0] for i, (key, path) in enumerate(folders.items(), 1)]
    check(sum(p["n"] for p in past) == 1400000, "首测记录不完整")
    return past


def aggregate(records):
    totals = {}
    for name in ORDER:
        subset = [r for r in records if r["case"] == name]
        if not subset:
            continue
        count = sum(r["n"] for r in subset)
        hits = sum(r["ok"] for r in subset)
        item = dict(runs=len(subset), n=count, ok=hits, success_pct=round(100*hits/count, 4))
        for key in ("ok_rps", "p95_ms", "p99_ms", "to_6_s", "to_10_s", "back_to_2_s"):
            ys = [r[key] for r in subset if r[key] is not None]
            item[key] = dict(observed=len(ys), median=median(ys) if ys else None,
                             low=min(ys) if ys else None, high=max(ys) if ys else None)
        totals[name] = item
    return totals


def audit(root, partial=False):
    records, last = [], 0
    for ri, sequence in enumerate(PLAN, 1):
        check(sorted(sequence) == sorted(ORDER), "计划需覆盖八组")
        for i, label in enumerate(sequence, 1):
            folder = root / f"r{ri}" / label
            if partial and not folder.exists():
                continue
            check(folder.is_dir(), f"缺少批次 {folder}")
            record, begin, end = batch(folder, ri, i, label)
            check(begin > last, "存在重叠的压测时段")
            last = end
            records.append(record)
    total = sum(r["n"] for r in records)
    check(records and (partial or (len(records) == 24 and total == 4200000)),
          "应完成三个完整轮次")
    return dict(schema=1, concurrency=100, trials=len(records), requests=total,
                successful=sum(r["ok"] for r in records), summary=aggregate(records), data=records)


def verify_values(row):
    """只用可公开的数字复核计数、失败分类、时间顺序和就绪轨迹。"""
    n = row["n"]
    ok = row["pod_2xx_sorted"]
    check(ok == sorted(ok, reverse=True) and min(ok) >= 0 and
          sum(x > 0 for x in ok) == row["serving_pods"], "副本响应明细有差异")
    if row["case"].endswith("-double"):
        check(len(ok) == 2 and row["double_gap"] == ok[0]-ok[1], "双副本差异不符")
    check(0 <= row["app_other"] <= row["non2xx"] <= n and
          0 <= row["ab_failed"] <= n and min(row["failed_by_type"].values()) >= 0 and
          sum(row["failed_by_type"].values()) == row["ab_failed"], "失败分类不符")
    clock = row["duration_s"]
    rate = row["ab_rps"]
    check(clock > 0 and rate > 0 and abs(rate*clock-n) < .006*clock+.0006*rate,
          "AB 计时或吞吐异常")
    points, obs = row["ready_steps"], row["observation_s"]
    check(abs(obs-clock) < 5 and len(points) <= row["samples"] and
          all(0 <= ready <= total <= 10 for _, ready, total in points) and
          all(x[0] < y[0] and x[1:] != y[1:] for x, y in zip(points, points[1:])),
          "就绪轨迹有差异")
    during = [(t, r) for t, r, _ in points if t < obs]
    check(during and during[0][1] == row["first_ready"] and
          min(x[1] for x in during) == row["low_ready"], "初始或最低就绪数有差异")
    for k in (3, 6, 10):
        onset = next((t for t, count in during if count >= k), None)
        check(onset == row[f"to_{k}_s"], "扩容观测时刻不符")
    expanded = next((t for t, _, size in points if size > 2), None)
    back = row["back_to_2_s"]
    if back is not None:
        # 公开值中停压时刻精确到毫秒，回收时间精确到百分之一秒。
        check(back >= 0 and expanded is not None and any(
            t > expanded and r == m == 2 and abs(t-obs-back) < .006
            for t, r, m in points), "缩容时刻不符")
    else:
        check(expanded is None or not any(t > expanded and t >= obs and r == m == 2
                                          for t, r, m in points), "缺少回收时间")
    check(row["raw_resource_rows"] > 0 and row["metric_rows"] > 0, "监控样本数无效")


def verify_latency(row):
    for prefix in ("", "ab_"):
        check(0 <= row[prefix+"p50_ms"] <= row[prefix+"p95_ms"] <= row[prefix+"p99_ms"],
              "分位次序不符")
    check(all(row[f"p{q}_ms"] <= row[f"ab_p{q}_ms"] for q in (50, 95, 99)),
          "相邻耗时次序不符")


def review(report):
    """从公开的逐批值交叉计算概要。原始的逐请求时间只在完整资料中核对。"""
    data = report["data"]
    plan = [(i, j, k) for i, seq in enumerate(PLAN, 1) for j, k in enumerate(seq, 1)]
    check(report["schema"] == 1 and report["concurrency"] == 100, "协议或并发不符")
    check([(r["round"], r["sequence"], r["case"]) for r in data] == plan, "执行次序不符")
    check(report["trials"] == len(data) == 24 and
          report["requests"] == sum(r["n"] for r in data) == 4200000, "总量有差异")
    check(report["successful"] == sum(r["ok"] for r in data), "总成功数有差异")
    check(aggregate(data) == report["summary"], "三轮摘要有差异")
    past = report.get("history", [])
    if "history" in report:
        check(sorted(r["case"] for r in past) == sorted(ORDER)
              and all(r["round"] == 0 for r in past), "首测分组不全")
    if "prechecks" in report:
        small = report["prechecks"]
        check([v["round"] for v in small] == [1, 2, 3] and
              all(v["n"] == 1000 and v["ab_failed"] >= 0 and v["non2xx"] >= 0 for v in small)
              and len(set(v["times_sha256"] for v in small)) == 3, "预检明细不完整")
        for v in small:
            check(0 < v["duration_s"] and v["document_bytes"] > 0 and
                  max(v["ab_failed"], v["non2xx"]) <= v["n"] and
                  re.fullmatch("[0-9a-f]{64}", v["times_sha256"]), "预检记录无效")
            verify_latency(v)
            check(v["app_ok"] == sum(v["pod_2xx_sorted"]) == v["n"]-v["non2xx"]
                  and min(v["pod_2xx_sorted"]) >= 0 and 0 <= v["app_other"] <= v["non2xx"],
                  "短检查的成功数异常")
    fingerprints = set()
    for row in data + past:
        verify_values(row)
        verify_latency(row)
        case = row["case"]
        n, good = row["n"], row["ok"]
        check(n == (400000 if case in ("wait20", "wait50") else 100000), "组别与请求数不符")
        check(row["server"] == ("Werkzeug" if case.startswith("werk-") else "Waitress"),
              "组别与服务不符")
        target = (20 if case == "wait20" else 50) if case.endswith("elastic") or "-" not in case else None
        check(row["cpu_target_pct"] == target, "分组与目标不符")
        check(sum(row["pod_2xx_sorted"]) == good == n-row["non2xx"]
              and 0 <= good <= n, "应用成功数有差异")
        check(row["achieved_pct"] == round(100*good/n, 4)
              and row["ok_rps"] == round(good*row["ab_rps"]/n, 2), "成功率或成功吞吐有差异")
        check(0 <= row["initial_pod_2xx"] <= good, "起始副本计数不符")
        check([s["ok"] for s in row["resources_by_2xx"]] == row["pod_2xx_sorted"],
              "资源与响应排序不一致")
        if "ingress" in row:
            edge = row["ingress"]
            statuses = edge["status"]
            oks = sum(v for k, v in statuses.items() if k.startswith("2"))
            recalc = {}
            for sec, key, v in edge["seconds"]:
                check(-3 <= sec <= row["observation_s"]+4 and v > 0, "状态明细有差异")
                recalc[key] = recalc.get(key, 0)+v
            check(recalc == statuses, "分秒汇总有差异")
            count = sum(statuses.values())
            check(edge["complete"] == (count == n) and oks <= good and count-oks <= n-good,
                  "入口与应用计数不一致")
        check(row["peak_ready"] == max(p[1] for p in row["ready_steps"]
                                      if p[0] < row["observation_s"]), "发压期副本峰值不符")
        check(row["peak_including_cooldown"] == max(p[1] for p in row["ready_steps"]),
              "观测期副本峰值不符")
        check(re.fullmatch("[0-9a-f]{64}", row["source_sha256"]) and
              row["source_sha256"] not in fingerprints, "原始摘要缺失或重复使用")
        fingerprints.add(row["source_sha256"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", nargs="?", type=Path, help="含 r1、r2、r3 的实测目录")
    parser.add_argument("--published", type=Path, help="仅读取已发布 JSON 并重算分组摘要")
    parser.add_argument("--prechecks", type=Path, help="三轮千次预检的目录，可选")
    parser.add_argument("--ingress", type=Path, help="按轮次分目录的入口聚合计数，可选")
    parser.add_argument("--history", type=Path, help="原始记录与 CPU20实测 的共同父目录")
    parser.add_argument("--partial", action="store_true", help="仅在实验进行中跳过尚未开始的批次")
    parser.add_argument("--check", type=Path, help="与脱敏的多轮结果 JSON 对比")
    parser.add_argument("--write", type=Path, help="将脱敏结果写入一个新文件")
    opts = parser.parse_args()
    check(not opts.partial or not (opts.check or opts.write), "部分记录不能作为正式汇总")
    if opts.published:
        check(not any([opts.directory, opts.partial, opts.history, opts.check, opts.write, opts.ingress, opts.prechecks]),
              "--published 仅用于已发布 JSON 的独立校验")
        report = json.loads(opts.published.read_text(encoding="utf-8"))
    else:
        if not opts.directory:
            parser.error("请指定批次目录或 --published")
        report = audit(opts.directory, opts.partial)
        if opts.prechecks:
            report["prechecks"] = prechecks(opts.prechecks)
        if opts.ingress:
            ingress(report, opts.directory, opts.ingress)
        if opts.history:
            report["history"] = history(opts.history)
    if not opts.partial:
        review(report)
    if opts.check:
        check(report == json.loads(opts.check.read_text(encoding="utf-8")), "与公开结果不匹配")
    if opts.write:
        with opts.write.open("x", encoding="utf-8") as out:
            json.dump(report, out, indent=2, ensure_ascii=False)
            out.write("\n")
    print("case             runs    2xx / requests     ok/s   P95ms  P99ms")
    for name, s in report["summary"].items():
        print(f"{name:<17} {s['runs']} {s['ok']:>8} / {s['n']:<8} "
              f"{s['ok_rps']['median']:>8.2f} {s['p95_ms']['median']:>6g} {s['p99_ms']['median']:>6g}")
    print(f"verified {report['trials']} batches | {report['requests']} requests | "
          f"{report['successful']} app 2xx | {report['requests']-report['successful']} non-2xx")
    if "prechecks" in report:
        print("separate short checks | 3 x 1000 | non-2xx:",
              sum(s["non2xx"] for s in report["prechecks"]))
    if "history" in report:
        print("separate baseline | 8 batches | 1400000 requests |",
              sum(x["ok"] for x in report["history"]), "app 2xx")


if __name__ == "__main__":
    main()
