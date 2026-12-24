"""用相同节拍运行两组 ApacheBench，每次独立存档原始耗时、伸缩状态和通知。"""
import csv
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

from routes import HOST, IP, request

NS = 'delivery-plus'
ROOT = Path(__file__).resolve().parent.parent
OUT = Path.home() / 'course-1224' / 'proof'
DURATION, BATCH, C = 90, 72, 4
PERIOD, BASELINE, RECOVERY = 3, 30, 105
URL = f"http://{IP}/"
NAME = 'http_requests_per_second'
PROMQL = 'sum(rate(delivery_http_requests_total{namespace="delivery-plus",version="v1",outcome="ok"}[20s]))'
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def now():
    return datetime.now().astimezone().isoformat(timespec='milliseconds')


def kub(*args):
    return subprocess.check_output(['kubectl', '-n', NS, '--request-timeout=6s', *args],
                                   text=True, timeout=10).strip()


def get(kind, name):
    return json.loads(kub('get', kind, name, '-o', 'json'))


def events():
    status, _, _, data = request(HOST, '/station/events')
    assert status == 200
    return json.loads(data)


def metric_value(metric):
    if metric.get('type') == 'Resource':
        return 'cpu', metric['resource']['current']['averageUtilization']
    if metric.get('type') == 'Pods':
        assert metric['pods']['metric']['name'] == NAME
        val = metric['pods']['current']['averageValue']
        return 'qps', float(val[:-1])/1000 if val.endswith('m') else float(val)
    return '', None


def sample(prom):
    hpa = get('hpa', 'flask-app')
    dep = get('deploy', 'flask-app')
    h, d = hpa['status'], dep['status']
    metric = (h.get('currentMetrics') or [{}])[0]
    active, value = metric_value(metric)
    query = prom + '/api/v1/query?' + urllib.parse.urlencode({'query': PROMQL})
    with opener.open(query, timeout=2) as r:
        series = json.load(r)['data']['result']
    val = round(float(series[0]['value'][1]), 3) if series else None
    state = (events() or [{}])[0].get('state', 'none')
    return dict(metric=active, value=value, desired=h.get('desiredReplicas', 0),
                spec=dep['spec'].get('replicas', 0), ready=d.get('readyReplicas', 0),
                rate=val, last_notification=state, last_scale=h.get('lastScaleTime', ''))


def report(s):
    return (f"{s['sec']:6.1f}  {s['phase']:>8}   {s['metric']:>3} {str(s['value']):>6} "
            f"  {s['desired']:>2} {s['ready']:>2}   {str(s['rate']):>6}   {s['last_notification']}")


def log_metrics(directory, prom, start, rows, issues, stop):
    tick = start-BASELINE
    with (directory/'samples.csv').open('w', newline='') as f:
        writer = None
        while not stop.is_set():
            if stop.wait(max(0, tick-time.monotonic())):
                break
            tick += PERIOD
            try:
                s = sample(prom)
                t = round(time.monotonic()-start, 2)
                phase = 'idle' if t < 0 else ('load' if t < DURATION else 'cooldown')
                row = dict(at=now(), sec=t, phase=phase, **s)
                if not writer:
                    writer = csv.DictWriter(f, fieldnames=row)
                    writer.writeheader()
                writer.writerow(row)
                f.flush()
                rows.append(row)
                print(report(row), flush=True)
            except Exception as exc:
                issues.append((now(), str(exc)))
                print('sampling exception', repr(exc), flush=True)


def ab_traffic(directory, start):
    with (directory/'ab.txt').open('w') as out, (directory/'batches.csv').open('w', newline='') as f:
        writer = None
        for i in range(DURATION):
            time.sleep(max(0, start+i-time.monotonic()))
            stamp = now()
            tick = time.monotonic()
            path = directory/f'latency-{i+1:03d}.tsv'
            cmd = ['ab', '-n', str(BATCH), '-c', str(C), '-s', '4', '-g', str(path),
                   '-H', f'Host: {HOST}', URL]
            job = subprocess.run(cmd, capture_output=True, text=True, timeout=9, env=dict(os.environ, LC_ALL='C'))
            end = time.monotonic()
            out.write(f"\n--- {i+1} {stamp} ---\n{job.stdout}\n{job.stderr}")
            out.flush()
            job.check_returncode()

            def read(key, default=None):
                match = re.search(r'^' + re.escape(key) + r':\s+(\d+)', job.stdout, re.M)
                if not match and default is None:
                    raise ValueError(key)
                return int(match[1]) if match else default

            row = dict(batch=i+1, at=stamp, start=round(tick-start, 4), duration=round(end-tick, 4),
                       completed=read('Complete requests'), failed=read('Failed requests'),
                       non2xx=read('Non-2xx responses', 0), bytes=read('Document Length'))
            if writer is None:
                writer = csv.DictWriter(f, fieldnames=row)
                writer.writeheader()
            writer.writerow(row)
            f.flush()
            if row['completed'] != BATCH or row['failed'] or row['non2xx'] or end > start+i+1:
                raise RuntimeError(f'unexpected workload {row}')
    time.sleep(max(0, start+DURATION-time.monotonic()))


def save(directory, name, obj):
    (directory/name).write_text(json.dumps(obj, indent=2, ensure_ascii=False)+'\n', encoding='utf8')


def run(label):
    assert re.fullmatch(r'(?:cpu|qps)[1-9]', label)
    mode = label[:-1]
    folder = OUT/label
    assert get('ingress', 'parcel-canary')['metadata']['annotations']['nginx.ingress.kubernetes.io/canary-weight'] == '0'
    assert request(HOST, '/')[:2] == (200, 'v1')
    folder.mkdir(parents=True, exist_ok=False)
    prom = 'http://' + get('svc', 'parcel-prom')['spec']['clusterIP'] + ':9090'
    print(now(), 'applying', mode, 'HPA')
    print(kub('apply', '-f', str(ROOT/f'hpa-{mode}.yaml')))
    for _ in range(50):
        row = sample(prom)
        if (row['metric'] == mode and row['value'] is not None and row['rate'] is not None
                and row['rate'] < 1 and row['ready'] == row['spec'] == row['desired'] == 2
                and row['last_notification'] != 'firing'):
            break
        time.sleep(2)
    else:
        raise RuntimeError(f'wait for a healthy idle baseline, got {row}')
    save(folder, 'hpa-before.json', get('hpa', 'flask-app'))
    before = events()
    save(folder, 'events-before.json', before)
    print(f"AB: {BATCH} GET / every second x {DURATION}s, concurrency={C}, weight=0")
    print("second     phase   HPA  value  want ok   v1 QPS   last webhook")
    rows, issues, stop = [], [], threading.Event()
    start = time.monotonic() + BASELINE
    thread = threading.Thread(target=log_metrics, args=(folder,prom,start,rows,issues,stop))
    thread.start()
    try:
        time.sleep(max(0, start-time.monotonic()-0.1))
        assert rows and all(x['metric'] == mode and x['ready'] == 2 for x in rows)
        ab_traffic(folder, start)
        time.sleep(max(0, start+DURATION+RECOVERY-time.monotonic()))
    finally:
        stop.set()
        thread.join()
    save(folder, 'hpa-after.json', get('hpa', 'flask-app'))
    after = events()
    save(folder, 'events-after.json', after)
    new = [x for x in reversed(after) if x['id'] not in {b['id'] for b in before}]
    marks = [x['state'] for x in new]
    tt = []
    for f in sorted(folder.glob('latency-*.tsv')):
        with f.open() as stream:
            tt.extend(int(t['ttime']) for t in csv.DictReader(stream, delimiter='\t'))
    assert len(tt) == BATCH*DURATION
    load = [r for r in rows if r['phase']=='load']
    first = lambda fn: next((x['sec'] for x in rows if fn(x)), None)
    summary = dict(run=label, completed=len(tt), p95_ms=sorted(tt)[math.ceil(len(tt)*.95)-1],
                   peak_metric=max((r['value'] for r in load if r['value'] is not None), default=None),
                   want_over_2_s=first(lambda r:r['desired']>2),
                   ready_over_2_s=first(lambda r:r['ready']>2),
                   peak_ready=max(r['ready'] for r in load), final_ready=rows[-1]['ready'],
                   cooldown_2_s=first(lambda r:r['phase']=='cooldown' and r['ready']==r['desired']==2),
                   events=marks, sample_issues=issues)
    if summary['cooldown_2_s'] is not None:
        summary['cooldown_2_s'] = round(summary['cooldown_2_s']-DURATION,2)
    save(folder, 'summary.json', summary)
    print(label, 'complete', len(tt), 'failed=0 non2xx=0', f"p95={summary['p95_ms']}ms")
    print("first want>2 / ready>2 (s)", summary['want_over_2_s'], summary['ready_over_2_s'])
    print("peak / final ready", summary['peak_ready'], summary['final_ready'], 'webhook', *marks)
    assert not issues and marks == ['firing', 'resolved']
    assert new[0]['starts'] == new[1]['starts'] and new[0]['fingerprint'] == new[1]['fingerprint']
    assert summary['final_ready'] == 2
    if mode == 'qps':
        assert summary['peak_ready'] > 2


if __name__ == '__main__':
    run(sys.argv[1])
