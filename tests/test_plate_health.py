"""第 17 周：卡口设备健康监控与告警分发。"""
import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import alert_notify as an
import bookctl as bc
import plate_health as ph


def _row(camera="东门", at="2026-12-29T18:00:00", score=0.93,
         plate="苏CLL866", rid=1, image="a.jpg"):
    return {
        "id": rid, "plate_no": plate, "plate_display": plate,
        "rec_score": score, "det_score": 0.99, "camera": camera,
        "image_path": image, "passed_at": at, "source": "ocr", "direction": "",
    }


# ---------- 聚合与判定 ----------

def test_healthy_camera_report():
    rows = [_row(rid=1), _row(at="2026-12-29T18:10:00", plate="黑E99999", rid=2)]
    report = ph.build_health_report(rows, now="2026-12-29T19:00:00")
    assert report["summary"] == {
        "total_cameras": 1, "healthy": 1, "warning": 0, "critical": 0,
        "total_passages": 2,
    }
    c = report["cameras"][0]
    assert c["camera"] == "东门" and c["total"] == 2 and c["unique_plates"] == 2
    assert c["avg_rec_score"] == pytest.approx(0.93)
    assert c["silence_hours"] == pytest.approx(0.83, abs=0.01)
    assert c["status"] == "ok" and c["issues"] == []
    assert ph.health_to_alerts(report) == []


def test_silence_and_low_score_and_unlabeled():
    rows = [
        _row(camera="东门", at="2026-12-28T09:00:00", score=0.95, rid=1),
        _row(camera="东门", at="2026-12-28T10:00:00", score=0.40, rid=2),
        _row(camera="东门", at="2026-12-28T11:00:00", score=0.45, rid=3),
        _row(camera="", at="2026-12-29T18:00:00", score=0.90, rid=4),
    ]
    report = ph.build_health_report(rows, now="2026-12-29T19:00:00")
    by_cam = {c["camera"]: c for c in report["cameras"]}
    east = by_cam["东门"]
    assert east["status"] == "critical"
    assert east["silence_hours"] > 24
    assert [i["reason"] for i in east["issues"]] == [
        "camera_silence", "low_recognition_quality"]
    assert east["low_score_rate"] == pytest.approx(2 / 3, abs=0.001)
    assert by_cam[ph.CAMERA_UNKNOWN]["status"] == "warning"

    alerts = ph.health_to_alerts(report)
    assert [a.severity for a in alerts] == ["critical", "warning", "warning"]
    assert "卡口长时间无抓拍" in alerts[0].message
    assert "东门" in alerts[0].message
    assert an.filter_alerts(alerts, "critical") == [alerts[0]]


def test_low_score_rate_requires_min_passages():
    rows = [_row(at="2026-12-29T18:00:00", score=0.30, rid=1),
            _row(at="2026-12-29T18:10:00", score=0.93, rid=2)]
    report = ph.build_health_report(rows, now="2026-12-29T19:00:00")
    assert report["cameras"][0]["low_score_rate"] == 0.5
    assert report["cameras"][0]["status"] == "ok"  # 样本 2 < min_passages=3
    stricter = ph.build_health_report(rows, now="2026-12-29T19:00:00", min_passages=2)
    assert stricter["cameras"][0]["status"] == "warning"


def test_empty_ledger():
    report = ph.build_health_report([])
    assert report["cameras"] == []
    assert report["summary"]["total_cameras"] == 0


# ---------- CLI ----------

def test_cli_plate_health_dry_run_and_webhook(practice_dir, tmp_path):
    db = tmp_path / "health.db"
    store = bc.PassageStore(db)
    store.upsert_many([
        bc.PlatePassage("苏CLL866", "苏C·LL866", 0.93, 0.99, camera="东门",
                        image_path="1.jpg", passed_at="2026-12-28T09:00:00"),
        bc.PlatePassage("黑E99999", "黑E99999", 0.92, 0.99, camera="西门",
                        image_path="2.jpg", passed_at="2026-12-29T18:00:00"),
    ])

    def run(*args):
        return subprocess.run(
            [sys.executable, str(practice_dir / "bookctl.py"), "--db", str(db), *args],
            cwd=practice_dir, capture_output=True, text=True, encoding="utf-8", timeout=20,
        )

    r = run("plate-health", "--now", "2026-12-29T19:00:00", "--dry-run")
    assert r.returncode == 0, r.stderr
    assert "status=critical" in r.stdout and "卡口总数: 2" in r.stdout
    assert "通道: dry-run=1" in r.stdout

    r = run("plate-health", "--now", "2026-12-29T19:00:00", "--dry-run",
            "--format", "json", "--min-severity", "warning")
    assert r.returncode == 0
    data = json.loads(r.stdout)
    assert data["health"]["summary"]["critical"] == 1
    assert data["dispatch"]["total"] == 1
    assert data["alerts"][0]["reason"] == "camera_silence"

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
        url = f"http://127.0.0.1:{server.server_address[1]}/health"
        r = run("plate-health", "--now", "2026-12-29T19:00:00",
                "--webhook", url, "--min-severity", "critical")
        assert r.returncode == 0, r.stderr
        assert "通道: webhook=1" in r.stdout
        assert received[0]["subject"] == "卡口设备健康告警" and received[0]["count"] == 1
        assert received[0]["alerts"][0]["from_camera"] == "东门"
    finally:
        server.shutdown()
        server.server_close()
        th.join(timeout=3)


@pytest.mark.skipif(
    not (bc.Path(__file__).parent.parent / "models" / "license_plate_detection_lpd_yunet_2023mar.onnx").exists()
    or not (bc.Path(__file__).parent.parent.parent / "Day21" / "car" / "img" / "0.jpg").is_file(),
    reason="本地未下载 ONNX 模型或缺少 Day21 真机素材",
)
def test_real_ocr_health_report(practice_dir, tmp_path):
    import plate_ledger as ledger
    src = (practice_dir.parent / "Day21" / "car" / "img" / "0.jpg").read_bytes()
    p = tmp_path / "gate.jpg"
    p.write_bytes(src)
    store = bc.PassageStore(tmp_path / "real_health.db")
    ledger.record_paths([p], store, camera="东门", now="2026-12-29T10:00:00")
    report = ph.build_health_report(store.list_passages(), now="2026-12-29T10:05:00")
    assert report["cameras"][0]["camera"] == "东门"
    assert report["cameras"][0]["avg_rec_score"] > 0.9
    assert report["cameras"][0]["status"] == "ok"
