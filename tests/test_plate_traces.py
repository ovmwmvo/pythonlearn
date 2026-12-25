"""第 14 周：多卡口轨迹追踪（同车牌跨卡口串联）与 CLI 端到端。"""
import json
import subprocess
import sys

import pytest

import bookctl as bc
import plate_ledger as ledger


def _row(plate="苏CLL866", display="苏C·LL866", at="2026-12-25T09:00:00",
         camera="东门", direction="", rid=1, image="a.jpg"):
    return {
        "id": rid, "plate_no": plate, "plate_display": display,
        "rec_score": 0.93, "det_score": 0.99, "camera": camera,
        "image_path": image, "passed_at": at, "source": "ocr",
        "direction": direction,
    }


# ---------- 纯函数 ----------

def test_build_traces_links_cameras_in_time_order():
    rows = [
        _row(at="2026-12-25T11:30:00", camera="北门", direction="in", rid=4),
        _row(at="2026-12-25T09:00:00", camera="东门", direction="in", rid=1),
        _row(at="2026-12-25T09:10:00", camera="西门", direction="out", rid=2),
        _row(at="2026-12-25T09:10:00", camera="西门", direction="out", rid=3),  # 同卡口重复
    ]
    traces = bc.build_traces(rows)
    assert len(traces) == 1
    t = traces[0]
    assert t.plate_no == "苏CLL866" and t.visited_cameras == 3
    assert t.cameras == ["东门", "西门", "北门"]
    assert [n.id for n in t.nodes] == [1, 2, 3, 4]
    assert [n.gap_sec for n in t.nodes] == [None, 600.0, 0.0, 8400.0]
    assert t.nodes[3].from_camera == "西门"
    assert t.span_sec == 9000.0
    assert t.first_at == "2026-12-25T09:00:00" and t.last_at == "2026-12-25T11:30:00"


def test_camera_filter_keeps_full_trace_without_truncation():
    rows = [
        _row(at="09:00:00", camera="东门", rid=1),
        _row(at="10:00:00", camera="西门", rid=2),
        _row(at="11:00:00", camera="北门", rid=3),
        _row(plate="黑E99999", display="黑E99999", at="09:30:00", camera="南门", rid=4),
    ]
    traces = bc.build_traces(rows, camera="西门")
    assert len(traces) == 1
    assert traces[0].plate_no == "苏CLL866"
    assert traces[0].cameras == ["东门", "西门", "北门"]  # 西门口径只筛选轨迹，不裁节点
    assert len(traces[0].nodes) == 3
    assert bc.build_traces(rows, camera="不存在") == []


def test_min_cameras_and_report_summary():
    rows = [
        _row(at="09:00:00", camera="东门", rid=1),
        _row(at="10:00:00", camera="西门", rid=2),
        _row(plate="黑E99999", display="黑E99999", at="09:30:00", camera="南门", rid=3),
    ]
    report = bc.build_trace_report(rows)
    assert report["summary"]["total_traces"] == 2
    assert report["summary"]["cross_camera"] == 1
    assert report["summary"]["avg_cameras"] == 1.5
    assert report["summary"]["max_cameras"] == 2
    assert report["summary"]["by_camera"] == {"东门": 1, "西门": 1, "南门": 1}
    only_cross = bc.build_trace_report(rows, min_cameras=2)
    assert only_cross["summary"]["total_traces"] == 1
    assert only_cross["traces"][0]["plate_no"] == "苏CLL866"


def test_bad_timestamps_do_not_crash():
    rows = [
        _row(at="not-a-time", camera="东门", rid=1),
        _row(at="2026-12-25T10:00:00", camera="西门", rid=2),
    ]
    traces = bc.build_traces(rows)
    assert len(traces) == 1
    assert traces[0].nodes[0].gap_sec is None
    assert traces[0].nodes[1].gap_sec is None
    assert traces[0].span_sec is None


# ---------- 双后端 ----------

def test_sqlite_trace_report(tmp_path):
    store = bc.PassageStore(tmp_path / "traces.db")
    store.upsert_many([
        bc.PlatePassage("苏CLL866", "苏C·LL866", 0.93, 0.99, camera="东门",
                        image_path="1.jpg", passed_at="2026-12-25T09:00:00", direction="in"),
        bc.PlatePassage("苏CLL866", "苏C·LL866", 0.93, 0.99, camera="西门",
                        image_path="2.jpg", passed_at="2026-12-25T10:00:00", direction="out"),
        bc.PlatePassage("黑E99999", "黑E99999", 0.92, 0.99, camera="北门",
                        image_path="3.jpg", passed_at="2026-12-25T09:30:00"),
    ])
    report = store.trace_report(plate="苏C")
    assert report["summary"]["total_traces"] == 1
    assert report["traces"][0]["cameras"] == ["东门", "西门"]
    assert report["traces"][0]["nodes"][1]["gap_sec"] == 3600.0
    assert store.trace_report(min_cameras=2)["summary"]["total_traces"] == 1


def test_mysql_trace_report_same_signature(monkeypatch):
    monkeypatch.setenv("BOOKCTL_MYSQL_SKIP_DDL", "1")
    rows = [
        _row(at="2026-12-25T09:00:00", camera="东门", rid=1),
        _row(at="2026-12-25T10:00:00", camera="西门", rid=2),
    ]

    class Cur:
        def __init__(self, conn):
            self.conn = conn

        def execute(self, sql, params=None):
            self.conn.sqls.append(sql)

        def fetchall(self):
            return rows

        def close(self):
            pass

    class Conn:
        def __init__(self):
            self.sqls = []

        def cursor(self, cursorclass=None):
            return Cur(self)

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    class Pool:
        def __init__(self):
            self.conn = Conn()

        def connection(self):
            return self.conn

    pool = Pool()
    report = bc.MysqlPassageStore(pool=pool).trace_report(plate="苏C", min_cameras=2)
    assert "ORDER BY passed_at ASC, id ASC" in pool.conn.sqls[-1]
    assert "%(plate)s" in pool.conn.sqls[-1]
    assert report["summary"]["cross_camera"] == 1
    assert report["traces"][0]["nodes"][1]["gap_sec"] == 3600.0


# ---------- CLI ----------

def test_cli_plate_trace_table_and_json(practice_dir, tmp_path):
    db = tmp_path / "trace_cli.db"
    store = bc.PassageStore(db)
    store.upsert_many([
        bc.PlatePassage("苏CLL866", "苏C·LL866", 0.93, 0.99, camera="东门",
                        image_path="1.jpg", passed_at="2026-12-25T09:00:00", direction="in"),
        bc.PlatePassage("苏CLL866", "苏C·LL866", 0.93, 0.99, camera="西门",
                        image_path="2.jpg", passed_at="2026-12-25T10:00:00", direction="out"),
        bc.PlatePassage("苏CLL866", "苏C·LL866", 0.93, 0.99, camera="北门",
                        image_path="3.jpg", passed_at="2026-12-25T11:00:00", direction="in"),
        bc.PlatePassage("黑E99999", "黑E99999", 0.92, 0.99, camera="南门",
                        image_path="4.jpg", passed_at="2026-12-25T09:30:00"),
    ])

    def run(*args):
        return subprocess.run(
            [sys.executable, str(practice_dir / "bookctl.py"), "--db", str(db), *args],
            cwd=practice_dir, capture_output=True, text=True, encoding="utf-8", timeout=20,
        )

    r = run("plate-trace", "--min-cameras", "2", "--camera", "西门")
    assert r.returncode == 0, r.stderr
    assert "路线: 东门 -> 西门 -> 北门" in r.stdout
    assert "经过 3 个卡口" in r.stdout
    assert "轨迹总数: 1" in r.stdout

    r = run("plate-trace", "--plate", "苏C·LL866", "--format", "json")
    assert r.returncode == 0
    data = json.loads(r.stdout)
    assert data["traces"][0]["visited_cameras"] == 3
    assert [n["gap_sec"] for n in data["traces"][0]["nodes"]] == [None, 3600.0, 3600.0]

    out = tmp_path / "traces.json"
    r = run("plate-trace", "--min-cameras", "3", "--output", str(out))
    assert r.returncode == 0
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["summary"]["total_traces"] == 1


# ---------- 真机 OCR → 三卡口轨迹 ----------

@pytest.mark.skipif(
    not (bc.Path(__file__).parent.parent / "models" / "license_plate_detection_lpd_yunet_2023mar.onnx").exists()
    or not (bc.Path(__file__).parent.parent.parent / "Day21" / "car" / "img" / "0.jpg").is_file(),
    reason="本地未下载 ONNX 模型或缺少 Day21 真机素材",
)
def test_real_ocr_three_camera_trace(practice_dir, tmp_path):
    src = (practice_dir.parent / "Day21" / "car" / "img" / "0.jpg").read_bytes()
    shots = {}
    for label, cam, direction, at in [
        ("a", "东门", "in", "2026-12-25T09:00:00"),
        ("b", "西门", "out", "2026-12-25T10:00:00"),
        ("c", "北门", "in", "2026-12-25T11:30:00"),
    ]:
        p = tmp_path / f"{label}.jpg"
        p.write_bytes(src)
        shots[label] = (p, cam, direction, at)

    store = bc.PassageStore(tmp_path / "real_trace.db")
    for p, cam, direction, at in shots.values():
        ledger.record_paths([p], store, camera=cam, direction=direction, now=at)

    report = store.trace_report(min_cameras=2)
    assert report["summary"]["cross_camera"] == 1
    t = report["traces"][0]
    assert t["plate_no"] == "苏CLL866"
    assert t["cameras"] == ["东门", "西门", "北门"]
    assert [n["gap_sec"] for n in t["nodes"]] == [None, 3600.0, 5400.0]
