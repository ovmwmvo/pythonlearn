"""第 15 周：轨迹时空一致性校验（距离/耗时 → 速度，识别瞬移与异常）。"""
import json
import subprocess
import sys

import pytest

import bookctl as bc
import plate_ledger as ledger


def _row(plate="苏CLL866", camera="东门", at="2026-12-25T09:00:00",
         direction="", rid=1, gap_sec=None, image="a.jpg"):
    return {
        "id": rid, "plate_no": plate, "plate_display": plate,
        "rec_score": 0.93, "det_score": 0.99, "camera": camera,
        "image_path": image, "passed_at": at, "source": "ocr",
        "direction": direction, "gap_sec": gap_sec,
    }


def _traces(rows):
    return bc.build_traces(rows)


# ---------- 距离计算 ----------

def test_haversine_km_known_distance():
    assert bc.haversine_km(0, 0, 0, 1) == pytest.approx(111.195, abs=0.02)
    assert bc.haversine_km(31.23, 121.47, 31.23, 121.47) == 0.0


def test_camera_map_prefers_exact_distance_and_falls_back_to_coords():
    cfg = {
        "distances": {"东门|西门": 3.5},
        "cameras": {"东门": [0.0, 0.0], "北门": [0.0, 1.0]},
    }
    cmap = bc.CameraMap(cfg, road_factor=1.3)
    assert cmap.distance("东门", "西门") == 3.5
    assert cmap.distance("西门", "东门") == 3.5          # 反向自动查询
    assert cmap.distance("东门", "北门") == pytest.approx(111.195 * 1.3, abs=0.5)
    assert cmap.distance("东门", "未知") is None


def test_camera_map_loads_json_file(practice_dir):
    cmap = bc.CameraMap(practice_dir / "camera_distances.json")
    assert cmap.distance("东门", "西门") == 3.5
    assert cmap.distance("北门", "南门") is not None      # 由经纬度估算


# ---------- 速度校验 ----------

def test_check_flags_teleport_normal_and_too_slow():
    cmap = bc.CameraMap({"distances": {"东门|西门": 3.5}})
    rows = [
        _row(at="2026-12-25T09:00:00", camera="东门", rid=1),
        _row(at="2026-12-25T09:00:30", camera="西门", rid=2),   # 3.5km/30s=420km/h → teleport
        _row(at="2026-12-25T09:05:00", camera="东门", rid=3),
        _row(at="2026-12-25T09:10:00", camera="西门", rid=4),   # 3.5km/300s=42km/h → 正常
        _row(at="2026-12-25T09:15:00", camera="东门", rid=5),
        _row(at="2026-12-25T15:15:00", camera="西门", rid=6),   # 3.5km/6h=0.58km/h → too_slow
    ]
    report = bc.build_trace_report(rows, camera_map=cmap)
    checks = report["checks"]
    assert checks["checked_segments"] == 5   # 3 组共 5 段跨卡口移动
    assert checks["by_reason"] == {"teleport": 1, "too_slow": 1}
    by_gap = {a["gap_sec"]: a for a in checks["anomalies"]}
    assert by_gap[30]["speed_kmh"] == 420.0
    assert by_gap[21600]["speed_kmh"] == 0.58


def test_check_handles_bad_interval_unknown_and_same_camera():
    cmap = bc.CameraMap({"distances": {"东门|西门": 3.5}})
    rows = [
        _row(at="2026-12-25T09:00:00", camera="东门", rid=1),
        _row(at="2026-12-25T09:00:00", camera="东门", rid=2),   # 同卡口重复，跳过
        _row(at="bad-time", camera="西门", rid=3),              # gap=None
        _row(at="2026-12-25T10:00:00", camera="南门", rid=4),   # 未配置距离
    ]
    checks = bc.check_trace_plausibility(_traces(rows), cmap)
    assert checks["checked_segments"] == 0
    assert checks["by_reason"] == {"bad_interval": 1, "unknown_segment": 1}


def test_check_threshold_can_be_overridden():
    cmap = bc.CameraMap({"distances": {"东门|西门": 3.5}})
    rows = [
        _row(at="2026-12-25T09:00:00", camera="东门", rid=1),
        _row(at="2026-12-25T09:00:30", camera="西门", rid=2),   # 420 km/h
    ]
    loose = bc.check_trace_plausibility(_traces(rows), cmap, max_speed_kmh=500)
    assert loose["anomalies"] == []
    strict = bc.check_trace_plausibility(_traces(rows), cmap, max_speed_kmh=100)
    assert strict["by_reason"] == {"teleport": 1}


def test_report_without_camera_map_has_no_checks():
    rows = [
        _row(at="2026-12-25T09:00:00", camera="东门", rid=1),
        _row(at="2026-12-25T09:00:30", camera="西门", rid=2),
    ]
    assert "checks" not in bc.build_trace_report(rows)


# ---------- CLI ----------

def test_cli_plate_trace_check_table_and_json(practice_dir, tmp_path):
    db = tmp_path / "check.db"
    store = bc.PassageStore(db)
    store.upsert_many([
        bc.PlatePassage("苏CLL866", "苏C·LL866", 0.93, 0.99, camera="东门",
                        image_path="1.jpg", passed_at="2026-12-25T09:00:00", direction="in"),
        bc.PlatePassage("苏CLL866", "苏C·LL866", 0.93, 0.99, camera="西门",
                        image_path="2.jpg", passed_at="2026-12-25T09:00:30", direction="out"),
    ])

    def run(*args):
        return subprocess.run(
            [sys.executable, str(practice_dir / "bookctl.py"), "--db", str(db), *args],
            cwd=practice_dir, capture_output=True, text=True, encoding="utf-8", timeout=20,
        )

    r = run("plate-trace", "--check")
    assert r.returncode == 0, r.stderr
    assert "[teleport]" in r.stdout and "420.0km/h" in r.stdout

    r = run("plate-trace", "--check", "--format", "json",
            "--max-speed", "500", "--output", str(tmp_path / "check.json"))
    assert r.returncode == 0
    data = json.loads((tmp_path / "check.json").read_text(encoding="utf-8"))
    assert data["checks"]["anomalies"] == []
    assert data["checks"]["max_speed_kmh"] == 500.0


def test_cli_check_without_distances_fails_cleanly(practice_dir, tmp_path,
                                                   monkeypatch, capsys):
    monkeypatch.setattr(bc, "__file__", str(tmp_path / "nonexistent.py"))
    assert bc.main(["--db", str(tmp_path / "e.db"), "plate-trace", "--check"]) == 1
    assert "--distances" in capsys.readouterr().err
    assert (practice_dir / "camera_distances.json").is_file()


# ---------- 真机 OCR + 时空校验 ----------

@pytest.mark.skipif(
    not (bc.Path(__file__).parent.parent / "models" / "license_plate_detection_lpd_yunet_2023mar.onnx").exists()
    or not (bc.Path(__file__).parent.parent.parent / "Day21" / "car" / "img" / "0.jpg").is_file(),
    reason="本地未下载 ONNX 模型或缺少 Day21 真机素材",
)
def test_real_ocr_teleport_detection(practice_dir, tmp_path):
    src = (practice_dir.parent / "Day21" / "car" / "img" / "0.jpg").read_bytes()
    store = bc.PassageStore(tmp_path / "real_check.db")
    for name, cam, direction, at in [
        ("a.jpg", "东门", "in", "2026-12-25T09:00:00"),
        ("b.jpg", "西门", "out", "2026-12-25T09:00:10"),
    ]:
        p = tmp_path / name
        p.write_bytes(src)
        ledger.record_paths([p], store, camera=cam, direction=direction, now=at)
    cmap = bc.CameraMap(practice_dir / "camera_distances.json")
    checks = store.trace_report(camera_map=cmap)["checks"]
    assert checks["checked_segments"] == 1
    assert checks["by_reason"] == {"teleport": 1}   # 3.5km / 10s = 1260 km/h
