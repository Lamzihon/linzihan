"""离线验收。无参数核对公开记录，--raw 从私有目录复核，绝不访问集群。"""
import argparse
import collections
import csv
import datetime as dt
import gzip
import hashlib
import json
import math
import re
import statistics as stats
from pathlib import Path

PUBLIC = Path(__file__).resolve().parents[1]/"validation"/"trials.json"
GROUPS = ["delete-before","delete-drain","shrink-before","shrink-drain","elastic-drain"]
ORDER = [f"{g}-{i}" for g in GROUPS for i in [1, 2, 3]]


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def read(p):
    return json.loads(p.read_text(encoding="utf-8"))


def file_id(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def sources(folder):
    return {f.name:file_id(f) for f in sorted(folder.iterdir()) if f.is_file()}


def active(pods):
    return {k for k,v in pods.items() if v["ready"] and not v.get("ending",v.get("terminating",False))}


def incident(p):
    """从同一时间线的HPA、Kubernetes事件和网关记录建立关联。"""
    when = read(p/"hpa.json")["when"]
    at = lambda s:dt.datetime.fromisoformat(s.replace("Z","+00:00")).timestamp()
    events = [v.split("\t") for v in (p/"events.tsv").read_text().splitlines() if v.startswith(when)]
    gone = {x[1] for x in events if x[3]=="Killing"}
    logs = (p/"ingress.log").read_text().splitlines()
    bad, = [q for q in logs if '"GET / HTTP/1.1" 502 ' in q]
    ok, = [q for q in logs if '"GET / HTTP/1.1" 200 ' in q]
    upstream = lambda s:s.split("] [] ")[1].split(":")[0]
    ip = upstream(bad)
    ready = {l.split("\t")[1] for l in (p/"endpoints.tsv").read_text().splitlines() if l.endswith("true")}
    require(len(gone)==8 and len(ready)==2 and ip not in ready and upstream(ok) in ready, "endpoint set")
    require(any(e[1] in gone and e[3]=="Unhealthy" and ip+":5000" in e[4] and
                "connection refused" in e[4] for e in events), "probe evidence")
    require(any("connect() to "+ip+":5000 failed" in q and "while connecting to upstream" in q
                for q in logs), "upstream error")
    require(at(when)<at(bad.split()[0])<at(ok.split()[0]), "timeline")
    return dict(removed=len(gone), failed_after_s=round(at(bad.split()[0])-at(when),3),
                retry_after_s=round(at(ok.split()[0])-at(bad.split()[0]),3), sources=sources(p))


def load_stats(d, initial):
    """以不变的Pod UID连接采样、整批计数和端点，按匿名序号导出。"""
    start,win,load,totals,ab = [read(d/(n+".json")) for n in
                              ["start","window","load","pod_totals","ab"]]
    fixed = d.name.startswith("shrink")
    size = 100000 if fixed else 600000
    require(len(start["pods"])==(10 if fixed else 2) and initial==win["pods"]==load["final"]
            and len(initial)==len(active(initial))==10, "pod membership")
    require(all(initial[k]==v for k,v in start["pods"].items()),"start UID or restart count")
    require(all(v["pods"][k]==initial[k] for v in load["samples"] for k in active(v["pods"])
                if k in initial and v["pods"][k]["ready"] and not v["pods"][k]["ending"]), "UID continuity")
    require(len({v["uid"] for v in initial.values()})==10,"nonunique UID")
    raw = (d/"ab.txt").read_text(encoding="utf-8")
    for key in ab:
        if key == "p95_ms":
            continue
        m = re.search("^"+re.escape(key)+r":\s+([0-9.]+)", raw, re.M)
        require(m or key=="Non-2xx responses","AB field")
        require((float(m[1]) if m else 0)==ab[key],key)
    hist = collections.Counter()
    with gzip.open(d/"times.tsv.gz","rt") as f:
        col = next(f).rstrip().split("\t").index("ttime")
        for line in f:
            hist[int(line.split("\t")[col])] += 1
    require(sum(hist.values())==size and min(hist)>=0,"latency count")
    n=0
    for ms,count in sorted(hist.items()):
        n+=count
        if n>=math.ceil(.95*size):
            break
    require(ms==ab["p95_ms"],"p95 nearest rank")
    with (d/"window.csv").open(newline="") as f:
        rows = {v["pod"]:v for v in csv.DictReader(f)}
    require(len(rows)==10 and set(initial)==set(rows)==set(totals),"window membership")
    samples = []
    for name in sorted(initial):
        a,b = win["first"][name],win["last"][name]
        require(load["t0"]<a["begin"]<=a["end"]<b["begin"]<=b["end"]<load["end"],"timestamp order")
        left = start["counts"].get(name,{"ok":0,"other":0})
        right = load["counts"][name]
        count = right["ok"]-left["ok"]
        require(count==totals[name] and left["ok"]<=a["ok"]<=b["ok"]<=right["ok"],"batch delta")
        require(left["other"]==a["other"]==b["other"]==right["other"],"application errors")
        us = [round((x[y]-load["t0"])*1e6) for x in [a,b] for y in ("begin","end")]
        secs = (b["begin"]+b["end"]-a["begin"]-a["end"])/2
        row = rows[name]
        require([int(row[k]) for k in ["before","after","delta","other"]]==
                [a["ok"],b["ok"],b["ok"]-a["ok"],0] and abs(secs-float(row["interval_s"]))<2e-6,
                "CSV delta")
        samples.append(dict(in_start=name in start["pods"],batch=count,first=a["ok"],last=b["ok"],us=us))
    t10 = next(v["at"]-load["t0"] for v in load["samples"] if len(active(v["pods"]))==10)
    return dict(n=int(ab["Complete requests"]), failed=int(ab["Failed requests"]),
                non2xx=int(ab["Non-2xx responses"]),concurrency=int(ab["Concurrency Level"]),
                p95_ms=ms,seconds=ab["Time taken for tests"],rps=ab["Requests per second"],
                observed_ten_s=round(t10,3), from_load_end_s=round(read(d/"clock.json")["trigger"]-load["end"],3),
                latency_rows=sum(hist.values()),samples=samples)


def extract(d):
    cfg,initial,states,client,clock,end = [read(d/(s+".json")) for s in
                                          ["config","initial","state","client","clock","end"]]
    delete = end["mode"]=="delete"
    require(d.name==f"{end['mode']}-{end['stage']}-{end['round']}","run label")
    require(cfg==end["cfg"] and bool(cfg["preStop"])==(end["stage"]=="drain"),"config or Redis UID")
    h=cfg["hpa"]
    require((h["minReplicas"],h["maxReplicas"],h["metrics"][0]["resource"]["target"]["averageUtilization"])
            ==(2,10,20), "HPA restoration")
    final = end["final"]
    require(len(final)==2 and active(final)==set(final)==active(states[-1]["endpoints"]) and
            final==states[-1]["pods"],"end state")
    gone = set(initial)-set(final)
    retired = {initial[k]["ip"] for k in gone}
    require(not ({x["uid"] for x in final.values()} & {initial[k]["uid"] for k in gone}),"old UID")
    require(len(gone)==(2 if delete else 8) and len(initial)==len(active(initial))==(2 if delete else 10),
            "removed count")
    if delete:
        require(set(re.findall(r'pod "([^"]+)" deleted',clock["command"]))==gone, "all deleted")
    else:
        require(all(k in initial and initial[k]==v for k,v in final.items()), "surviving UID")
    t0 = clock["trigger"]
    snap = []
    for s in states:
        p,e = active(s["pods"]),active(s["endpoints"])
        snap.append([round(1000*(s["at"]-t0)), len(p),len(e),len(s["pods"]),int(p==e==set(final))])
    logs = {}
    for l in (d/"ingress.log").read_text().splitlines():
        match = re.search(r'"GET / HTTP/1.1" (\d+) (\d+) "-" "'+re.escape(clock["tag"])+
                          r'-(\d+)"[^\[]+\[default-flask-service-80\] \[\] (\S+)', l)
        require(match,"ingress log format")
        code,nb,k,server=match.groups()
        require(k not in logs,"duplicate request")
        logs[k]=(code,nb,server.split(":")[0])
    known={k:v["ip"] for k,v in {**initial,**final}.items()}
    with (d/"http.csv").open(newline="",encoding="utf-8") as f:
        rec = list(csv.DictReader(f))
    require(len(rec)==len(client)==len(logs),"log coverage")
    samples = []
    for j,(c,r) in enumerate(zip(client,rec),1):
        require(all(str(val)==r[key] for key,val in c.items()) and c["seq"]==j and not c["error"], "client")
        ip=r["upstream"]
        require(logs[r["seq"]]==(r["status"],r["nbytes"],ip) and r["matched"]=="True","client vs ingress")
        if c["status"]==200:
            require(c["nbytes"]>=1000 and known[c["pod"]]==ip, "unexpected 200")
        endpoint="retired" if ip in retired else "no-target" if ip=="-" else "final" if ip in {
            v["ip"] for v in final.values()} else "unknown"
        samples.append([round((c["at"]-t0)*1000),c["status"],endpoint])
    result=dict(grace_s=cfg["grace_s"], pre_stop=bool(cfg["preStop"]), removed=len(gone),
                redis_unchanged=True, ingress_matches=len(logs), samples=samples, states=snap,
                sources=sources(d))
    if not delete:
        result["load"]=load_stats(d,initial)
    return result

def spread(x):
    require(len(x)==10 and min(x)>0,"ten nonempty counters required")
    return dict(total=sum(x),lo=min(x),hi=max(x),span=max(x)-min(x),
                cv=round(stats.pstdev(x)*100/stats.mean(x),10))


def check(name,row):
    mode,stage,num=name.split("-")
    delete = mode=="delete"
    require(row["removed"]==(2 if delete else 8) and row["redis_unchanged"] is True and
            row["pre_stop"]==(stage=="drain") and row["grace_s"]==(25 if stage=="drain" else 8),name)
    qs = row["samples"]
    ss = row["states"]
    require(len(qs)==row["ingress_matches"] and all(a[0]<b[0] for a,b in zip(qs,qs[1:])), "request order")
    require(len([q for q in qs if q[0]<0 and q[1]==200])>=8 and
            all(q[1:]==[200,"final"] for q in qs[-10:]),"stable end")
    require(all(a[0]<b[0] for a,b in zip(ss,ss[1:])) and ss[-1][1:]==[2,2,2,1],"state order")
    require(all(q[2] in {200:{"retired","final"}, 502:{"retired"},503:{"no-target"}}[q[1]] for q in qs),
            "unexplained status or upstream")
    codes = collections.Counter(s[1] for s in qs)
    changed=next(s[0] for s in ss if s[1] != (2 if delete else 10) or s[2] != (2 if delete else 10) or s[4])
    first=next(q[0] for q in qs if q[0]>=0 and q[1:]==[200,"final"])
    ready=next(s[0] for s in ss if s[4])
    if delete:
        require(min(s[2] for s in ss)==0, "no endpoint gap observed")
    # 相同起点、相同样本量，避免较长的停机宽限期稀释错误率。
    after = [q for q in qs if q[0]>=0]
    require(len(after)>=30 and (after[29][0]-after[0][0])<6500, "first 30 probes")
    result=dict(trial=name, count=len(qs), ok=codes[200], bad_gateway=codes[502],
                unavailable=codes[503], min_endpoints=min(s[2] for s in ss),
                consecutive_200=sum(q[1]==200 for q in qs[-10:]),
                from_trigger_30_bad=sum(q[1]==502 for q in after[:30]),
                old_ok_after=sum(q[1:]==[200,"retired"] for q in after),
                old_ok_after_change=sum(q[1:]==[200,"retired"] and q[0]>=changed for q in qs),
                new_ok_ms=first if delete else None,
                observed_change_ms=changed, two_ready_ms=ready,
                last_error_ms=max([q[0] for q in qs if q[1]!=200]+[0]),
                terminal_ms=ss[-1][0])
    if delete:
        return result
    load=row["load"]
    size=100000 if mode=="shrink" else 600000
    require(load["n"]==load["latency_rows"]==size and load["failed"]==load["non2xx"]==0 and
            load["concurrency"]==100 and abs(load["seconds"]*load["rps"]-size)<10, "AB total")
    copies=load["samples"]
    require(sum(x["in_start"] for x in copies)==(10 if mode=="shrink" else 2), "starting Pods")
    require(all(0<=x["first"]<x["last"] and x["batch"]>=x["last"]-x["first"] for x in copies), "counters")
    require(all(x["us"]==sorted(x["us"]) and x["us"][0]>0 for x in copies),"snapshot clocks")
    intervals = [(s[2]+s[3]-s[0]-s[1])/2e6 for s in [x["us"] for x in copies]]
    require(min(intervals)>=7.98 and max(intervals)<9, "measurement interval")
    delta=[x["last"]-x["first"] for x in copies]
    whole=spread([x["batch"] for x in copies])
    require(whole["total"]==size,"pod and client totals")
    skew=max(max(x["us"][i+1] for x in copies)-min(x["us"][i] for x in copies) for i in [0,2])
    common=spread(delta)
    common.update(min_s=round(min(intervals),5),max_s=round(max(intervals),5),
                  rate_cv=spread([v/s for v,s in zip(delta,intervals)])["cv"],skew_us=skew)
    result.update(full=whole,common=common,
                  ab={k:v for k,v in load.items() if k!="samples"})
    return result


def recompute(raw):
    rows={key:extract(raw/"runs"/key) for key in ORDER}
    require(len({read(raw/"runs"/key/"config.json")["redis_uid"] for key in ORDER})==1,"Redis across trials")
    return {"schema":1, "incident":incident(raw/"incident"), "runs":rows}


def report(doc, only=None):
    require(doc["schema"]==1 and sorted(doc["runs"])==sorted(ORDER),"15 trials expected")
    obs=doc["incident"]
    require(obs["removed"]==8 and obs["failed_after_s"]>0 and obs["retry_after_s"]>0,"incident")
    stats_by_run={}
    rows=[]
    for k in ORDER:
        v=doc["runs"][k]
        require(all(re.fullmatch("[0-9a-f]{64}",h) for h in v["sources"].values()),"digest")
        stats_by_run[k]=check(k,v)
        if not only or only==k.split("-")[0]:
            rows.append(stats_by_run[k])
    print("trial                 GET   200  502  503  ready(s)    AB(N)  10-Pod window   range   CV(%)")
    for r in rows:
        m=r["trial"]
        line=f"{m:20} {r['count']:4} {r['ok']:5} {r['bad_gateway']:4} {r['unavailable']:4}  {r['two_ready_ms']/1000:8.3f}"
        if "common" in r:
            s=r["common"]
            line+=f"  {r['ab']['n']:7} {s['total']:14} {s['span']:7} {s['cv']:8.4f}"
        print(line)
    print("AB requests",sum(s["ab"]["n"] for s in rows if "ab" in s),
          "| HTTP probes",sum(s["count"] for s in rows),"| all checks passed")
    return stats_by_run


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw",type=Path,help="目录下须有incident和runs两个子目录")
    parser.add_argument("--export",type=Path,help="只向不存在的新文件导出脱敏记录")
    parser.add_argument("--file",type=Path,default=PUBLIC)
    parser.add_argument("--only",choices=("delete","shrink","elastic"))
    args=parser.parse_args()
    if args.export and not args.raw:
        parser.error("--export needs --raw")
    doc=recompute(args.raw) if args.raw else read(args.file)
    report(doc,args.only)
    if args.export:
        with args.export.open("x", encoding="utf-8") as f:
            json.dump(doc,f,separators=(",",":"),ensure_ascii=False)
            f.write("\n")
    elif args.raw:
        require(doc==read(args.file),"published data differs from raw evidence")
        print("Raw evidence agrees with the published file.")


if __name__=="__main__":
    main()
