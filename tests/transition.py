"""课程单节点实验。只在已确认的实验四集群回放，独立保存各次请求、Pod 和端点。"""
import argparse
import collections
import csv
import datetime as dt
import ipaddress
import http.client
import json
import os
import re
import socket
import subprocess
import threading
import time
from pathlib import Path

HOST = "delivery.example.com"
IP = socket.gethostbyname(HOST)
SEL = "app=flask-app"
MONO = time.monotonic


def ensure(value, why):
    if not value:
        raise RuntimeError(why)


def cli(*args, ns="default", timeout=15):
    cmd = ["kubectl", "-n", ns, "--request-timeout=10s", *args]
    return subprocess.check_output(cmd, text=True, timeout=timeout).strip()


def save(out, name, obj):
    (out / name).write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def pods():
    obj = json.loads(cli("get", "pods", "-l", SEL, "-o", "json"))
    rows = {}
    for p in obj["items"]:
        m, s = p["metadata"], p["status"]
        owner = m["ownerReferences"][0]
        ensure(owner["kind"] == "ReplicaSet" and owner["name"].startswith("flask-app-")
               and re.fullmatch(r"flask-app-[a-z0-9]+", owner["name"]), "unexpected Pod selector")
        rows[m["name"]] = dict(uid=m["uid"], ip=s.get("podIP", ""),
                                ready=any(c["type"] == "Ready" and c["status"] == "True"
                                          for c in s.get("conditions", [])),
                                ending=bool(m.get("deletionTimestamp")),
                                restarts=sum(x["restartCount"] for x in s.get("containerStatuses", [])))
    return rows


def endpoints():
    slices = json.loads(cli("get", "endpointslices", "-l",
                            "kubernetes.io/service-name=flask-service", "-o", "json"))
    return {e["targetRef"]["name"]: dict(ip=e["addresses"][0], **e["conditions"])
            for x in slices["items"] for e in (x.get("endpoints") or [])}


def active(d):
    return sorted(k for k, v in d.items() if v["ready"] and not v.get("ending", v.get("terminating", False)))


def bounds(lo, hi):
    ensure((lo, hi) in {(2, 10), (10, 10), (2, 2)}, "bounds")
    cli("patch", "hpa", "flask-app", "--type=merge",
        "-p", json.dumps({"spec": {"minReplicas": lo, "maxReplicas": hi}}))


def inspect_config(stage):
    ensure(socket.gethostname() == "openstack-vm" and ipaddress.ip_address(IP).is_private and not ipaddress.ip_address(IP).is_loopback, "lab only")
    nodes = json.loads(cli("get", "nodes", "-o", "json"))["items"]
    ensure([p["metadata"]["name"] for p in nodes] == ["openstack-vm"] and
           IP in [x["address"] for x in nodes[0]["status"]["addresses"]], "lab node")
    cfg = json.loads(cli("get", "deploy", "flask-app", "-o", "json"))
    temp = cfg["spec"]["template"]["spec"]
    c = temp["containers"][0]
    ensure(c["image"] == "delivery-lab-wsgi:3.0.2" and cfg["status"].get("readyReplicas") == 2,
           "expected two Waitress pods")
    pre = c.get("lifecycle", {}).get("preStop")
    ensure(bool(pre) == (stage == "drain"), "wrong lifecycle for stage")
    h = json.loads(cli("get", "hpa", "flask-app", "-o", "json"))["spec"]
    ensure([h["minReplicas"], h["maxReplicas"], h["metrics"][0]["resource"]["target"]["averageUtilization"]]
           == [2, 10, 20], "expected HPA 2..10, CPU 20")
    r = cli("get", "pod", "-l", "app=redis", "-o", "jsonpath={.items[*].metadata.uid}")
    ensure(len(r) == 36, "expected one redis")
    ensure(subprocess.run(["pgrep", "-x", "ab"], stdout=subprocess.DEVNULL).returncode == 1, "ab busy")
    return {"redis_uid": r, "preStop": pre, "grace_s": temp["terminationGracePeriodSeconds"],
            "image": c["image"], "hpa": h}


def stable(n, seconds=3, timeout=260):
    start = MONO()
    prev = []
    since = start
    while MONO() - start < timeout:
        p, e = pods(), endpoints()
        ok = active(p)
        if len(p) == n and len(ok) == n and ok == active(e) and ok == prev:
            if MONO() - since >= seconds:
                return p
        else:
            since = MONO()
        prev = ok
        time.sleep(0.52)
    raise TimeoutError("waiting for %d ready Pods with matching endpoints" % n)


def request(seq, tag):
    start = time.time()
    con = http.client.HTTPConnection(IP, 80, timeout=1.5)
    code, pod, size, failure = 0, "", 0, ""
    try:
        con.request("GET", "/", headers={"Host": HOST, "Connection": "close",
                    "X-Course-Run": "recovery", "User-Agent": tag + "-" + str(seq)})
        rsp = con.getresponse()
        pod = rsp.getheader("X-Served-By", "")
        data = rsp.read()
        code, size = rsp.status, len(data)
        if code == 200 and (not pod.startswith("flask-app-") or size < 1000 or b"<html" not in data.lower()):
            failure = "unexpected body or backend"
    except (OSError, http.client.HTTPException) as exc:
        failure = type(exc).__name__
    finally:
        con.close()
    return dict(seq=seq, at=round(start, 6), elapsed_ms=round((time.time()-start)*1000, 2),
                status=code, pod=pod, nbytes=size, error=failure)


def traffic(flag, tag, values):
    # 短连接，逐次记录，不重试；请求较慢时不并发补发。
    while not flag.is_set():
        start = MONO()
        values.append(request(len(values)+1, tag))
        flag.wait(max(0, 0.2 - (MONO()-start)))


def capture_log(tag, start, out, requests):
    stamp = dt.datetime.fromtimestamp(start-2, dt.timezone.utc).isoformat(timespec="seconds")
    for attempt in range(4):
        buf = cli("logs", "deploy/ingress-nginx-controller", "--timestamps",
                  "--since-time="+stamp, "--tail=-1", ns="ingress-nginx", timeout=40)
        # 只保留本批带标签的首页请求，不导出其他用户的日志。
        records = [line for line in buf.splitlines() if '"'+tag+'-' in line and
                   '"GET / HTTP/' in line and "[default-flask-service-80]" in line]
        if len(records) >= len(requests):
            break
        time.sleep(0.65)
    (out / "ingress.log").write_text("\n".join(records)+"\n", encoding="utf-8")
    linked = {}
    for line in records:
        m = re.search(r'"GET / HTTP/\S+" (\d+) .*?"'+re.escape(tag)+r'-(\d+)" .*?\[default-flask-service-80\] \[\] (\S+)', line)
        ensure(m is not None, "unexpected ingress format")
        status, seq, upstream = m.groups()
        ensure(int(seq) not in linked, "duplicate access record")
        linked[int(seq)] = (int(status), upstream.split(":")[0])
    for r in requests:
        v = linked.get(r["seq"])
        r["upstream"] = v[1] if v else ""
        r["matched"] = v is not None and v[0] == r["status"]
    return sum(r["matched"] for r in requests)


def monitor(mode, stage, out, before, tag):
    n = len(before)
    ensure(len(active(before)) == n == (2 if mode == "delete" else 10), "unexpected scale")
    save(out, "initial.json", before)
    stop = threading.Event()
    probes, states = [], []
    worker = threading.Thread(target=traffic, args=(stop, tag, probes), daemon=True)
    worker.start()
    started = time.time()
    first_change = None
    try:
        time.sleep(2.05)
        ensure(len(probes) >= 8 and all(q["status"] == 200 and not q["error"] for q in probes), "precheck")
        p = pods()
        ensure(before == p and active(p) == active(endpoints()), "set changed before experiment")
        t0 = time.time()
        print("Ready before:", n, "| probes 5/s | retries 0", flush=True)
        if mode == "delete":
            # 仅在明确指定的课程节点上、选择器与两个目标一致时删除。
            print("kubectl -n default delete pod -l app=flask-app --wait=false", flush=True)
            result = cli("delete", "pod", "-l", SEL, "--wait=false")
            print(result, flush=True)
        elif mode == "shrink":
            print("HPA bounds 10..10 -> 2..2 ; Deployment scale 10 -> 2", flush=True)
            bounds(2, 2)
            result = cli("scale", "deploy/flask-app", "--replicas=2")
        else:
            print("Wait for HPA to return to 2 ready Pods (CPU 20%)", flush=True)
            result = "natural"
        ack = time.time()
        prev = None
        settled = None
        while time.time()-t0 < (300 if mode == "elastic" else 80):
            at = time.time()
            ps = pods()
            mid = time.time()
            es = endpoints()
            end = time.time()
            pp, ep = active(ps), active(es)
            states.append({"from":at, "pod_at":mid, "at":end, "pods":ps, "endpoints":es})
            sign = (len(pp), len(ep), sum(v["ending"] for v in ps.values()), len(ps))
            if first_change is None and (set(pp) != set(before) or set(ep) != set(before)):
                first_change = end
            if sign != prev:
                print("  %6.2fs  ready=%d endpoints=%d terminating=%d total=%d" % ((end-t0,)+sign), flush=True)
                prev = sign
            good = len(pp) == 2 and ep == pp and ((mode == "delete" and set(pp).isdisjoint(before)) or
                                                  (mode != "delete" and set(pp) < set(before)))
            if good and len(ps)==2 and first_change:
                settled = end if settled is None else settled
                if end - settled >= 6.0:
                    break
            else:
                settled = None
            time.sleep(max(0.05, 0.47-(time.time()-at)) if mode!="elastic" or first_change else 0.74)
        else:
            raise TimeoutError("did not return to two Pods")
    finally:
        stop.set()
        worker.join(3)
        save(out, "state.json", states)
        save(out, "client.json", probes)
    clock = dict(trigger=t0, acknowledged=ack, first_change=first_change, tag=tag, command=result)
    save(out, "clock.json", clock)
    matched = capture_log(tag, started, out, probes)
    with (out/"http.csv").open("x", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(probes[0]))
        w.writeheader()
        w.writerows(probes)
    counts = collections.Counter(q["status"] for q in probes)
    print("Requests", len(probes), "status", dict(sorted(counts.items())), "ingress matches", matched)
    after = states[-1]["pods"]
    healthy = set(after)
    changed = set(before)-healthy
    ensure(len(changed)==(2 if mode=="delete" else 8), "unexpected replacement count")
    ready = next(r["at"] for r in states if active(r["pods"]) == active(r["endpoints"]) == sorted(after))
    first_new = min(q["at"] for q in probes if q["at"] >= t0 and q["pod"] in healthy and q["status"]==200)
    print("Removed:", len(changed), "| ready end:", len(healthy), "| endpoints:", len(active(states[-1]["endpoints"])))
    if mode == "delete":
        print("First new Pod HTTP 200: %.3f s | both ready + endpoints: %.3f s" % (first_new-t0,ready-t0))
    else:
        print("Two ready + endpoints: %.3f s after trigger" % (ready-t0))
    ensure(all(r["status"]==200 and not r["error"] and r["pod"] in healthy for r in probes[-10:]),"unstable end")
    ensure(matched==len(probes), "incomplete ingress log, preserve raw records")
    return after

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=("delete", "shrink", "elastic"))
    ap.add_argument("stage", choices=("before", "drain"))
    ap.add_argument("number", type=int, choices=range(1,10))
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--lab", choices=("openstack-vm",), required=True)
    args = ap.parse_args()
    mode, stage = args.mode, args.stage
    tag = "course-%s-%s-%s-%d" % (mode, stage, args.number, time.time_ns())
    out = args.out / f"{mode}-{stage}-{args.number}"
    ensure(not out.exists(), "choose a fresh output directory")
    print(mode, stage, "round", args.number, "|", dt.datetime.now().astimezone().isoformat(timespec="seconds"))
    print("Waiting for 2 steady Pods before starting", flush=True)
    two = stable(2, seconds=6, timeout=300)
    cfg = inspect_config(stage)
    out.mkdir(parents=True, exist_ok=False)
    save(out, "config.json", cfg)
    print("Source:", cfg["image"], "| preStop:", bool(cfg["preStop"]), "| HPA CPU 20%")
    try:
        if mode == "delete":
            before = two
        else:
            from windows10 import start_load
            before = start_load(mode, stage, args.number, out, two)
        after = monitor(mode, stage, out, before, tag)
    finally:
        if mode == "shrink":
            bounds(2, 10)
    cfg2 = inspect_config(stage)
    ensure(cfg2==cfg, "configuration or Redis UID changed")
    save(out, "end.json", {"mode":mode, "stage":stage, "round":args.number,
         "cfg":cfg2, "final":after, "finished":time.time()})
    print("Redis UID unchanged | HPA 2..10 | READY 2/2 | DONE", flush=True)


if __name__ == "__main__":
    main()
