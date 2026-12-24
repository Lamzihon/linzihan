"""内网通知落盘。回调只接受来自 Alertmanager 的集群内请求，查看页只读。"""
import json
import logging
import sqlite3
import threading
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from flask import Flask, jsonify, request, send_from_directory
from waitress import serve

root = Path("/opt/station")
tz = timezone(timedelta(hours=8))
file = "/data/alerts.db"
web = Flask("view")
hook = Flask("callback")
hook.config["MAX_CONTENT_LENGTH"] = 65536
with sqlite3.connect(file) as db:
    db.execute("""CREATE TABLE IF NOT EXISTS events(
        id INTEGER PRIMARY KEY, state TEXT, starts TEXT, ends TEXT, observed TEXT,
        fingerprint TEXT, description TEXT, UNIQUE(fingerprint, starts, state))""")


@hook.post("/receive")
def receive():
    payload = request.get_json()
    if not isinstance(payload, dict) or not isinstance(payload.get("alerts"), list):
        return "bad alert", 400
    for alert in payload["alerts"]:
        if alert.get("labels", {}).get("alertname") != "ParcelTrafficHigh":
            continue
        state = alert.get("status")
        if state not in ("firing", "resolved"):
            continue
        at = datetime.now(tz).isoformat(timespec="seconds")
        row = (state, alert["startsAt"], alert["endsAt"] if state == "resolved" else "",
               at, alert["fingerprint"], alert.get("annotations", {}).get("description", "")[:180])
        with sqlite3.connect(file) as db:
            cur = db.execute("INSERT OR IGNORE INTO events(state,starts,ends,observed,fingerprint,description) VALUES (?,?,?,?,?,?)", row)
            if cur.rowcount:
                print("Webhook", at, "ParcelTrafficHigh", state, alert["fingerprint"], flush=True)
    return "ok", 200


def events():
    with sqlite3.connect(file) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("SELECT * FROM events ORDER BY id DESC LIMIT 30").fetchall()
    return [dict(row) for row in rows]


def query(expr):
    url = "http://parcel-prom:9090/api/v1/query?" + urllib.parse.urlencode({"query": expr})
    try:
        with urllib.request.urlopen(url, timeout=1.5) as resp:
            return json.load(resp)["data"]["result"]
    except Exception as exc:
        logging.warning("query unavailable: %s", type(exc).__name__)
        return []


@web.get("/station/events")
def history():
    return jsonify(events())


@web.get("/station/data")
def data():
    now = datetime.now(tz)
    signal = query('sum by (pod,version) (rate(delivery_http_requests_total{namespace="delivery-plus",outcome="ok"}[20s]))')
    up = query('up{namespace="delivery-plus",service=~"flask-service.*"} == 1')
    ready = {v["metric"]["pod"] for v in up}
    samples = [{"pod": v["metric"]["pod"], "version": v["metric"]["version"],
                "rate": round(float(v["value"][1]), 3)}
               for v in signal if v["metric"].get("pod") in ready]
    samples.sort(key=lambda v:(v["version"], v["pod"]))
    series = query("parcel:requests_per_second:sum[6m]")
    points = [[int(t), round(float(x), 2)] for t,x in series[0]["values"]] if series else []
    return jsonify(time=now.strftime("%H:%M:%S"), pods=samples, events=events(), points=points)


@web.get("/")
@web.get("/station")
@web.get("/station/")
def home():
    return send_from_directory(root, "index.html")


@web.get("/live")
def live():
    return "ok"


if __name__ == "__main__":
    threading.Thread(target=serve, args=(hook,), kwargs={"port":9096,"threads":2}, daemon=True).start()
    serve(web, port=8080, threads=4)
