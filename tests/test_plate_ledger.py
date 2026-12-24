"""第 12 周：车牌通行台账的离线单测 + 真机 OCR 集成（模型缺失时自动跳过）。"""
import json
import subprocess
import sys
from datetime import datetime

import pytest

import bookctl as bc
import plate_ledger as ledger


@pytest.fixture
def ledger_store(tmp_path):
    return bc.PassageStore(tmp_path / "ledger.db")


def _passage(plate="苏C·LL866", camera="东门", image="0.jpg",
             rec=0.93, det=0.99, at="2026-12-24T10:00:00"):
    return bc.PlatePassage(
        plate_no=bc.normalize_plate(plate),
        plate_display=plate,
        rec_score=rec,
        det_score=det,
        camera=camera,
        image_path=image,
        passed_at=at,
    )


@pytest.mark.parametrize("raw,expected", [
    ("苏C·LL866", "苏CLL866"),
    ("苏C-LL866", "苏CLL866"),
    (" 苏C LL866 ", "苏CLL866"),
    ("黑Ｅ９９９９９", "黑E99999"),
    ("苏a•2396v", "苏A2396V"),
    ("", ""),
    (None, ""),
])
def test_normalize_plate(raw, expected):
    assert ledger.normalize_plate(raw) == expected
    assert bc.normalize_plate(raw) == expected


def test_sqlite_upsert_is_idempotent_but_allows_multiple_passages(ledger_store):
    p = _passage()
    assert ledger_store.upsert_many([p]) == 1
    assert ledger_store.upsert_many([p]) == 1
    assert ledger_store.stats()["total"] == 1
    # 同一车牌换卡口是另一条通行，不被去重
    assert ledger_store.upsert_many([_passage(camera="西门", at="2026-12-24T10:05:00")]) == 1
    assert ledger_store.stats()["total"] == 2
    assert ledger_store.stats()["unique_plates"] == 1
    assert ledger_store.stats()["by_camera"] == {"东门": 1, "西门": 1}
    # 同幂等键再次入库会更新分数，不新增行
    assert ledger_store.upsert_many([_passage(rec=0.95)]) == 1
    assert ledger_store.stats()["total"] == 2
    rows = ledger_store.list_passages(camera="东门")
    assert rows[0]["rec_score"] == pytest.approx(0.95)


def test_sqlite_filters_and_order_whitelist(ledger_store):
    ledger_store.upsert_many([
        _passage("苏A-2396V", camera="东门", image="4.jpg", at="2026-12-24T09:00:00"),
        _passage("苏C·LL866", camera="东门", image="0.jpg", at="2026-12-24T11:00:00"),
        _passage("黑E99999", camera="西门", image="3.jpg", at="2026-12-24T10:00:00"),
    ])
    assert len(ledger_store.list_passages(plate="苏C·LL866")) == 1  # 带分隔符也能查
    assert len(ledger_store.list_passages(camera="东门")) == 2
    assert [r["plate_no"] for r in ledger_store.list_passages(order="newest")] == [
        "苏CLL866", "黑E99999", "苏A2396V"]
    assert [r["plate_no"] for r in ledger_store.list_passages(order="oldest")] == [
        "苏A2396V", "黑E99999", "苏CLL866"]
    assert [r["plate_no"] for r in ledger_store.list_passages(order="plate")] == [
        "苏A2396V", "苏CLL866", "黑E99999"]  # 按 Unicode 码点：苏 < 黑
    assert len(ledger_store.list_passages(order="passed_at DESC; DROP TABLE plate_passages")) == 3
    assert len(ledger_store.list_passages(limit=2)) == 2
    ledger_store.clear()
    assert ledger_store.stats()["total"] == 0


def test_open_passage_store_follows_backend_env(tmp_path, monkeypatch):
    monkeypatch.delenv("BOOKCTL_DB_BACKEND", raising=False)
    assert isinstance(bc.open_passage_store("sqlite", tmp_path / "a.db"), bc.PassageStore)
    monkeypatch.setenv("BOOKCTL_DB_BACKEND", "sqlite")
    assert isinstance(bc.open_passage_store(db=tmp_path / "b.db"), bc.PassageStore)
    with pytest.raises(ValueError, match="未知后端"):
        bc.open_passage_store("oracle")


class _FakeCursor:
    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=None):
        self.conn.calls.append(("execute", sql, params))
        self.conn.last_sql = sql

    def executemany(self, sql, params):
        self.conn.calls.append(("executemany", sql, params))
        self.conn.last_sql = sql

    def fetchall(self):
        return []

    def fetchone(self):
        return {"total": 0, "plates": 0, "avg_rec": None, "last": None}

    def close(self):
        pass


class _FakeConn:
    def __init__(self):
        self.calls = []
        self.last_sql = ""

    def cursor(self, cursorclass=None):
        return _FakeCursor(self)

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


class _FakePool:
    def __init__(self, error=None):
        self.conn = _FakeConn()
        self.error = error

    def connection(self):
        if self.error is not None:
            raise self.error
        return self.conn


def test_mysql_passage_store_dialect_and_permissions(monkeypatch):
    monkeypatch.setenv("BOOKCTL_MYSQL_SKIP_DDL", "1")
    pool = _FakePool()
    store = bc.MysqlPassageStore(pool=pool)
    store.upsert_many([_passage()])
    sql = pool.conn.calls[-1][1]
    assert "ON DUPLICATE KEY UPDATE" in sql
    assert "%(plate_no)s" in sql
    store.list_passages(plate="苏C", camera="东门", order="plate", limit=10)
    sql = pool.conn.calls[-1][1]
    assert "ORDER BY plate_no ASC, id DESC LIMIT %(limit)s" in sql
    assert "%(plate)s" in sql and "%(camera)s" in sql

    # 无 CREATE 权限时给出明确指引
    monkeypatch.delenv("BOOKCTL_MYSQL_SKIP_DDL", raising=False)
    err = RuntimeError("1142 (42000): CREATE command denied")
    err.args = (1142, "CREATE command denied")
    with pytest.raises(RuntimeError, match="schema_mysql.sql"):
        bc.MysqlPassageStore(pool=_FakePool(error=err))


def test_capture_paths_with_fake_pipeline(tmp_path, monkeypatch):
    import cv2
    import numpy as np
    import plate_ocr_pipeline as pipeline_lib

    img = tmp_path / "gate.jpg"
    assert cv2.imencode(".jpg", np.full((48, 96, 3), 120, np.uint8))[1].tofile(str(img)) is None

    class FakePipeline:
        def run(self, bgr, min_text_score=0.0):
            assert bgr.shape == (48, 96, 3)
            return [
                pipeline_lib.PlateOcrResult("苏C·LL866", 0.93, 0.99, (0, 0, 1, 1), ()),
                pipeline_lib.PlateOcrResult("电", 0.07, 0.92, (0, 0, 1, 1), ()),
            ]

    monkeypatch.setattr(pipeline_lib, "PlateOcrPipeline", FakePipeline)
    records = ledger.capture_paths([img], camera="东门", min_text_score=0.3,
                                   now="2026-12-24T12:00:00")
    assert len(records) == 1
    assert records[0].plate_no == "苏CLL866"
    assert records[0].plate_display == "苏C·LL866"
    assert records[0].camera == "东门"
    assert records[0].passed_at == "2026-12-24T12:00:00"
    assert records[0].image_path == str(img)

    store = bc.PassageStore(tmp_path / "ledger.db")
    assert ledger.record_paths([img], store, camera="东门", min_text_score=0.3,
                               now="2026-12-24T12:00:00") == records
    assert store.stats()["total"] == 1


def test_iter_images_expands_directory_and_rejects_missing(tmp_path):
    for name in ("a.jpg", "b.PNG", "notes.txt"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    found = ledger.iter_images([tmp_path])
    assert [p.name for p in found] == ["a.jpg", "b.PNG"]
    with pytest.raises(ValueError, match="路径不存在"):
        ledger.iter_images([tmp_path / "missing.jpg"])


def test_cli_ledger_queries_and_export(practice_dir, tmp_path):
    db = tmp_path / "cli.db"
    store = bc.PassageStore(db)
    store.upsert_many([_passage(at="2026-12-24T09:00:00"),
                       _passage("黑E99999", camera="西门", image="3.jpg",
                                at="2026-12-24T10:00:00")])

    def run(*args):
        return subprocess.run(
            [sys.executable, str(practice_dir / "bookctl.py"), "--db", str(db), *args],
            cwd=practice_dir, capture_output=True, text=True, timeout=20,
        )

    out = run("plate-list", "--plate", "苏C·LL866", "--order", "plate")
    assert out.returncode == 0 and "苏C·LL866" in out.stdout and "共 1 条" in out.stdout
    out = run("plate-stats")
    assert out.returncode == 0 and "通行总数: 2" in out.stdout and "不同车牌: 2" in out.stdout
    out = run("plate-export", "--format", "json")
    assert out.returncode == 0
    assert len(json.loads(out.stdout)) == 2
    csv_file = tmp_path / "passages.csv"
    out = run("plate-export", "--format", "csv", "--output", str(csv_file))
    assert out.returncode == 0 and "plate_no" in csv_file.read_text(encoding="utf-8")
    out = run("plate-capture")
    assert out.returncode == 1 and "--image 或 --dir" in out.stderr


@pytest.mark.skipif(
    not (bc.Path(__file__).parent.parent / "models" / "license_plate_detection_lpd_yunet_2023mar.onnx").exists()
    or not (bc.Path(__file__).parent.parent.parent / "Day21" / "car" / "img").is_dir(),
    reason="本地未下载 ONNX 模型或缺少 Day21 真机素材",
)
def test_real_ocr_capture_and_idempotency(practice_dir, tmp_path):
    """模型存在时真机跑 OCR → 入库 → 查询 → 幂等复核。"""
    db = tmp_path / "real.db"
    car_dir = practice_dir.parent / "Day21" / "car" / "img"
    assert bc.main(["--db", str(db), "--log-level", "ERROR", "plate-capture",
                    "--dir", str(car_dir), "--camera", "东门"]) == 0
    store = bc.PassageStore(db)
    assert store.stats()["total"] == 4  # 4.jpg 的噪声框被 min_text_score=0.3 过滤
    assert store.stats()["unique_plates"] == 4
    # 重复识别同一目录不重复记账
    assert bc.main(["--db", str(db), "--log-level", "ERROR", "plate-capture",
                    "--dir", str(car_dir), "--camera", "东门"]) == 0
    assert store.stats()["total"] == 4
    assert len(store.list_passages(plate="苏C·LL866")) == 1
    assert len(store.list_passages(plate="鲁A88888")) == 1


# ---------- 第 12 周续：定时巡检（PlateWatcher + Scheduler） ----------

def _write_fake_image(path, value, size=(32, 48)):
    import cv2
    import numpy as np
    h, w = size
    data = cv2.imencode(".jpg", np.full((h, w, 3), value, np.uint8))[1]
    assert data.tofile(str(path)) is None


class _FakeOcrPipeline:
    """离线假识别器：统计真正调用了多少次 OCR，验证增量巡检不重复推理。"""

    def __init__(self, text="苏C·LL866", score=0.93):
        self.calls = []
        self.text = text
        self.score = score

    def run(self, bgr, min_text_score=0.0):
        import plate_ocr_pipeline as pipeline_lib
        self.calls.append(tuple(bgr.shape))
        if not self.text:
            return []
        return [pipeline_lib.PlateOcrResult(self.text, self.score, 0.99, (0, 0, 1, 1), ())]


def test_plate_watcher_incremental_and_state_persistence(tmp_path):
    shots = tmp_path / "shots"
    shots.mkdir()
    a, b, c = shots / "a.jpg", shots / "b.jpg", shots / "c.jpg"
    _write_fake_image(a, 100)
    _write_fake_image(b, 120)
    state = tmp_path / "watcher.json"
    pipeline = _FakeOcrPipeline()
    watcher = ledger.PlateWatcher(camera="东门", pipeline=pipeline, state_path=state)
    store = bc.PassageStore(tmp_path / "ledger.db")

    assert len(watcher.scan([shots], store)) == 2
    assert store.stats()["total"] == 2
    assert len(watcher.scan([shots], store)) == 0     # 无新图，不再跑 ONNX
    assert len(pipeline.calls) == 2

    _write_fake_image(c, 140)
    assert len(watcher.scan([shots], store)) == 1     # 只识别新增的 c.jpg
    assert len(pipeline.calls) == 3
    _write_fake_image(a, 180, size=(40, 60))          # 文件内容变化 -> 重新识别
    assert len(watcher.scan([shots], store)) == 1
    assert len(pipeline.calls) == 4
    assert store.stats()["total"] == 3                # 同幂等键更新，不重复记账

    reloaded = ledger.PlateWatcher(camera="东门", state_path=state)
    assert reloaded.pending([shots]) == []            # 状态落盘后重启不重扫
    state.write_text("{broken", encoding="utf-8")
    assert ledger.PlateWatcher(state_path=state).seen == {}  # 损坏状态安全降级


def test_plate_watcher_marks_empty_recognition_as_seen(tmp_path):
    shots = tmp_path / "shots"
    shots.mkdir()
    _write_fake_image(shots / "empty.jpg", 100)
    pipeline = _FakeOcrPipeline(text="")
    watcher = ledger.PlateWatcher(pipeline=pipeline)
    store = bc.PassageStore(tmp_path / "ledger.db")
    assert watcher.scan([shots], store) == []
    assert watcher.scan([shots], store) == []
    assert len(pipeline.calls) == 1                   # 空图不反复消耗推理


def test_make_plate_watch_job_with_scheduler(tmp_path):
    import bookctl_scheduler as sched
    shots = tmp_path / "shots"
    shots.mkdir()
    _write_fake_image(shots / "1.jpg", 100)
    _write_fake_image(shots / "2.jpg", 120)
    store = bc.PassageStore(tmp_path / "ledger.db")
    watcher = ledger.PlateWatcher(camera="北门", pipeline=_FakeOcrPipeline())
    job = sched.make_plate_watch_job(str(shots), store=store, watcher=watcher)

    clock = datetime(2026, 12, 24, 10, 0, 0)
    s = sched.Scheduler(clock=lambda: clock)
    s.add_job("plate-watch", sched.IntervalTrigger(5), job)
    clock = datetime(2026, 12, 24, 10, 0, 5)
    first = s.run_pending()
    assert len(first) == 1 and first[0].ok and first[0].books == 2

    clock = datetime(2026, 12, 24, 10, 0, 10)
    assert s.run_pending()[0].books == 0
    _write_fake_image(shots / "3.jpg", 140)
    clock = datetime(2026, 12, 24, 10, 0, 15)
    assert s.run_pending()[0].books == 1
    assert store.stats()["total"] == 3
    assert store.stats()["by_camera"] == {"北门": 3}


def test_cli_watch_dir_rejects_offline(practice_dir):
    proc = subprocess.run(
        [sys.executable, str(practice_dir / "bookctl_scheduler.py"),
         "--every", "1", "--watch-dir", "shots", "--offline"],
        cwd=practice_dir, capture_output=True, text=True, timeout=15,
    )
    assert proc.returncode == 1
    assert "--offline 与 --watch-dir" in proc.stderr


_REAL_WATCH_READY = (
    (bc.Path(__file__).parent.parent / "models" / "license_plate_detection_lpd_yunet_2023mar.onnx").exists()
    and (bc.Path(__file__).parent.parent.parent / "Day21" / "car" / "img").is_dir()
)


@pytest.mark.skipif(not _REAL_WATCH_READY, reason="本地未下载 ONNX 模型或缺少 Day21 真机素材")
def test_cli_watch_dir_end_to_end(practice_dir, tmp_path):
    car_dir = practice_dir.parent / "Day21" / "car" / "img"
    db, state = tmp_path / "watch.db", tmp_path / "watcher.json"
    proc = subprocess.run(
        [sys.executable, str(practice_dir / "bookctl_scheduler.py"),
         "--every", "0.05", "--watch-dir", str(car_dir), "--camera", "东门",
         "--db", str(db), "--watch-state", str(state), "--max-runs", "2",
         "--log-level", "ERROR"],
        cwd=practice_dir, capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert bc.PassageStore(db).stats()["total"] == 4
    assert len(json.loads(state.read_text(encoding="utf-8"))) == 5
