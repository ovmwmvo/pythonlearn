"""第 16 周：轨迹告警通知（Log / Webhook / SMTP 邮件）与 plate-alert CLI。"""
import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import alert_notify as an
import bookctl as bc


def _checks():
    return {
        "checked_segments": 3,
        "anomalies": [
            {"plate_no": "苏CLL866", "reason": "teleport", "from": "东门", "to": "西门",
             "gap_sec": 1.0, "distance_km": 3.5, "speed_kmh": 12600.0},
            {"plate_no": "苏CLL866", "reason": "bad_interval", "from": "西门", "to": "北门",
             "gap_sec": None},
            {"plate_no": "黑E99999", "reason": "too_slow", "from": "东门", "to": "南门",
             "gap_sec": 21600.0, "distance_km": 2.0, "speed_kmh": 0.33},
        ],
        "by_reason": {"teleport": 1, "bad_interval": 1, "too_slow": 1},
    }


# ---------- 告警构造与过滤 ----------

def test_build_alerts_severity_and_message():
    alerts = an.build_alerts(_checks(), detected_at="2026-12-29T10:00:00",
                             plate_display={"苏CLL866": "苏C·LL866"})
    assert [a.severity for a in alerts] == ["critical", "critical", "warning"]
    assert "瞬移/套牌嫌疑" in alerts[0].message
    assert "苏C·LL866" in alerts[0].message and "12600.0km/h" in alerts[0].message
    assert alerts[0].detected_at == "2026-12-29T10:00:00"
    assert "时间间隔异常" in alerts[1].message
    assert len(an.filter_alerts(alerts, "critical")) == 2
    assert len(an.filter_alerts(alerts, "warning")) == 3


def test_log_and_dry_run_notifiers(capsys):
    alerts = an.build_alerts(_checks())
    assert an.LogNotifier().send(alerts) == 3
    dry = an.DryRunNotifier()
    assert dry.send(alerts, subject="测试告警") == 3
    payload = dry.payloads[0]
    assert payload["subject"] == "测试告警" and payload["count"] == 3
    assert payload["alerts"][0]["reason"] == "teleport"


# ---------- Webhook（真实回环 HTTP） ----------

def test_webhook_notifier_posts_json_and_bearer_token():
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            received.append({
                "auth": self.headers.get("Authorization"),
                "ctype": self.headers.get("Content-Type"),
                "body": json.loads(self.rfile.read(length).decode("utf-8")),
            })
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/alert"
        alerts = an.build_alerts(_checks())
        assert an.WebhookNotifier(url, token="secret").send(alerts) == 3
        assert len(received) == 1
        assert received[0]["auth"] == "Bearer secret"
        assert "application/json" in received[0]["ctype"]
        assert received[0]["body"]["count"] == 3
        assert received[0]["body"]["alerts"][0]["speed_kmh"] == 12600.0
    finally:
        server.shutdown()
        server.server_close()
        th.join(timeout=3)


def test_webhook_notifier_raises_on_http_error():
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.send_response(500)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/alert"
        with pytest.raises(RuntimeError, match="HTTP 500"):
            an.WebhookNotifier(url).send(an.build_alerts(_checks()))
    finally:
        server.shutdown()
        server.server_close()
        th.join(timeout=3)


# ---------- SMTP 邮件（假 smtplib，不联网） ----------

def test_email_notifier_uses_smtp_starttls_and_login():
    calls = []

    class FakeSmtp:
        def __init__(self, host, port, timeout=None):
            calls.append(("connect", host, port, timeout))

        def __enter__(self):
            return self

        def __exit__(self, *args):
            calls.append(("close",))

        def starttls(self):
            calls.append(("starttls",))

        def login(self, user, password):
            calls.append(("login", user, password))

        def send_message(self, msg):
            calls.append(("send", msg["Subject"], msg["To"], msg.get_content()))

    notifier = an.EmailNotifier(
        host="smtp.example.com", port=587, user="bot", password="app-secret",
        sender="bot@example.com", recipients=["ops@example.com"],
        smtp_factory=FakeSmtp,
    )
    assert notifier.send(an.build_alerts(_checks()), subject="卡口异常") == 3
    assert ("connect", "smtp.example.com", 587, 10.0) in calls
    assert ("starttls",) in calls
    assert ("login", "bot", "app-secret") in calls
    sent = [c for c in calls if c[0] == "send"][0]
    assert "卡口异常 (3 条)" in sent[1] and sent[2] == "ops@example.com"
    assert "12600.0km/h" in sent[3]


# ---------- 通道选择 ----------

def test_build_notifiers_env_and_fallback(monkeypatch):
    monkeypatch.delenv("ALERT_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("ALERT_EMAIL_TO", raising=False)
    assert [type(n) for n in an.build_notifiers({})] == [an.LogNotifier]
    assert [type(n) for n in an.build_notifiers({}, dry_run=True)] == [an.DryRunNotifier]

    monkeypatch.setenv("ALERT_WEBHOOK_URL", "http://127.0.0.1:1/hook")
    monkeypatch.setenv("ALERT_WEBHOOK_TOKEN", "tok")
    channels = an.build_notifiers({})
    assert len(channels) == 1 and isinstance(channels[0], an.WebhookNotifier)
    assert channels[0].token == "tok"

    monkeypatch.setenv("ALERT_EMAIL_TO", "a@example.com,b@example.com")
    monkeypatch.setenv("ALERT_SMTP_HOST", "smtp.example.com")
    channels = an.build_notifiers({})
    assert [type(n) for n in channels] == [an.WebhookNotifier, an.EmailNotifier]
    assert channels[1].recipients == ["a@example.com", "b@example.com"]

    monkeypatch.delenv("ALERT_SMTP_HOST", raising=False)
    with pytest.raises(ValueError, match="smtp-host"):
        an.build_notifiers({"email": "a@example.com", "smtp_host": ""})


# ---------- CLI ----------

def test_cli_plate_alert_dry_run_and_webhook(practice_dir, tmp_path):
    db = tmp_path / "alerts.db"
    store = bc.PassageStore(db)
    store.upsert_many([
        bc.PlatePassage("苏CLL866", "苏C·LL866", 0.93, 0.99, camera="东门",
                        image_path="1.jpg", passed_at="2026-12-29T09:00:00"),
        bc.PlatePassage("苏CLL866", "苏C·LL866", 0.93, 0.99, camera="西门",
                        image_path="2.jpg", passed_at="2026-12-29T09:00:01"),
    ])

    def run(*args):
        return subprocess.run(
            [sys.executable, str(practice_dir / "bookctl.py"), "--db", str(db), *args],
            cwd=practice_dir, capture_output=True, text=True, encoding="utf-8", timeout=20,
        )

    r = run("plate-alert", "--dry-run")
    assert r.returncode == 0, r.stderr
    assert "告警 1 条 critical 1" in r.stdout and "12600.0km/h" in r.stdout
    assert "通道: dry-run=1" in r.stdout

    r = run("plate-alert", "--dry-run", "--format", "json", "--min-severity", "warning")
    assert r.returncode == 0
    data = json.loads(r.stdout)
    assert data["dispatch"]["total"] == 1
    assert data["alerts"][0]["severity"] == "critical"

    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            received.append(json.loads(self.rfile.read(length).decode("utf-8")))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/alert"
        r = run("plate-alert", "--webhook", url, "--webhook-token", "tk")
        assert r.returncode == 0, r.stderr
        assert "通道: webhook=1" in r.stdout
        assert received[0]["alerts"][0]["speed_kmh"] == 12600.0
    finally:
        server.shutdown()
        server.server_close()
        th.join(timeout=3)


@pytest.mark.skipif(
    not (bc.Path(__file__).parent.parent / "models" / "license_plate_detection_lpd_yunet_2023mar.onnx").exists()
    or not (bc.Path(__file__).parent.parent.parent / "Day21" / "car" / "img" / "0.jpg").is_file(),
    reason="本地未下载 ONNX 模型或缺少 Day21 真机素材",
)
def test_real_ocr_alert_end_to_end(practice_dir, tmp_path):
    import plate_ledger as ledger
    src = (practice_dir.parent / "Day21" / "car" / "img" / "0.jpg").read_bytes()
    store = bc.PassageStore(tmp_path / "real_alert.db")
    for name, cam, at in [("a.jpg", "东门", "2026-12-29T09:00:00"),
                          ("b.jpg", "西门", "2026-12-29T09:00:10")]:
        p = tmp_path / name
        p.write_bytes(src)
        ledger.record_paths([p], store, camera=cam, now=at)
    report = store.trace_report(camera_map=bc.CameraMap(practice_dir / "camera_distances.json"))
    alerts = an.build_alerts(report["checks"])
    assert len(alerts) == 1 and alerts[0].severity == "critical"
    assert alerts[0].speed_kmh == 1260.0


# ---------- 定时巡检接入告警（异常只报一次） ----------

def test_watch_job_dispatches_new_alert_once(tmp_path, monkeypatch):
    import bookctl_scheduler as sched
    import plate_ledger as ledger
    from datetime import datetime, timedelta

    shots = tmp_path / "shots"
    shots.mkdir()
    img = shots / "new.jpg"
    import cv2
    import numpy as np
    assert cv2.imencode(".jpg", np.full((32, 48, 3), 100, np.uint8))[1].tofile(str(img)) is None

    class FakePipeline:
        def run(self, bgr, min_text_score=0.0):
            import plate_ocr_pipeline as pl
            return [pl.PlateOcrResult("苏C·LL866", 0.93, 0.99, (0, 0, 1, 1), ())]

    monkeypatch.setattr("plate_ocr_pipeline.PlateOcrPipeline", FakePipeline)
    now = datetime.now()
    store = bc.PassageStore(tmp_path / "watch_alert.db")
    store.upsert_many([bc.PlatePassage(
        "苏CLL866", "苏C·LL866", 0.93, 0.99, camera="东门",
        image_path="seed.jpg", direction="in",
        passed_at=(now - timedelta(seconds=1)).isoformat(timespec="seconds"))])

    class SpyNotifier(an.Notifier):
        name = "spy"

        def __init__(self):
            self.batches = []

        def send(self, alerts, subject="车牌轨迹异常告警"):
            self.batches.append(list(alerts))
            return len(alerts)

    spy = SpyNotifier()
    watcher = ledger.PlateWatcher(camera="西门", direction="out")
    job = sched.make_plate_watch_job(str(shots), store=store, watcher=watcher,
                                     alert_notifiers=[spy])
    clock = datetime(2026, 12, 29, 10, 0, 0)
    s = sched.Scheduler(clock=lambda: clock)
    s.add_job("plate-watch", sched.IntervalTrigger(5), job)
    clock = datetime(2026, 12, 29, 10, 0, 5)
    assert s.run_pending()[0].books == 1
    assert len(spy.batches) == 1 and spy.batches[0][0].reason == "teleport"
    clock = datetime(2026, 12, 29, 10, 0, 10)
    assert s.run_pending()[0].books == 0
    assert len(spy.batches) == 1   # 同一异常不重复推送
