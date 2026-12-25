"""第 13 周：出入场配对统计、旧库 direction 列迁移与 CLI 端到端。"""
import json
import sqlite3
import subprocess
import sys

import pytest

import bookctl as bc
import plate_ledger as ledger


def _write_fake_image(path, value):
    import cv2
    import numpy as np
    data = cv2.imencode(".jpg", np.full((32, 48, 3), value, np.uint8))[1]
    assert data.tofile(str(path)) is None


class _FakeOcrPipeline:
    def __init__(self):
        self.calls = 0

    def run(self, bgr, min_text_score=0.0):
        import plate_ocr_pipeline as pipeline_lib
        self.calls += 1
        return [pipeline_lib.PlateOcrResult("苏C·LL866", 0.93, 0.99, (0, 0, 1, 1), ())]


def _row(plate="苏CLL866", display="苏C·LL866", at="2026-12-24T09:00:00",
         camera="东门", direction="", rid=1, image="a.jpg"):
    return {
        "id": rid, "plate_no": plate, "plate_display": display,
        "rec_score": 0.93, "det_score": 0.99, "camera": camera,
        "image_path": image, "passed_at": at, "source": "ocr",
        "direction": direction,
    }


# ---------- 配对算法（纯函数） ----------

def test_pair_passages_auto_alternating():
    rows = [
        _row(at="2026-12-24T09:00:00", rid=1),
        _row(at="2026-12-24T10:00:00", rid=2),
        _row(at="2026-12-24T14:00:00", rid=3),
        _row(at="2026-12-24T14:30:00", rid=4),
    ]
    pairs, unmatched = bc.pair_passages(rows)
    assert unmatched == []
    assert [(p.entry_id, p.exit_id, p.duration_sec) for p in pairs] == [
        (1, 2, 3600.0), (3, 4, 1800.0)]


def test_pair_passages_explicit_direction_overrides_alternation():
    rows = [
        _row(at="2026-12-24T09:00:00", direction="in", rid=1),
        _row(at="2026-12-24T09:10:00", direction="in", rid=2),
        _row(at="2026-12-24T10:00:00", direction="out", rid=3),
    ]
    pairs, unmatched = bc.pair_passages(rows)
    # 栈配对：rid=3 与最近的 in（rid=2）匹配，rid=1 仍在场
    assert [(p.entry_id, p.exit_id, p.duration_sec) for p in pairs] == [(2, 3, 3000.0)]
    assert [u["reason"] for u in unmatched] == ["still_inside"]
    assert unmatched[0]["id"] == 1


def test_pair_passages_unmatched_and_anomalies():
    rows = [
        _row(at="2026-12-24T07:00:00", direction="out", rid=1),           # 孤立出场
        _row(at="2026-12-24T08:00:00", direction="in", rid=2),
        _row(at="2026-12-24T09:00:00", direction="out", rid=3),           # 正常配对 3600s
        _row(at="2026-12-24T09:00:00Z", direction="in", rid=4),           # UTC 09:00
        _row(at="2026-12-24T10:00:00+08:00", direction="out", rid=5),     # UTC 02:00，时间倒挂
        _row(at="2026-12-24T11:00:00 XYZ", direction="in", rid=6),        # 非法时间
        _row(at="2026-12-24T11:30:00", direction="out", rid=7),
        _row(at="2026-12-24T12:00:00", direction="in", rid=8),            # 仍在场
    ]
    result = bc.build_pair_stats(rows)
    assert result["summary"]["completed"] == 1
    assert result["pairs"][0]["duration_sec"] == 3600.0
    assert result["summary"]["still_inside"] == 1
    assert result["summary"]["orphan_exit"] == 1
    assert result["summary"]["anomalies"] == 2
    assert {u["reason"] for u in result["unmatched"]} == {
        "still_inside", "orphan_exit", "time_reversed", "bad_timestamp"}


def test_build_pair_stats_summary():
    rows = [
        _row(plate="苏CLL866", at="2026-12-24T09:00:00", rid=1),
        _row(plate="苏CLL866", at="2026-12-24T10:00:00", rid=2),
        _row(plate="黑E99999", display="黑E99999", at="2026-12-24T11:00:00", rid=3),
        _row(plate="黑E99999", display="黑E99999", at="2026-12-24T11:30:00", rid=4),
        _row(plate="鲁A88888", display="鲁A88888", at="2026-12-24T12:00:00", rid=5),
    ]
    s = bc.build_pair_stats(rows)["summary"]
    assert s["completed"] == 2
    assert s["still_inside"] == 1
    assert s["avg_duration_sec"] == 2700.0      # (3600 + 1800) / 2
    assert s["max_duration_sec"] == 3600.0
    assert s["by_plate"] == {"苏CLL866": 1, "黑E99999": 1}


# ---------- 持久化与旧库迁移 ----------

def test_sqlite_upgrades_legacy_table_without_direction(tmp_path):
    db = tmp_path / "legacy.db"
    conn = sqlite3.connect(db)
    conn.execute("""
        CREATE TABLE plate_passages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plate_no TEXT NOT NULL, plate_display TEXT NOT NULL,
            rec_score REAL NOT NULL, det_score REAL NOT NULL,
            camera TEXT NOT NULL DEFAULT '', image_path TEXT NOT NULL DEFAULT '',
            passed_at TEXT NOT NULL, source TEXT NOT NULL DEFAULT 'ocr',
            UNIQUE(plate_no, camera, image_path)
        )
    """)
    conn.execute("""
        INSERT INTO plate_passages
            (plate_no, plate_display, rec_score, det_score, camera, image_path, passed_at, source)
        VALUES ('苏CLL866', '苏C·LL866', 0.93, 0.99, '东门', 'old.jpg',
                '2026-12-24T09:00:00', 'ocr')
    """)
    conn.commit()
    conn.close()

    store = bc.PassageStore(db)  # 自动补列，历史记录不丢
    rows = store.list_passages()
    assert len(rows) == 1 and rows[0]["direction"] == ""
    assert store.pair_stats()["summary"]["still_inside"] == 1
    store.upsert_many([bc.PlatePassage("苏CLL866", "苏C·LL866", 0.93, 0.99,
                                       camera="东门", image_path="out.jpg",
                                       passed_at="2026-12-24T10:00:00", direction="out")])
    pairs = store.pair_stats()["pairs"]
    assert len(pairs) == 1 and pairs[0]["duration_sec"] == 3600.0


def test_mysql_passage_store_direction_dialect(monkeypatch):
    monkeypatch.setenv("BOOKCTL_MYSQL_SKIP_DDL", "1")

    class Cur:
        def __init__(self, conn):
            self.conn = conn

        def execute(self, sql, params=None):
            self.conn.sqls.append(sql)

        def executemany(self, sql, params):
            self.conn.sqls.append(sql)

        def fetchall(self):
            return []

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
    store = bc.MysqlPassageStore(pool=pool)
    store.upsert_many([bc.PlatePassage("苏CLL866", "苏C·LL866", 0.93, 0.99,
                                       direction="in")])
    assert "%(direction)s" in pool.conn.sqls[-1]
    assert "direction=VALUES(direction)" in pool.conn.sqls[-1]
    store.list_passages(direction="in")
    assert "direction = %(direction)s" in pool.conn.sqls[-1]
    store.pair_stats(direction="in")
    assert "ORDER BY passed_at ASC, id ASC" in pool.conn.sqls[-1]


def test_mysql_passage_store_adds_missing_direction_column(monkeypatch):
    monkeypatch.delenv("BOOKCTL_MYSQL_SKIP_DDL", raising=False)

    class Cur:
        def __init__(self, conn):
            self.conn = conn

        def execute(self, sql, params=None):
            self.conn.sqls.append(sql)

        def fetchall(self):
            return []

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
    bc.MysqlPassageStore(pool=pool)
    assert any("ALTER TABLE plate_passages ADD COLUMN direction" in s
               for s in pool.conn.sqls)


def test_record_paths_propagates_direction(tmp_path, monkeypatch):
    import plate_ocr_pipeline as pipeline_lib
    img = tmp_path / "gate.jpg"
    _write_fake_image(img, 100)
    monkeypatch.setattr(pipeline_lib, "PlateOcrPipeline",
                        lambda: _FakeOcrPipeline())
    store = bc.PassageStore(tmp_path / "ledger.db")
    records = ledger.record_paths([img], store, camera="东门",
                                  direction="in", now="2026-12-24T09:00:00")
    assert len(records) == 1 and records[0].direction == "in"
    assert store.list_passages()[0]["direction"] == "in"


# ---------- CLI ----------

def test_cli_plate_pairs_journal_and_json(practice_dir, tmp_path):
    db = tmp_path / "cli_pairs.db"
    store = bc.PassageStore(db)
    store.upsert_many([
        bc.PlatePassage("苏CLL866", "苏C·LL866", 0.93, 0.99, camera="东门",
                        image_path="1.jpg", passed_at="2026-12-24T09:00:00", direction="in"),
        bc.PlatePassage("苏CLL866", "苏C·LL866", 0.93, 0.99, camera="东门",
                        image_path="2.jpg", passed_at="2026-12-24T11:00:00", direction="out"),
        bc.PlatePassage("黑E99999", "黑E99999", 0.92, 0.99, camera="西门",
                        image_path="3.jpg", passed_at="2026-12-24T12:00:00", direction="in"),
    ])

    def run(*args):
        return subprocess.run(
            [sys.executable, str(practice_dir / "bookctl.py"), "--db", str(db), *args],
            cwd=practice_dir, capture_output=True, text=True, encoding="utf-8", timeout=20,
        )

    r = run("plate-pairs")
    assert r.returncode == 0, r.stderr
    assert "完整通行: 1 对" in r.stdout and "停留  7200.0s" in r.stdout
    assert "当前在场: 黑E99999" in r.stdout

    r = run("plate-pairs", "--format", "json")
    assert r.returncode == 0
    data = json.loads(r.stdout)
    assert data["summary"]["completed"] == 1
    assert data["summary"]["still_inside"] == 1
    assert data["pairs"][0]["duration_sec"] == 7200.0

    out = tmp_path / "pairs.json"
    r = run("plate-pairs", "--plate", "苏C·LL866", "--camera", "东门",
            "--direction", "in", "--output", str(out))
    assert r.returncode == 0
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["summary"]["completed"] == 0   # 只剩一条 in 记录，未出场
    assert saved["summary"]["still_inside"] == 1

    r = run("plate-list", "--direction", "out")
    assert r.returncode == 0 and "共 1 条" in r.stdout


# ---------- 真机 OCR → 入库 → 出入场配对 ----------

@pytest.mark.skipif(
    not (bc.Path(__file__).parent.parent / "models" / "license_plate_detection_lpd_yunet_2023mar.onnx").exists()
    or not (bc.Path(__file__).parent.parent.parent / "Day21" / "car" / "img" / "0.jpg").is_file(),
    reason="本地未下载 ONNX 模型或缺少 Day21 真机素材",
)
def test_real_ocr_entry_exit_pair(practice_dir, tmp_path):
    src = practice_dir.parent / "Day21" / "car" / "img" / "0.jpg"
    entry, exit_ = tmp_path / "entry.jpg", tmp_path / "exit.jpg"
    entry.write_bytes(src.read_bytes())
    exit_.write_bytes(src.read_bytes())
    store = bc.PassageStore(tmp_path / "real_pairs.db")
    ledger.record_paths([entry], store, camera="东门", direction="in",
                        now="2026-12-24T09:00:00")
    ledger.record_paths([exit_], store, camera="东门", direction="out",
                        now="2026-12-24T10:30:00")
    result = store.pair_stats()
    assert result["summary"]["completed"] == 1
    assert result["summary"]["still_inside"] == 0
    assert result["pairs"][0]["plate_no"] == "苏CLL866"
    assert result["pairs"][0]["duration_sec"] == 5400.0
