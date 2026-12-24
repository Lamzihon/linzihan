"""只读复算。python3 -B tests/review.py [原始实测目录]，本脚本只用标准库。"""
from collections import Counter
import csv
import json
import math
from pathlib import Path
import sys


def records(path, sep=','):
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f, delimiter=sep))


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def canary(folder):
    raw = records(folder/'canary.csv')
    stages = records(folder/'canary-stages.csv')
    assert len(raw) == 6000 and len(stages) == 6
    for i, p in enumerate((0, 10, 30, 50, 100, 0)):
        rows = raw[i*1000:i*1000+1000]
        for j, row in enumerate(rows):
            assert int(row['stage']) == i+1 and int(row['seq']) == j+1
            assert row['status'] == '200' and int(row['target_pct']) == p
            assert row['release'] in ('v1','v2')
            assert (row['release'] == 'v2') == row['pod'].startswith('flask-app-v2-')
        counts = Counter(x['release'] for x in rows)
        assert all(int(stages[i][k]) == counts[k] for k in ['v1','v2'])
        assert float(stages[i]['actual_pct']) == counts['v2']/10
        assert float(stages[i]['delta_pp']) == round(counts['v2']/10-p, 2)
        assert abs(counts['v2']/10-p) <= 4*math.sqrt(p*(100-p)/1000)
    print('Canary: 6000 rows, 6 stages OK')


def review(root, label):
    folder = root/label
    summary = read(folder/'summary.json')
    batches = records(folder/'batches.csv')
    assert len(batches) == 90
    timings = []
    for i, batch in enumerate(batches):
        assert int(batch['batch']) == i+1 and int(batch['completed']) == 72
        assert int(batch['non2xx']) == int(batch['failed']) == 0
        assert i <= float(batch['start']) < i+1 and float(batch['start'])+float(batch['duration']) < i+1
        raw = records(folder/f'latency-{i+1:03d}.tsv', '\t')
        assert len(raw) == 72
        timings += [int(v['ttime']) for v in raw]
    assert len(timings) == summary['completed'] == 6480
    p95 = sorted(timings)[math.ceil(.95*len(timings))-1]
    assert p95 == summary['p95_ms']
    before = {e['id'] for e in read(folder/'events-before.json')}
    events = [e for e in reversed(read(folder/'events-after.json')) if e['id'] not in before]
    assert [e['state'] for e in events] == ['firing','resolved']
    assert len({(e['fingerprint'], e['starts']) for e in events}) == 1
    assert events[1]['ends'] and events[0]['observed'] <= events[1]['observed']
    rows = records(folder/'samples.csv')
    load = [r for r in rows if r['phase'] == 'load']
    assert not summary['sample_issues'] and len(load) >= 29
    assert all(r['metric'] == label[:-1] for r in load)
    peak = max(int(r['ready']) for r in load)
    first = next((float(r['sec']) for r in rows if int(r['ready']) > 2), None)
    assert peak == summary['peak_ready'] and first == summary['ready_over_2_s']
    assert int(rows[0]['ready']) == int(rows[-1]['ready']) == 2
    assert max(float(r['value']) for r in load) == summary['peak_metric']
    if label.startswith('qps'):
        assert peak > 2
    returned = next(float(r['sec']) for r in rows if r['phase']=='cooldown' and r['ready']==r['desired']=='2')
    assert summary['cooldown_2_s'] == round(returned-90,2)
    down = f'{returned-90:.2f}' if first is not None else '-'
    print(f"{label:5} {len(timings):6}    {p95:3}  {summary['peak_metric']:7}  "
          f"{str(first if first is not None else '-'):>7}    {peak:2}     {down:>6}   paired")
    return events[0]['starts']


if __name__ == '__main__':
    root = Path(sys.argv[1]) if len(sys.argv)>1 else Path.home()/'course-1224'/'proof'
    canary(root)
    print('run    2xx   P95ms  metric   first>s  peak  back/s   webhook')
    starts = [review(root, name) for name in ('cpu1','qps1','qps2','cpu2','cpu3','qps3')]
    assert len(set(starts)) == 6
    print('38880 requests verified; 6 distinct alert cycles; all checks passed.')
