"""在实验机对真实 Ingress 分阶段抽样。无强制分流头，每次新建连接。"""
import csv
import json
import math
import signal
import subprocess
import time
from datetime import datetime
from pathlib import Path

from routes import HOST, request, check

PROOF = Path.home() / 'course-1224' / 'proof'
N, RATE = 1000, 27
STEPS = [0, 10, 30, 50, 100, 0]
KEY = "nginx.ingress.kubernetes.io/canary-weight"


def change(value):
    subprocess.run(['kubectl', '-n', 'delivery-plus', 'annotate', 'ingress', 'parcel-canary',
                    f"{KEY}={value}", '--overwrite'], check=True, stdout=subprocess.DEVNULL)


def weight():
    rule = json.loads(subprocess.check_output(['kubectl', '-n', 'delivery-plus', 'get',
                                              'ingress', 'parcel-canary', '-ojson']))
    assert rule['spec']['rules'][0]['host'] == HOST
    return int(rule['metadata']['annotations'][KEY])


def run():
    PROOF.mkdir(exist_ok=True, parents=True)
    check()
    assert weight() == 0, 'manual traffic policy already active'
    passed = True
    with (PROOF/'canary.csv').open('w', newline='') as f, (PROOF/'canary-stages.csv').open('w', newline='') as s:
        raw, sums = csv.writer(f), csv.writer(s)
        raw.writerow(['stage', 'target_pct', 'seq', 'utc_offset_time', 'status', 'release', 'pod', 'latency_ms'])
        sums.writerow(['stage', 'target_pct', 'v1', 'v2', 'bad', 'actual_pct', 'delta_pp'])
        try:
            print('\nstep target    v1    v2   bad    actual     error(pp)')
            for stage, goal in enumerate(STEPS, 1):
                change(goal)
                time.sleep(5)
                assert weight() == goal
                counts = {'v1': 0, 'v2': 0, 'bad': 0}
                start = time.monotonic()
                for i in range(N):
                    time.sleep(max(0, start + i/RATE - time.monotonic()))
                    at = datetime.now().astimezone().isoformat(timespec='milliseconds')
                    tic = time.monotonic()
                    try:
                        status, version, pod, data = request(HOST, '/version')
                        obj = json.loads(data)
                        if (status != 200 or version not in ('v1', 'v2') or obj['release'] != version
                                or obj['pod'] != pod or pod.startswith("flask-app-v2-") != (version == 'v2')):
                            raise ValueError("bad release response")
                        counts[version] += 1
                    except Exception as exc:
                        counts['bad'] += 1
                        status, version, pod = 0, 'bad', type(exc).__name__
                    raw.writerow([stage, goal, i+1, at, status, version, pod, round(1000*(time.monotonic()-tic), 3)])
                n1, n2, bad = (counts[k] for k in ('v1','v2','bad'))
                pct = n2*100/N
                diff = pct-goal
                sums.writerow([stage, goal, n1, n2, bad, round(pct, 2), round(diff, 2)])
                s.flush()
                f.flush()
                print(f'{stage:>3}  {goal:>4}% {n1:>5} {n2:>5} {bad:>5}  {pct:>7.2f}%    {diff:>+6.2f}')
                # 仅作异常筛查。边界档必须精确，其他档允许四个二项分布标准差。
                passed &= not bad and abs(diff) <= 4*math.sqrt(goal*(100-goal)/N)
        finally:
            change(0)
    assert weight() == 0 and passed, 'inspect individual samples'
    print(f'{N*len(STEPS)} unforced requests; canary weight restored to 0.')


if __name__ == '__main__':
    def stop(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    run()
