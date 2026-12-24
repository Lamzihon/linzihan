"""在实验四应用上实现两个可独立放量的版本。每进程一套指标，不记录手机号或包裹号。"""
import os
import re
import runpy
from flask import jsonify, request
from prometheus_client import CollectorRegistry, Counter, Histogram, start_http_server
from waitress import serve

original = runpy.run_path("/app/app.py")
app = original["app"]
db = original["r"]
pod = os.environ["HOSTNAME"]
version = os.environ["RELEASE"]
assert version in ("v1", "v2")
registry = CollectorRegistry()
requests = Counter("delivery_http_requests", "Completed parcel application requests",
                   ["version", "outcome"], registry=registry)
latency = Histogram("delivery_request_seconds", "Seconds for parcel application responses",
                    ["version"], registry=registry,
                    buckets=(.001, .0025, .005, .01, .025, .05, .1, .25, .5, 1, 2))
for result in ("ok", "other"):
    requests.labels(version, result).inc(0)


@app.get("/live")
def live():
    return "alive"


@app.get("/version")
def version_check():
    return jsonify(service="parcel", release=version, pod=pod,
                   feature="queue-summary" if version == "v2" else "standard")


@app.before_request
def start_timer():
    import time
    request.start_at = time.perf_counter()
    if request.method == "POST" and request.path == "/register":
        if not (re.fullmatch(r"[0-9]{4,11}", request.form.get("phone", ""))
                and all(re.fullmatch(r"[\w \-]{1,24}", request.form.get(x, ""))
                        for x in ("carrier", "shelf"))):
            return "Invalid test input", 400


@app.after_request
def observe(response):
    import time
    response.headers["X-Release"] = version
    response.headers["X-Served-By"] = pod
    if request.path in ("/health", "/live", "/favicon.ico"):
        return response
    # 灰度版本把实际待取数量放在查询框前，首页不展示个人信息。
    if request.path == "/" and response.status_code == 200 and version == "v2":
        count = int(db.zcard("packages:pending"))
        text = response.get_data(as_text=True)
        banner = ('<div class="card" style="border-left:5px solid #127a69">'
                  '<span style="font-size:14px;color:#137264">站点速览 · 新版</span>'
                  f'<h3 style="margin-top:8px">当前有 {count} 件包裹待取</h3>'
                  '<a style="color:#146e8b" href="/station">查看站点运行状态 →</a></div>')
        response.set_data(text.replace('<div class="card">', banner + '<div class="card">', 1))
    result = "ok" if 200 <= response.status_code < 300 else "other"
    requests.labels(version, result).inc()
    latency.labels(version).observe(time.perf_counter() - request.start_at)
    return response


if __name__ == "__main__":
    start_http_server(9101, registry=registry)
    serve(app, host="0.0.0.0", port=5000, threads=6, channel_timeout=40,
          connection_limit=300, expose_tracebacks=False)
