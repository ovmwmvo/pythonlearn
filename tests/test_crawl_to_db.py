"""第 8 课：Day04 离线版「读取 → 解析 → 入库 → 查回」四步闭环。"""
import sqlite3

import crawl_to_db as c


def test_parse_chapters():
    chapters = c.parse_chapters(c.get_html("index.html"))
    assert len(chapters) == 3
    assert chapters[0] == ("ch1.html", "第一章 秦羽")
    assert chapters[-1][1] == "第三章 流星泪"


def test_get_content_replaces_nbsp():
    content = c.get_content("ch1.html")
    assert "\xa0" * 4 not in content          # &nbsp;×4 已转成换行
    assert "\n" in content
    assert content == content.strip()         # 首尾空白已去掉


def test_main_writes_sqlite_without_touching_repo_db(tmp_path, monkeypatch):
    db = tmp_path / "novel.db"                # 隔离运行产物，不写 practice/novel.db
    monkeypatch.setattr(c, "DB_FILE", db)
    monkeypatch.delenv("MALL_DB_PASSWORD", raising=False)

    c.main()

    conn = sqlite3.connect(db)
    rows = conn.execute("SELECT id, title, content FROM novel ORDER BY id").fetchall()
    conn.close()
    assert len(rows) == 3
    assert [r[1] for r in rows] == ["第一章 秦羽", "第二章 先天", "第三章 流星泪"]
    assert all(r[2].strip() for r in rows)

    # 可重复运行：再调一次不应出现重复行
    c.main()
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT COUNT(*) FROM novel").fetchone()[0] == 3
    conn.close()
