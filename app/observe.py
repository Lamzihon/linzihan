"""用原镜像中的快递应用运行单进程实例，指标只统计请求类别和结果，不记录用户输入。"""
import os
import runpy
import threading
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from flask import request

app = runpy.run_path("/app/app.py")["app"]
pod = os.environ["HOSTNAME"]
hits = Counter()
lock = threading.Lock()
stages = {"single", "double", "elastic", "check", "recovery"}


@app.get("/live")
def live():
    """只检查 Flask 能否应答，Redis 连接由原应用的 /health 验证。"""
    return "alive", 200


@app.after_request
def record(response):
    """在请求完成时计数。只有约定的短标签可以进入时序库。"""
    response.headers["X-Served-By"] = pod
    if request.path not in ("/health", "/live", "/favicon.ico"):
        stage = request.headers.get("X-Course-Run", "")
        stage = stage if stage in stages else "normal"
        result = "ok" if 200 <= response.status_code < 300 else "other"
        with lock:
            hits[stage, result] += 1
    return response


class MetricsHandler(BaseHTTPRequestHandler):
    """指标仅在 Pod 内部端口暴露，不经过业务 Ingress。"""

    def do_GET(self):
        if self.path != "/metrics":
            self.send_error(404)
            return
        lines = ["# HELP delivery_http_requests_total Completed business responses without health probes.",
                 "# TYPE delivery_http_requests_total counter"]
        with lock:
            for stage in sorted(stages | {"normal"}):
                for outcome in ("ok", "other"):
                    labels = f'stage="{stage}",result="{outcome}"'
                    lines.append(f"delivery_http_requests_total{{{labels}}} {hits[stage, outcome]}")
        data = ("\n".join(lines) + "\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *values):
        # 忽略内部采集请求，业务日志仍由 Flask 记录。
        return


if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", 9101), MetricsHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    # 用同一份原应用对比两种 WSGI 服务。日常入口使用 Waitress 复用上游连接。
    if os.getenv("COURSE_SERVER", "waitress") == "werkzeug":
        app.run(host="0.0.0.0", port=5000, threaded=True, use_reloader=False)
    else:
        from waitress import serve
        serve(app, host="0.0.0.0", port=5000, threads=8, channel_timeout=80,
              connection_limit=800, expose_tracebacks=False)
