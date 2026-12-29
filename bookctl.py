"""bookctl - 书籍采集与检索命令行工具（第 4 周综合练习）。

把前 12 课的知识点串成一件完整成品：

| 本课用到 | 来自哪一课 |
|---|---|
| argparse 子命令、配置集中 | 第 0/1 阶段 |
| requests + BeautifulSoup 解析 | 第 8 课 Day04 |
| 分页跟随 li.next > a、urljoin | 第 11 课 Day17/crawl_online |
| ProxyPool 轮转与失败摘除 | 第 11/12 课 Day11→Day20 |
| 超时重试 + RequestException 统计 | 第 11 课 crawl_online |
| logging 分级输出 | 第 11 课 |
| sqlite3 参数化占位符、DictCursor 风格 | 第 7/8 课 pool_fixed / crawl_to_db |
| MySQL 连接池 + `%(name)s` 占位符 | 第 5 周：`pool_fixed.MyPymysqlPool` |
| Redis ZSET 代理池 + 失败摘除回写 | 第 6 周：`redis_proxy_pool.RedisProxyPool` |
| dataclass、if __name__ 保护 | 第 5/6/8 课 |
| 车牌检测+识别闭环 → 通行台账 | 第 11/12 周：`plate_ocr_pipeline` + `ppocr_ocr` |
| 出入场配对与多卡口轨迹 | 第 13/14 周：`pair_passages` / `build_traces` |

用法示例：
    python bookctl.py crawl --pages 2 --limit 10
    python bookctl.py crawl --offline --db tmp.db
    python bookctl.py list --min-price 30 --order price
    python bookctl.py search python
    python bookctl.py stats
    python bookctl.py export --format json
    python bookctl.py plate-capture --image Day21/car/img/0.jpg --camera 东门
    python bookctl.py plate-list --plate 苏C --order newest
    python bookctl.py plate-stats
    python bookctl.py plate-pairs
    python bookctl.py plate-trace --min-cameras 2
    python bookctl.py plate-alert --dry-run
    python bookctl.py plate-health --silence-hours 24
    python bookctl.py plate-export --format csv --output passages.csv
"""
import argparse
import csv
import json
import logging
import os
import re
import sqlite3
import sys
import time
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
from pymysql.cursors import DictCursor

from redis_proxy_pool import RedisProxyPool

LOGGER = logging.getLogger("bookctl")
BASE_URL = "http://books.toscrape.com/"
DEFAULT_DB = Path(__file__).parent / "books.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT NOT NULL,
    price       REAL NOT NULL,
    category    TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    url         TEXT NOT NULL UNIQUE,
    crawled_at  TEXT NOT NULL
)
"""


@dataclass
class Book:
    """用 dataclass 代替手写 __init__（第 6 课）。"""
    title: str
    price: float
    category: str = ""
    description: str = ""
    url: str = ""
    crawled_at: str = ""

    def to_dict(self):
        return asdict(self)


class ProxyPool:
    """代理轮转与失败摘除；空池表示直连（对照 Day17 的 proxies 配置）。

    第 6 周起支持从 Redis ZSET 加载（`from_redis`），失败时通过 `on_failed`
    回调把健康度回写 Redis，实现多进程共享代理状态。
    """

    def __init__(self, proxies=None, on_failed=None):
        self._available = list(proxies or [])
        self._idx = 0
        self.on_failed = on_failed

    @classmethod
    def load(cls, raw=None):
        text = raw if raw is not None else os.environ.get("PROXY_LIST", "")
        items = [p.strip() for p in text.split(",") if p.strip()]
        return cls(items)

    @classmethod
    def from_redis(cls, redis_pool, on_failed=False):
        """从 RedisProxyPool 取健康代理。

        `on_failed=False` 表示不回写；传 True 时用 redis_pool.mark_failed 回写，
        也可直接传自定义回调函数。
        """
        items = [proxy for proxy, _ in redis_pool.all_proxies()]
        callback = redis_pool.mark_failed if on_failed is True else on_failed
        return cls(items, on_failed=callback)

    def __len__(self):
        return len(self._available)

    def get(self):
        if not self._available:
            return None
        proxy = self._available[self._idx % len(self._available)]
        self._idx += 1
        return {"http": proxy, "https": proxy}

    def mark_failed(self, proxies):
        if not proxies:
            return
        raw = proxies.get("http")
        if self.on_failed is not None:
            self.on_failed(raw)
        if raw in self._available:
            self._available.remove(raw)
            LOGGER.warning("剔除失效代理 %s（剩余 %d）", raw, len(self._available))


class BookStore:
    """SQLite 持久化层：所有 SQL 一律参数化，不拼接用户输入。"""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.execute(SCHEMA)

    def connect(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row    # 类似 DictCursor，可按列名取值
        return conn

    def upsert_many(self, books):
        """按 url 去重：已存在则更新，不存在则插入，保证重复抓取幂等。"""
        sql = """
            INSERT INTO books (title, price, category, description, url, crawled_at)
            VALUES (:title, :price, :category, :description, :url, :crawled_at)
            ON CONFLICT(url) DO UPDATE SET
                title=excluded.title, price=excluded.price,
                category=excluded.category, description=excluded.description,
                crawled_at=excluded.crawled_at
        """
        payload = [b.to_dict() for b in books]
        with self.connect() as conn:
            conn.executemany(sql, payload)
        return len(payload)

    def list_books(self, category=None, min_price=None, max_price=None, order="title"):
        where, params = [], {}
        if category:
            where.append("category LIKE :category")
            params["category"] = f"%{category}%"
        if min_price is not None:
            where.append("price >= :min_price")
            params["min_price"] = min_price
        if max_price is not None:
            where.append("price <= :max_price")
            params["max_price"] = max_price
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        allowed_order = {"title": "title", "price": "price", "newest": "crawled_at DESC"}
        sql = f"SELECT * FROM books{clause} ORDER BY {allowed_order.get(order, 'title')}"
        with self.connect() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def get_by_id(self, book_id):
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM books WHERE id = :id",
                               {"id": book_id}).fetchone()
            return dict(row) if row is not None else None

    def search(self, keyword):
        sql = """
            SELECT * FROM books
            WHERE title LIKE :kw OR description LIKE :kw OR category LIKE :kw
            ORDER BY title
        """
        with self.connect() as conn:
            return [dict(r) for r in conn.execute(sql, {"kw": f"%{keyword}%"}).fetchall()]

    def stats(self):
        with self.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS total, MIN(price) AS min_p, MAX(price) AS max_p, "
                "AVG(price) AS avg_p, MAX(crawled_at) AS last FROM books"
            ).fetchone()
            cats = conn.execute(
                "SELECT category, COUNT(*) AS n FROM books GROUP BY category ORDER BY n DESC"
            ).fetchall()
        return {
            "total": row["total"],
            "min_price": row["min_p"],
            "max_price": row["max_p"],
            "avg_price": round(row["avg_p"], 2) if row["avg_p"] is not None else None,
            "last_crawled": row["last"],
            "categories": {c["category"]: c["n"] for c in cats},
        }

    def clear(self):
        with self.connect() as conn:
            conn.execute("DELETE FROM books")


MYSQL_SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
    id          INT AUTO_INCREMENT PRIMARY KEY,
    title       VARCHAR(255) NOT NULL,
    price       DECIMAL(10, 2) NOT NULL,
    category    VARCHAR(100) NOT NULL DEFAULT '',
    description TEXT,
    url         VARCHAR(500) NOT NULL UNIQUE,
    crawled_at  VARCHAR(32) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""

ALLOWED_ORDER = {"title": "title", "price": "price", "newest": "crawled_at DESC"}


class MysqlBookStore:
    """MySQL 后端：复用第 7 课修好的 pool_fixed.MyPymysqlPool 连接池。

    与 SQLite 版的方法签名完全一致，上层命令无需知道底层是哪种数据库。
    差异只在方言：pymysql 用 %(name)s 占位符、ON DUPLICATE KEY UPDATE、DictCursor。
    连接参数全部来自 pool_fixed.Config（MALL_DB_* 环境变量），不硬编码凭据。
    """

    def __init__(self, pool=None):
        if pool is None:
            from pool_fixed import MyPymysqlPool
            MyPymysqlPool()                       # 触发 Config 校验并建类属性池
            pool = MyPymysqlPool.get_pool()
        self.pool = pool
        if os.environ.get("BOOKCTL_MYSQL_SKIP_DDL") != "1":
            self._ensure_schema()

    def _execute(self, sql, params=None, many=False, fetch=None):
        with closing(self.pool.connection()) as conn:
            cur = conn.cursor(DictCursor)
            try:
                if many:
                    cur.executemany(sql, params)
                else:
                    cur.execute(sql, params or ())
                if fetch == "all":
                    return cur.fetchall()
                if fetch == "one":
                    return cur.fetchone()
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                cur.close()

    def _ensure_schema(self):
        try:
            self._execute(MYSQL_SCHEMA)
        except Exception as e:
            if getattr(e, "args", ()) and e.args[0] == 1142:
                raise RuntimeError(
                    "当前 MySQL 账号无 CREATE 权限，无法自动建 books 表。"
                    "请用有权限的账号执行 schema_mysql.sql，或设置 BOOKCTL_MYSQL_SKIP_DDL=1 跳过建表。"
                ) from e
            raise

    def upsert_many(self, books):
        sql = """
            INSERT INTO books (title, price, category, description, url, crawled_at)
            VALUES (%(title)s, %(price)s, %(category)s, %(description)s, %(url)s, %(crawled_at)s)
            ON DUPLICATE KEY UPDATE
                title=VALUES(title), price=VALUES(price),
                category=VALUES(category), description=VALUES(description),
                crawled_at=VALUES(crawled_at)
        """
        payload = [b.to_dict() for b in books]
        if payload:
            self._execute(sql, payload, many=True)
        return len(payload)

    def list_books(self, category=None, min_price=None, max_price=None, order="title"):
        where, params = [], {}
        if category:
            where.append("category LIKE %(category)s")
            params["category"] = f"%{category}%"
        if min_price is not None:
            where.append("price >= %(min_price)s")
            params["min_price"] = min_price
        if max_price is not None:
            where.append("price <= %(max_price)s")
            params["max_price"] = max_price
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        sql = f"SELECT * FROM books{clause} ORDER BY {ALLOWED_ORDER.get(order, 'title')}"
        return [dict(r) for r in self._execute(sql, params, fetch="all")]

    def get_by_id(self, book_id):
        row = self._execute("SELECT * FROM books WHERE id = %(id)s",
                            {"id": book_id}, fetch="one")
        return dict(row) if row is not None else None

    def search(self, keyword):
        sql = """
            SELECT * FROM books
            WHERE title LIKE %(kw)s OR description LIKE %(kw)s OR category LIKE %(kw)s
            ORDER BY title
        """
        return [dict(r) for r in self._execute(sql, {"kw": f"%{keyword}%"}, fetch="all")]

    def stats(self):
        row = self._execute(
            "SELECT COUNT(*) AS total, MIN(price) AS min_p, MAX(price) AS max_p, "
            "AVG(price) AS avg_p, MAX(crawled_at) AS last FROM books",
            fetch="one",
        )
        cats = self._execute(
            "SELECT category, COUNT(*) AS n FROM books GROUP BY category ORDER BY n DESC",
            fetch="all",
        )
        return {
            "total": row["total"],
            "min_price": row["min_p"],
            "max_price": row["max_p"],
            "avg_price": round(row["avg_p"], 2) if row["avg_p"] is not None else None,
            "last_crawled": row["last"],
            "categories": {c["category"]: c["n"] for c in cats},
        }

    def clear(self):
        self._execute("DELETE FROM books")


def open_store(backend=None, db=None, mysql_pool=None):
    """存储层工厂：命令行 --backend 或 BOOKCTL_DB_BACKEND 决定用哪个后端。"""
    backend = backend or os.environ.get("BOOKCTL_DB_BACKEND", "sqlite")
    if backend == "sqlite":
        return BookStore(db or DEFAULT_DB)
    if backend == "mysql":
        return MysqlBookStore(pool=mysql_pool)
    raise ValueError(f"未知后端: {backend}（可选 sqlite / mysql）")


# ---- 第 12 周：车牌通行台账（沿用同一套双后端 / 参数化 / 白名单约定） ----

PASSAGE_SCHEMA = """
CREATE TABLE IF NOT EXISTS plate_passages (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    plate_no      TEXT NOT NULL,
    plate_display TEXT NOT NULL,
    rec_score     REAL NOT NULL,
    det_score     REAL NOT NULL,
    camera        TEXT NOT NULL DEFAULT '',
    image_path    TEXT NOT NULL DEFAULT '',
    passed_at     TEXT NOT NULL,
    source        TEXT NOT NULL DEFAULT 'ocr',
    direction     TEXT NOT NULL DEFAULT '',
    UNIQUE(plate_no, camera, image_path)
);
"""

PASSAGE_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_passages_plate ON plate_passages(plate_no);
CREATE INDEX IF NOT EXISTS idx_passages_time ON plate_passages(passed_at);
"""

MYSQL_PASSAGE_SCHEMA = """
CREATE TABLE IF NOT EXISTS plate_passages (
    id            INT AUTO_INCREMENT PRIMARY KEY,
    plate_no      VARCHAR(16) NOT NULL,
    plate_display VARCHAR(32) NOT NULL,
    rec_score     DECIMAL(6, 4) NOT NULL,
    det_score     DECIMAL(6, 4) NOT NULL,
    camera        VARCHAR(64) NOT NULL DEFAULT '',
    image_path    VARCHAR(500) NOT NULL DEFAULT '',
    passed_at     VARCHAR(32) NOT NULL,
    source        VARCHAR(32) NOT NULL DEFAULT 'ocr',
    direction     VARCHAR(8) NOT NULL DEFAULT '',
    UNIQUE KEY uk_passage (plate_no, camera, image_path),
    KEY idx_passages_plate (plate_no),
    KEY idx_passages_time (passed_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""

PASSAGE_ORDER = {
    "newest": "passed_at DESC, id DESC",
    "oldest": "passed_at ASC, id ASC",
    "plate": "plate_no ASC, id DESC",
}


def normalize_plate(text):
    """规范化车牌号：全角转半角、去掉 `·`/`-`/空格等分隔符、转大写。

    例：「苏C·LL866」→「苏CLL866」，「黑Ｅ９９９９９」→「黑E99999」。
    入库与检索共用同一函数，避免用户输不输分隔符导致查不到。
    """
    import unicodedata
    s = unicodedata.normalize("NFKC", text or "")
    return re.sub(r"[\s·•\-—_.]+", "", s).upper()


@dataclass
class PlatePassage:
    """一条通行记录。

    `plate_no` 是去掉 `·`/`-`/空格并大写后的规范化车牌号，便于检索与统计；
    `plate_display` 保留 OCR 原始输出。同一车牌可多次通行，因此不以车牌唯一，
    而以 (plate_no, camera, image_path) 作为幂等键——重复识别同一张照片不重复记账。
    """
    plate_no: str
    plate_display: str
    rec_score: float
    det_score: float
    camera: str = ""
    image_path: str = ""
    passed_at: str = ""
    source: str = "ocr"
    direction: str = ""       # 'in' / 'out' / ''（空则由配对算法按时间交替推断）

    def to_dict(self):
        return asdict(self)


class PassageStore:
    """通行台账 SQLite 持久化层：与 BookStore 一样，所有 SQL 参数化。"""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript(PASSAGE_SCHEMA + PASSAGE_INDEXES)
            # 兼容旧版台账：缺 direction 列时在线补列，不丢历史数据
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(plate_passages)")}
            if "direction" not in cols:
                conn.execute("ALTER TABLE plate_passages ADD COLUMN direction TEXT NOT NULL DEFAULT ''")

    def connect(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def upsert_many(self, passages):
        sql = """
            INSERT INTO plate_passages
                (plate_no, plate_display, rec_score, det_score,
                 camera, image_path, passed_at, source, direction)
            VALUES (:plate_no, :plate_display, :rec_score, :det_score,
                    :camera, :image_path, :passed_at, :source, :direction)
            ON CONFLICT(plate_no, camera, image_path) DO UPDATE SET
                plate_display=excluded.plate_display,
                rec_score=excluded.rec_score,
                det_score=excluded.det_score,
                direction=excluded.direction
        """
        payload = [p.to_dict() for p in passages]
        with self.connect() as conn:
            conn.executemany(sql, payload)
        return len(payload)

    def list_passages(self, plate=None, camera=None, direction=None,
                      order="newest", limit=100):
        where, params = [], {}
        if plate:
            where.append("(plate_no LIKE :plate OR plate_display LIKE :plate)")
            params["plate"] = f"%{plate.strip()}%"
        if camera:
            where.append("camera LIKE :camera")
            params["camera"] = f"%{camera.strip()}%"
        if direction:
            where.append("direction = :direction")
            params["direction"] = direction
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        sql = (f"SELECT * FROM plate_passages{clause} "
               f"ORDER BY {PASSAGE_ORDER.get(order, PASSAGE_ORDER['newest'])} LIMIT :limit")
        params["limit"] = max(1, min(int(limit), 500))
        with self.connect() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def stats(self):
        with self.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS total, COUNT(DISTINCT plate_no) AS plates, "
                "AVG(rec_score) AS avg_rec, MAX(passed_at) AS last FROM plate_passages"
            ).fetchone()
            by_plate = conn.execute(
                "SELECT plate_no, COUNT(*) AS n FROM plate_passages "
                "GROUP BY plate_no ORDER BY n DESC, plate_no LIMIT 10"
            ).fetchall()
            by_camera = conn.execute(
                "SELECT camera, COUNT(*) AS n FROM plate_passages "
                "GROUP BY camera ORDER BY n DESC"
            ).fetchall()
        return {
            "total": row["total"],
            "unique_plates": row["plates"],
            "avg_rec_score": round(row["avg_rec"], 4) if row["avg_rec"] is not None else None,
            "last_passed": row["last"],
            "by_plate": {r["plate_no"]: r["n"] for r in by_plate},
            "by_camera": {r["camera"]: r["n"] for r in by_camera},
        }

    def pair_stats(self, plate=None, camera=None, direction=None):
        rows = self.list_passages(plate=plate, camera=camera, direction=direction,
                                  order="oldest", limit=500)
        return build_pair_stats(rows)

    def trace_report(self, plate=None, camera=None, min_cameras=1,
                     camera_map=None, max_speed_kmh=180.0, min_speed_kmh=1.0,
                     road_factor=1.3):
        rows = self.list_passages(plate=plate, order="oldest", limit=500)
        return build_trace_report(rows, camera=camera, min_cameras=min_cameras,
                                  camera_map=camera_map, max_speed_kmh=max_speed_kmh,
                                  min_speed_kmh=min_speed_kmh, road_factor=road_factor)

    def clear(self):
        with self.connect() as conn:
            conn.execute("DELETE FROM plate_passages")


class MysqlPassageStore:
    """MySQL 通行台账后端；方法签名与 PassageStore 完全一致。"""

    def __init__(self, pool=None):
        if pool is None:
            from pool_fixed import MyPymysqlPool
            MyPymysqlPool()
            pool = MyPymysqlPool.get_pool()
        self.pool = pool
        if os.environ.get("BOOKCTL_MYSQL_SKIP_DDL") != "1":
            self._ensure_schema()

    def _execute(self, sql, params=None, many=False, fetch=None):
        with closing(self.pool.connection()) as conn:
            cur = conn.cursor(DictCursor)
            try:
                if many:
                    cur.executemany(sql, params)
                else:
                    cur.execute(sql, params or ())
                if fetch == "all":
                    return cur.fetchall()
                if fetch == "one":
                    return cur.fetchone()
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                cur.close()

    def _ensure_schema(self):
        try:
            self._execute(MYSQL_PASSAGE_SCHEMA)
            cols = self._execute("SHOW COLUMNS FROM plate_passages LIKE 'direction'", fetch="all")
            if not cols:
                self._execute(
                    "ALTER TABLE plate_passages "
                    "ADD COLUMN direction VARCHAR(8) NOT NULL DEFAULT ''")
        except Exception as e:
            code = getattr(e, "args", ()) and e.args[0]
            if code == 1142:
                raise RuntimeError(
                    "当前 MySQL 账号无 CREATE/ALTER 权限，无法自动建或升级 plate_passages 表。"
                    "请用有权限的账号执行 schema_mysql.sql，或设置 BOOKCTL_MYSQL_SKIP_DDL=1 跳过建表。"
                ) from e
            if code == 1060:      # 并发建列时另一连接已加，忽略
                return
            raise

    def upsert_many(self, passages):
        sql = """
            INSERT INTO plate_passages
                (plate_no, plate_display, rec_score, det_score,
                 camera, image_path, passed_at, source, direction)
            VALUES (%(plate_no)s, %(plate_display)s, %(rec_score)s, %(det_score)s,
                    %(camera)s, %(image_path)s, %(passed_at)s, %(source)s, %(direction)s)
            ON DUPLICATE KEY UPDATE
                plate_display=VALUES(plate_display),
                rec_score=VALUES(rec_score),
                det_score=VALUES(det_score),
                direction=VALUES(direction)
        """
        payload = [p.to_dict() for p in passages]
        if payload:
            self._execute(sql, payload, many=True)
        return len(payload)

    def list_passages(self, plate=None, camera=None, direction=None,
                      order="newest", limit=100):
        where, params = [], {}
        if plate:
            where.append("(plate_no LIKE %(plate)s OR plate_display LIKE %(plate)s)")
            params["plate"] = f"%{plate.strip()}%"
        if camera:
            where.append("camera LIKE %(camera)s")
            params["camera"] = f"%{camera.strip()}%"
        if direction:
            where.append("direction = %(direction)s")
            params["direction"] = direction
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        sql = (f"SELECT * FROM plate_passages{clause} "
               f"ORDER BY {PASSAGE_ORDER.get(order, PASSAGE_ORDER['newest'])} LIMIT %(limit)s")
        params["limit"] = max(1, min(int(limit), 500))
        return [dict(r) for r in self._execute(sql, params, fetch="all")]

    def stats(self):
        row = self._execute(
            "SELECT COUNT(*) AS total, COUNT(DISTINCT plate_no) AS plates, "
            "AVG(rec_score) AS avg_rec, MAX(passed_at) AS last FROM plate_passages",
            fetch="one",
        )
        by_plate = self._execute(
            "SELECT plate_no, COUNT(*) AS n FROM plate_passages "
            "GROUP BY plate_no ORDER BY n DESC, plate_no LIMIT 10",
            fetch="all",
        )
        by_camera = self._execute(
            "SELECT camera, COUNT(*) AS n FROM plate_passages "
            "GROUP BY camera ORDER BY n DESC",
            fetch="all",
        )
        return {
            "total": row["total"],
            "unique_plates": row["plates"],
            "avg_rec_score": round(float(row["avg_rec"]), 4) if row["avg_rec"] is not None else None,
            "last_passed": row["last"],
            "by_plate": {r["plate_no"]: r["n"] for r in by_plate},
            "by_camera": {r["camera"]: r["n"] for r in by_camera},
        }

    def pair_stats(self, plate=None, camera=None, direction=None):
        rows = self.list_passages(plate=plate, camera=camera, direction=direction,
                                  order="oldest", limit=500)
        return build_pair_stats(rows)

    def trace_report(self, plate=None, camera=None, min_cameras=1,
                     camera_map=None, max_speed_kmh=180.0, min_speed_kmh=1.0,
                     road_factor=1.3):
        rows = self.list_passages(plate=plate, order="oldest", limit=500)
        return build_trace_report(rows, camera=camera, min_cameras=min_cameras,
                                  camera_map=camera_map, max_speed_kmh=max_speed_kmh,
                                  min_speed_kmh=min_speed_kmh, road_factor=road_factor)

    def clear(self):
        self._execute("DELETE FROM plate_passages")


def open_passage_store(backend=None, db=None, mysql_pool=None):
    """通行台账存储层工厂，与 open_store 共用 --backend / BOOKCTL_DB_BACKEND。"""
    backend = backend or os.environ.get("BOOKCTL_DB_BACKEND", "sqlite")
    if backend == "sqlite":
        return PassageStore(db or DEFAULT_DB)
    if backend == "mysql":
        return MysqlPassageStore(pool=mysql_pool)
    raise ValueError(f"未知后端: {backend}（可选 sqlite / mysql）")


# ---- 出入场配对统计（第 13 周：纯函数，SQLite / MySQL 共用） ----

@dataclass
class PassagePair:
    """一条完整的「入场 → 出场」通行记录。"""
    plate_no: str
    plate_display: str
    camera: str
    entry_id: int
    exit_id: int
    entry_at: str
    exit_at: str
    duration_sec: float

    def to_dict(self):
        return asdict(self)


def _parse_timestamp(value):
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def pair_passages(rows):
    """把同一车牌的通行记录配成 入场→出场 对，返回 (pairs, unmatched)。

    每条记录的有效方向判定：
    - 显式 `direction='in'/'out'` 优先（由 `plate-capture --direction` 指定）；
    - 否则按该车牌按时间排序后的序号交替：0/2/4… 入场，1/3/5… 出场（兼容旧台账）。
    再用栈配对：in 压栈，out 与最近的 in 匹配。栈空 → `orphan_exit`；
    出场早于入场 → `time_reversed`；结束时栈内剩余 → `still_inside`（当前在场）。
    """
    groups = {}
    for row in rows:
        r = dict(row)
        groups.setdefault(r.get("plate_no", ""), []).append(r)

    pairs, unmatched = [], []
    for plate_no, items in groups.items():
        items.sort(key=lambda r: (r.get("passed_at") or "", r.get("id") or 0))
        stack = []
        for idx, r in enumerate(items):
            direction = (r.get("direction") or "").strip().lower()
            if direction not in ("in", "out"):
                direction = "in" if idx % 2 == 0 else "out"
            if direction == "in":
                stack.append(r)
                continue
            if not stack:
                unmatched.append({
                    "reason": "orphan_exit", "plate_no": plate_no,
                    "plate_display": r.get("plate_display", ""),
                    "passed_at": r.get("passed_at"), "id": r.get("id"),
                })
                continue
            entry = stack.pop()
            t_in, t_out = _parse_timestamp(entry.get("passed_at")), _parse_timestamp(r.get("passed_at"))
            if t_in is None or t_out is None or t_out < t_in:
                unmatched.append({
                    "reason": "time_reversed" if (t_in and t_out) else "bad_timestamp",
                    "plate_no": plate_no,
                    "plate_display": r.get("plate_display", ""),
                    "entry_at": entry.get("passed_at"), "exit_at": r.get("passed_at"),
                    "entry_id": entry.get("id"), "exit_id": r.get("id"),
                })
                continue
            pairs.append(PassagePair(
                plate_no=plate_no,
                plate_display=r.get("plate_display") or entry.get("plate_display", ""),
                camera=r.get("camera") or entry.get("camera", ""),
                entry_id=entry.get("id"), exit_id=r.get("id"),
                entry_at=entry.get("passed_at"), exit_at=r.get("passed_at"),
                duration_sec=round((t_out - t_in).total_seconds(), 1),
            ))
        for entry in stack:
            unmatched.append({
                "reason": "still_inside", "plate_no": plate_no,
                "plate_display": entry.get("plate_display", ""),
                "passed_at": entry.get("passed_at"), "id": entry.get("id"),
            })
    pairs.sort(key=lambda p: (p.entry_at, p.entry_id or 0))
    return pairs, unmatched


def build_pair_stats(rows):
    """汇总配对结果：完整通行数、停留时长、在场车牌与异常记录。"""
    pairs, unmatched = pair_passages(rows)
    durations = [p.duration_sec for p in pairs]
    reasons = {}
    for u in unmatched:
        reasons[u["reason"]] = reasons.get(u["reason"], 0) + 1
    by_plate = {}
    for p in pairs:
        by_plate[p.plate_no] = by_plate.get(p.plate_no, 0) + 1
    return {
        "pairs": [p.to_dict() for p in pairs],
        "unmatched": unmatched,
        "summary": {
            "completed": len(pairs),
            "still_inside": reasons.get("still_inside", 0),
            "orphan_exit": reasons.get("orphan_exit", 0),
            "anomalies": reasons.get("time_reversed", 0) + reasons.get("bad_timestamp", 0),
            "avg_duration_sec": round(sum(durations) / len(durations), 1) if durations else None,
            "max_duration_sec": max(durations) if durations else None,
            "by_plate": by_plate,
        },
    }


# ---- 多卡口轨迹追踪（第 14 周：纯函数，SQLite / MySQL 共用） ----

@dataclass
class TraceNode:
    """轨迹上的一个卡口节点。"""
    id: int
    camera: str
    direction: str
    passed_at: str
    from_camera: str = ""
    gap_sec: float = None       # 距上一节点的秒数；首节点或时间非法时为 None

    def to_dict(self):
        return asdict(self)


@dataclass
class PlateTrace:
    """同一车牌按时间串联的完整轨迹。"""
    plate_no: str
    plate_display: str
    nodes: list
    cameras: list               # 去重后的卡口序列（按首次经过顺序）
    first_at: str
    last_at: str
    span_sec: float = None
    visited_cameras: int = 0

    def to_dict(self):
        return asdict(self)


def build_traces(rows, camera=None, min_cameras=1):
    """把同一车牌的通行记录按时间串成跨卡口轨迹。

    与 `pair_passages` 的区别：配对只看「入场→出场」并消费节点，轨迹保留**全部节点**
    （含中间卡口与落单记录），适合多卡口串联。`camera` 是轨迹级过滤：只保留经过该卡口的
    轨迹，但不过滤轨迹里的其他节点，否则会把路径截断。
    """
    groups = {}
    for row in rows:
        r = dict(row)
        groups.setdefault(r.get("plate_no", ""), []).append(r)

    traces = []
    for plate_no, items in groups.items():
        items.sort(key=lambda r: (r.get("passed_at") or "", r.get("id") or 0))
        nodes, prev = [], None
        for r in items:
            gap = None
            if prev is not None:
                t_prev, t_cur = (_parse_timestamp(prev.get("passed_at")),
                                 _parse_timestamp(r.get("passed_at")))
                if t_prev is not None and t_cur is not None:
                    gap = round((t_cur - t_prev).total_seconds(), 1)
            nodes.append(TraceNode(
                id=r.get("id"),
                camera=r.get("camera") or "",
                direction=r.get("direction") or "",
                passed_at=r.get("passed_at") or "",
                from_camera=(prev.get("camera") or "") if prev else "",
                gap_sec=gap,
            ))
            prev = r

        cams = list(dict.fromkeys(n.camera for n in nodes))
        if camera and camera.strip() and not any(camera.strip() in c for c in cams):
            continue
        if len(cams) < max(1, int(min_cameras)):
            continue
        first, last = nodes[0].passed_at, nodes[-1].passed_at
        t_first, t_last = _parse_timestamp(first), _parse_timestamp(last)
        span = round((t_last - t_first).total_seconds(), 1) if (t_first and t_last) else None
        traces.append(PlateTrace(
            plate_no=plate_no,
            plate_display=next((r.get("plate_display") for r in reversed(items)
                                if r.get("plate_display")), plate_no),
            nodes=nodes, cameras=cams, first_at=first, last_at=last,
            span_sec=span, visited_cameras=len(cams),
        ))
    traces.sort(key=lambda t: (t.last_at, t.plate_no), reverse=True)
    return traces


def build_trace_report(rows, camera=None, min_cameras=1, camera_map=None,
                       max_speed_kmh=180.0, min_speed_kmh=1.0, road_factor=1.3):
    """输出轨迹列表与汇总统计（跨卡口数、平均经过卡口数、热点卡口）。

    传入 `camera_map` 时额外附带 `checks` 段，对相邻卡口做时空一致性校验。
    """
    traces = build_traces(rows, camera=camera, min_cameras=min_cameras)
    by_camera = {}
    for t in traces:
        for cam in t.cameras:
            label = cam or "(未标注)"
            by_camera[label] = by_camera.get(label, 0) + 1
    counts = [t.visited_cameras for t in traces]
    report = {
        "traces": [t.to_dict() for t in traces],
        "summary": {
            "total_traces": len(traces),
            "cross_camera": sum(1 for c in counts if c >= 2),
            "avg_cameras": round(sum(counts) / len(counts), 2) if counts else None,
            "max_cameras": max(counts, default=0),
            "by_camera": dict(sorted(by_camera.items(), key=lambda kv: (-kv[1], kv[0]))),
        },
    }
    if camera_map is not None:
        report["checks"] = check_trace_plausibility(
            traces, camera_map, max_speed_kmh=max_speed_kmh,
            min_speed_kmh=min_speed_kmh, road_factor=road_factor)
    return report


def haversine_km(lat1, lon1, lat2, lon2):
    """两点经纬度的大圆距离（km），用于没有精确路网距离时估算卡口间距。"""
    import math
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


class CameraMap:
    """卡口距离配置：优先精确路网距离 `distances`，否则按经纬度 Haversine × 绕行系数。

    JSON 格式（教学示例见 `camera_distances.json`）：
        {"distances": {"东门|西门": 3.5},
         "cameras": {"东门": [31.23, 121.47], "西门": [31.24, 121.46]}}
    """

    def __init__(self, config=None, road_factor=1.3):
        self.road_factor = float(road_factor)
        if config is None:
            self.distances, self.cameras = {}, {}
        elif isinstance(config, (str, Path)):
            data = json.loads(Path(config).read_text(encoding="utf-8"))
            self.distances = dict(data.get("distances", {}))
            self.cameras = dict(data.get("cameras", {}))
        else:
            self.distances = dict(config.get("distances", {}))
            self.cameras = dict(config.get("cameras", {}))

    def distance(self, a, b):
        """返回 a→b 的估算距离（km）；两个卡口都无配置时返回 None。"""
        key = f"{a}|{b}"
        if key in self.distances:
            return float(self.distances[key])
        rev = f"{b}|{a}"
        if rev in self.distances:
            return float(self.distances[rev])
        if a in self.cameras and b in self.cameras:
            lat1, lon1 = self.cameras[a]
            lat2, lon2 = self.cameras[b]
            return round(haversine_km(lat1, lon1, lat2, lon2) * self.road_factor, 3)
        return None


def check_trace_plausibility(traces, camera_map, max_speed_kmh=180.0,
                             min_speed_kmh=1.0, road_factor=1.3):
    """校验轨迹中相邻卡口的「距离 / 耗时」是否物理可行。

    检出 `teleport`（平均速度超上限，瞬移/套牌/识别错车嫌疑）、`too_slow`（低于下限）、
    `bad_interval`（时间缺失或倒挂）、`unknown_segment`（未配置两卡口距离）。
    """
    if not isinstance(camera_map, CameraMap):
        camera_map = CameraMap(camera_map, road_factor=road_factor)
    anomalies, checked = [], 0
    for t in traces:
        nodes = t["nodes"] if isinstance(t, dict) else t.nodes
        plate_no = t["plate_no"] if isinstance(t, dict) else t.plate_no
        for prev, cur in zip(nodes, nodes[1:]):
            a = prev["camera"] if isinstance(prev, dict) else prev.camera
            b = cur["camera"] if isinstance(cur, dict) else cur.camera
            gap = cur["gap_sec"] if isinstance(cur, dict) else cur.gap_sec
            if a == b:
                continue  # 同卡口重复抓拍不参与跨卡口速度校验
            if gap is None or gap <= 0:
                anomalies.append({"plate_no": plate_no, "from": a, "to": b,
                                  "reason": "bad_interval", "gap_sec": gap})
                continue
            dist = camera_map.distance(a, b)
            if dist is None:
                anomalies.append({"plate_no": plate_no, "from": a, "to": b,
                                  "reason": "unknown_segment", "gap_sec": gap})
                continue
            checked += 1
            speed = round(dist / (gap / 3600.0), 2)
            reason = None
            if speed > max_speed_kmh:
                reason = "teleport"
            elif speed < min_speed_kmh:
                reason = "too_slow"
            if reason:
                anomalies.append({
                    "plate_no": plate_no, "from": a, "to": b,
                    "reason": reason, "gap_sec": gap,
                    "distance_km": dist, "speed_kmh": speed,
                })
    reasons = {}
    for x in anomalies:
        reasons[x["reason"]] = reasons.get(x["reason"], 0) + 1
    return {
        "checked_segments": checked,
        "max_speed_kmh": max_speed_kmh,
        "min_speed_kmh": min_speed_kmh,
        "anomalies": anomalies,
        "by_reason": reasons,
    }


class BookCrawler:
    """请求层：统一超时、重试、代理切换与异常统计。"""

    def __init__(self, retries=3, timeout=5, interval=0.2, pool=None):
        self.session = requests.session()
        self.retries = retries
        self.timeout = timeout
        self.interval = interval
        self.pool = pool if pool is not None else ProxyPool.load()
        self.headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                          "AppleWebKit/537.36 (KHTML, like Gecko) "
                          "Chrome/120.0.0.0 Safari/537.36",
        }
        self.stats = {"ok": 0, "failed": 0}
        self.errors = []

    def get_status(self, url):
        for attempt in range(1, self.retries + 1):
            proxies = self.pool.get()
            try:
                resp = self.session.get(
                    url, headers=self.headers, proxies=proxies, timeout=self.timeout
                )
                if resp.status_code == 200:
                    resp.encoding = resp.apparent_encoding
                    self.stats["ok"] += 1
                    return resp
                LOGGER.warning("status=%s url=%s (第%d次)", resp.status_code, url, attempt)
            except requests.RequestException as e:
                LOGGER.warning("%s url=%s proxy=%s (第%d次)",
                               type(e).__name__, url,
                               proxies and proxies["http"], attempt)
                self.pool.mark_failed(proxies)
            if attempt < self.retries:
                time.sleep(self.interval)
        self.stats["failed"] += 1
        self.errors.append(url)
        return None

    def parse_index(self, url):
        """解析列表页，返回 [(标题, 详情页绝对 URL), ...]。"""
        resp = self.get_status(url)
        if resp is None:
            return []
        soup = BeautifulSoup(resp.text, "html.parser")
        links = []
        for pod in soup.select("article.product_pod"):
            a = pod.select_one("h3 > a")
            if a and a.get("href"):
                links.append((a.get("title", "").strip(), urljoin(url, a["href"])))
        return links

    def parse_detail(self, url):
        """解析详情页，返回 Book；失败返回 None。"""
        resp = self.get_status(url)
        if resp is None:
            return None
        soup = BeautifulSoup(resp.text, "html.parser")
        title_node = soup.select_one("h1")
        price_node = soup.select_one("p.price_color")
        if not title_node or not price_node:
            LOGGER.warning("详情页缺少关键字段: %s", url)
            return None
        price_match = re.search(r"[\d.]+", price_node.get_text())
        if not price_match:
            LOGGER.warning("价格无法解析: %s", url)
            return None
        desc_node = soup.select_one("#product_description")
        desc = desc_node.find_next_sibling("p").get_text(strip=True) if desc_node else ""
        crumbs = soup.select("ul.breadcrumb a")
        category = crumbs[-1].get_text(strip=True) if crumbs else ""
        return Book(
            title=title_node.get_text(strip=True),
            price=float(price_match.group()),
            category=category,
            description=desc,
            url=url,
            crawled_at=datetime.now().isoformat(timespec="seconds"),
        )

    def crawl(self, max_pages=2, limit=20, start_url=BASE_URL):
        """跟随 li.next > a 翻页，逐条抓详情；达到 limit 即停。"""
        books = []
        current = start_url
        seen = set()
        while current and current not in seen and len(books) < limit:
            seen.add(current)
            for title, detail_url in self.parse_index(current):
                if len(books) >= limit:
                    break
                book = self.parse_detail(detail_url)
                if book:
                    books.append(book)
                    LOGGER.info("[%d] %s  %.2f  %s", len(books), book.title, book.price, book.category)
            soup_html = self.get_status(current)
            next_url = None
            if soup_html is not None:
                soup = BeautifulSoup(soup_html.text, "html.parser")
                next_a = soup.select_one("li.next > a")
                if next_a:
                    next_url = urljoin(current, next_a["href"])
            current = next_url
        return books

    @staticmethod
    def offline_books():
        """内置样例数据，供无网络环境演示和测试。"""
        now = datetime.now().isoformat(timespec="seconds")
        data = [
            ("A Light in the Attic", 51.77, "Poetry", "A charming collection of poems.", "offline/1"),
            ("Tipping the Velvet", 53.74, "Historical Fiction", "A story set in Victorian England.", "offline/2"),
            ("Soumission", 50.10, "Fiction", "A novel about contemporary France.", "offline/3"),
            ("Sharp Objects", 47.82, "Mystery", "A reporter returns to her hometown.", "offline/4"),
            ("Sapiens: A Brief History of Humankind", 54.23, "History", "A brief history of our species.", "offline/5"),
        ]
        return [Book(t, p, c, d, u, now) for t, p, c, d, u in data]


def configure_logging(level):
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        force=True,
    )


def cmd_crawl(args):
    store = open_store(args.backend, args.db)
    if args.clear:
        store.clear()
        LOGGER.info("已清空旧数据")
    if args.offline:
        books = BookCrawler.offline_books()
        LOGGER.info("离线样例模式：%d 本", len(books))
    else:
        proxy_backend = args.proxy_backend or os.environ.get("BOOKCTL_PROXY_BACKEND", "env")
        if proxy_backend not in ("env", "redis"):
            raise ValueError(f"未知代理来源: {proxy_backend!r}（可选 env / redis）")
        if proxy_backend == "redis":
            redis_pool = RedisProxyPool.from_env()
            proxy_pool = ProxyPool.from_redis(redis_pool, on_failed=True)
        else:
            proxy_pool = ProxyPool.load(args.proxy_list)
        crawler = BookCrawler(retries=args.retries, timeout=args.timeout,
                              interval=args.interval, pool=proxy_pool)
        LOGGER.info("代理池初始容量: %d (来源: %s)", len(crawler.pool), proxy_backend)
        books = crawler.crawl(max_pages=args.pages, limit=args.limit)
        LOGGER.info("抓取统计: %s  失败URL: %d", crawler.stats, len(crawler.errors))
    n = store.upsert_many(books)
    target = getattr(store, "path", "MySQL")
    LOGGER.info("写入/更新 %d 本到 %s", n, target)
    print(f"完成：{n} 本 -> {target}")
    return 0


def cmd_list(args):
    rows = open_store(args.backend, args.db).list_books(
        category=args.category, min_price=args.min_price,
        max_price=args.max_price, order=args.order,
    )
    for r in rows:
        print(f"{r['id']:>3}  {r['price']:>7.2f}  {r['category']:<22} {r['title']}")
    print(f"共 {len(rows)} 本")
    return 0


def cmd_search(args):
    rows = open_store(args.backend, args.db).search(args.keyword)
    for r in rows:
        print(f"{r['id']:>3}  {r['price']:>7.2f}  {r['title']}")
        if r["description"]:
            print(f"      {r['description'][:100]}")
    print(f"命中 {len(rows)} 本")
    return 0


def cmd_stats(args):
    s = open_store(args.backend, args.db).stats()
    print(f"总数: {s['total']}")
    print(f"价格: 最低 {s['min_price']} / 最高 {s['max_price']} / 平均 {s['avg_price']}")
    print(f"最近抓取: {s['last_crawled']}")
    print("分类分布:")
    for cat, n in s["categories"].items():
        print(f"  {cat:<24} {n}")
    return 0


def cmd_export(args):
    rows = open_store(args.backend, args.db).list_books(order="title")
    if args.format == "json":
        text = json.dumps(rows, ensure_ascii=False, indent=2)
    else:
        import io
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=list(rows[0].keys()) if rows else
                                ["id", "title", "price", "category", "description", "url", "crawled_at"])
        writer.writeheader()
        writer.writerows(rows)
        text = buf.getvalue()
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        print(f"已导出 {len(rows)} 条 -> {args.output}")
    else:
        print(text)
    return 0


def cmd_plate_capture(args):
    from plate_ledger import record_paths
    inputs = [args.image] if args.image else []
    if args.dir:
        inputs.append(args.dir)
    if not inputs:
        raise ValueError("请提供 --image 或 --dir")
    store = open_passage_store(args.backend, args.db)
    records = record_paths(inputs, store, camera=args.camera or "",
                           min_text_score=args.min_text_score,
                           direction=args.direction or "")
    for r in records:
        print(f"{r.passed_at}  {r.camera or '-':<10}  {r.plate_display:<10} "
              f"{r.direction or 'auto':<4} rec={r.rec_score:.3f} det={r.det_score:.3f}")
    print(f"完成：{len(records)} 条通行记录 -> {getattr(store, 'path', 'MySQL')}")
    return 0


def cmd_plate_list(args):
    rows = open_passage_store(args.backend, args.db).list_passages(
        plate=normalize_plate(args.plate) if args.plate else None,
        camera=args.camera, direction=args.direction or None,
        order=args.order, limit=args.limit,
    )
    for r in rows:
        print(f"{r['id']:>3}  {r['passed_at']}  {r['camera'] or '-':<10}  "
              f"{r['plate_display']:<10} {r.get('direction') or 'auto':<4} "
              f"rec={r['rec_score']:.3f} det={r['det_score']:.3f}")
    print(f"共 {len(rows)} 条")
    return 0


def cmd_plate_stats(args):
    s = open_passage_store(args.backend, args.db).stats()
    print(f"通行总数: {s['total']}  不同车牌: {s['unique_plates']}  "
          f"平均识别分: {s['avg_rec_score']}  最近通行: {s['last_passed']}")
    print("按卡口:")
    for cam, n in s["by_camera"].items():
        print(f"  {cam or '(未标注)':<16} {n}")
    print("高频车牌:")
    for plate, n in s["by_plate"].items():
        print(f"  {plate:<16} {n}")
    return 0


def cmd_plate_export(args):
    rows = open_passage_store(args.backend, args.db).list_passages(
        order="oldest", limit=500,
    )
    if args.format == "json":
        text = json.dumps(rows, ensure_ascii=False, indent=2)
    else:
        import io
        buf = io.StringIO()
        fieldnames = list(rows[0].keys()) if rows else [
            "id", "plate_no", "plate_display", "rec_score", "det_score",
            "camera", "image_path", "passed_at", "source", "direction",
        ]
        writer = csv.DictWriter(buf, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
        text = buf.getvalue()
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        print(f"已导出 {len(rows)} 条 -> {args.output}")
    else:
        print(text)
    return 0


def cmd_plate_pairs(args):
    """出入场配对统计：完整通行对、停留时长、当前在场车牌与异常。"""
    result = open_passage_store(args.backend, args.db).pair_stats(
        plate=normalize_plate(args.plate) if args.plate else None,
        camera=args.camera, direction=args.direction or None,
    )
    json_text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.format == "json":
        print(json_text)
    else:
        for p in result["pairs"]:
            print(f"{p['plate_display']:<10} {p['entry_at']} -> {p['exit_at']}  "
                  f"停留 {p['duration_sec']:>7.1f}s  {p['camera'] or '-'}")
        s = result["summary"]
        print(f"完整通行: {s['completed']} 对  平均停留: {s['avg_duration_sec']}s  "
              f"最长: {s['max_duration_sec']}s")
        if s["still_inside"] or s["orphan_exit"] or s["anomalies"]:
            print(f"未配对/异常: 在场 {s['still_inside']}  孤立出场 {s['orphan_exit']}  "
                  f"异常 {s['anomalies']}")
        inside = [u["plate_no"] for u in result["unmatched"]
                  if u["reason"] == "still_inside"]
        if inside:
            print("当前在场: " + ", ".join(inside))
    if args.output:
        Path(args.output).write_text(json_text, encoding="utf-8")
        print(f"已保存 JSON -> {args.output}")
    return 0


def cmd_plate_trace(args):
    """多卡口轨迹追踪：按时间顺序串起同一车牌经过的全部卡口。"""
    camera_map = None
    if args.check:
        path = args.distances
        if path is None:
            default = Path(__file__).parent / "camera_distances.json"
            path = default if default.is_file() else None
        if path is None:
            raise ValueError("启用 --check 需提供 --distances <卡口距离 JSON>，"
                             "或放置默认的 camera_distances.json")
        camera_map = CameraMap(path, road_factor=args.road_factor)
    result = open_passage_store(args.backend, args.db).trace_report(
        plate=normalize_plate(args.plate) if args.plate else None,
        camera=args.camera, min_cameras=args.min_cameras,
        camera_map=camera_map, max_speed_kmh=args.max_speed,
        min_speed_kmh=args.min_speed, road_factor=args.road_factor,
    )
    json_text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.format == "json":
        print(json_text)
    else:
        for t in result["traces"]:
            print(f"{t['plate_display']:<10} 经过 {t['visited_cameras']} 个卡口  "
                  f"{t['first_at']} ~ {t['last_at']}  跨度 {t['span_sec']}s")
            print("  路线: " + " -> ".join(c or "(未标注)" for c in t["cameras"]))
            for i, n in enumerate(t["nodes"], 1):
                gap = f"+{n['gap_sec']:.0f}s" if n["gap_sec"] is not None else "-"
                print(f"  {i}. {n['passed_at']}  {n['camera'] or '-':<10} "
                      f"{n['direction'] or 'auto':<4} {gap}")
        s = result["summary"]
        print(f"轨迹总数: {s['total_traces']}  跨卡口(≥2): {s['cross_camera']}  "
              f"平均卡口数: {s['avg_cameras']}  最多: {s['max_cameras']}")
        if s["by_camera"]:
            print("卡口出现次数: " + ", ".join(f"{k} {v}" for k, v in s["by_camera"].items()))
        if "checks" in result:
            c = result["checks"]
            print(f"时空校验: 检查 {c['checked_segments']} 段  异常 {len(c['anomalies'])} 处 "
                  f"(速度阈值 {c['min_speed_kmh']}~{c['max_speed_kmh']} km/h)")
            for a in c["anomalies"]:
                extra = (f" {a['distance_km']}km / {a['gap_sec']}s = {a['speed_kmh']}km/h"
                         if "speed_kmh" in a else "")
                print(f"  [{a['reason']}] {a['plate_no']} {a['from']} -> {a['to']}{extra}")
    if args.output:
        Path(args.output).write_text(json_text, encoding="utf-8")
        print(f"已保存 JSON -> {args.output}")
    return 0


def cmd_plate_alert(args):
    """轨迹异常告警：校验后分发到日志 / Webhook / 邮件。"""
    import alert_notify as an
    path = args.distances
    if path is None:
        default = Path(__file__).parent / "camera_distances.json"
        path = default if default.is_file() else None
    if path is None:
        raise ValueError("轨迹校验需提供 --distances <卡口距离 JSON>，"
                         "或放置默认的 camera_distances.json")
    cmap = CameraMap(path, road_factor=args.road_factor)
    rows = open_passage_store(args.backend, args.db).list_passages(order="oldest", limit=500)
    report = build_trace_report(rows, camera_map=cmap, max_speed_kmh=args.max_speed,
                                min_speed_kmh=args.min_speed, road_factor=args.road_factor)
    display = {r["plate_no"]: r["plate_display"] for r in rows}
    alerts = an.filter_alerts(
        an.build_alerts(report["checks"],
                        detected_at=datetime.now().isoformat(timespec="seconds"),
                        plate_display=display),
        min_severity=args.min_severity,
    )
    notifiers = an.build_notifiers(args, dry_run=args.dry_run)
    dispatch = an.dispatch_alerts(alerts, notifiers, dry_run=args.dry_run)
    if args.format == "json":
        print(json.dumps({"alerts": [a.to_dict() for a in alerts],
                          "dispatch": dispatch}, ensure_ascii=False, indent=2))
    else:
        counts = {}
        for a in alerts:
            counts[a.severity] = counts.get(a.severity, 0) + 1
        print(f"告警 {len(alerts)} 条 " + " ".join(f"{k} {v}" for k, v in sorted(counts.items())))
        for a in alerts:
            print(f"  [{a.severity}] {a.message}")
        ch = ", ".join(f"{c['name']}={c['sent']}" for c in dispatch["channels"])
        print(f"通道: {ch or '(预演未发送)'}")
    return 0


def cmd_plate_health(args):
    """卡口设备健康监控：统计活跃度与识别质量，并按配置分发告警。"""
    import alert_notify as an
    import plate_health as ph
    rows = open_passage_store(args.backend, args.db).list_passages(order="oldest", limit=500)
    report = ph.build_health_report(
        rows, now=args.now, silence_threshold_hours=args.silence_hours,
        low_score=args.low_score, low_score_rate=args.low_score_rate,
        min_passages=args.min_passages,
    )
    alerts = ph.health_to_alerts(report, detected_at=datetime.now().isoformat(timespec="seconds"))
    if args.min_severity == "critical":
        alerts = [a for a in alerts if a.severity == "critical"]
    notifiers = an.build_notifiers(args, dry_run=args.dry_run)
    dispatch = an.dispatch_alerts(alerts, notifiers, subject="卡口设备健康告警")
    if args.format == "json":
        print(json.dumps({"health": report, "alerts": [a.to_dict() for a in alerts],
                          "dispatch": dispatch}, ensure_ascii=False, indent=2))
    else:
        for c in report["cameras"]:
            print(f"{c['camera']:<10} status={c['status']:<8} 抓拍={c['total']:>3}  "
                  f"均分={c['avg_rec_score']:.3f} 低分率={c['low_score_rate']:.0%}  "
                  f"最近={c['last_seen'] or '-'} 静默={c['silence_hours']}h")
        s = report["summary"]
        print(f"卡口总数: {s['total_cameras']}  正常: {s['healthy']}  "
              f"警告: {s['warning']}  异常: {s['critical']}")
        for a in alerts:
            print(f"  [{a.severity}] {a.message}")
        ch = ", ".join(f"{c['name']}={c['sent']}" for c in dispatch["channels"])
        print(f"通道: {ch or '(预演未发送)'}")
    return 0


def add_alert_arguments(parser):
    """给告警类子命令挂载通用分发参数（日志 / Webhook / 邮件）。"""
    parser.add_argument("--format", default="table", choices=["table", "json"])
    parser.add_argument("--dry-run", action="store_true", help="只构造告警与载荷，不实际发送")
    parser.add_argument("--webhook", default=None, help="Webhook URL（或 ALERT_WEBHOOK_URL）")
    parser.add_argument("--webhook-token", default=None,
                         help="Bearer token（或 ALERT_WEBHOOK_TOKEN）")
    parser.add_argument("--email", default=None,
                         help="收件人，逗号分隔（或 ALERT_EMAIL_TO）")
    parser.add_argument("--smtp-host", default=None, help="SMTP 主机（或 ALERT_SMTP_HOST）")
    parser.add_argument("--smtp-port", type=int, default=587)
    parser.add_argument("--smtp-user", default=None, help="SMTP 用户（或 ALERT_SMTP_USER）")
    parser.add_argument("--smtp-password", default=None,
                         help="SMTP 密码（或 ALERT_SMTP_PASSWORD）")
    parser.add_argument("--email-from", default=None, help="发件人（或 ALERT_EMAIL_FROM）")
    parser.add_argument("--smtp-no-tls", action="store_true", help="禁用 STARTTLS（仅本地测试）")


def build_parser():
    parser = argparse.ArgumentParser(prog="bookctl", description="书籍采集与检索命令行工具")
    parser.add_argument("--db", default=str(DEFAULT_DB), help="SQLite 数据库路径")
    parser.add_argument("--backend", default=None, choices=["sqlite", "mysql"],
                        help="存储后端，默认读 BOOKCTL_DB_BACKEND，否则 sqlite")
    parser.add_argument("--log-level", default="INFO",
                        choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    sub = parser.add_subparsers(dest="command", required=True)

    p_crawl = sub.add_parser("crawl", help="抓取书目并入库")
    p_crawl.add_argument("--pages", type=int, default=2, help="最多翻几页")
    p_crawl.add_argument("--limit", type=int, default=20, help="最多抓几本")
    p_crawl.add_argument("--retries", type=int, default=3)
    p_crawl.add_argument("--timeout", type=float, default=5)
    p_crawl.add_argument("--interval", type=float, default=0.2)
    p_crawl.add_argument("--proxy-list", default=None, help="逗号分隔的代理列表")
    p_crawl.add_argument("--proxy-backend", default=None, choices=["env", "redis"],
                         help="代理来源，默认读 BOOKCTL_PROXY_BACKEND，否则 env")
    p_crawl.add_argument("--clear", action="store_true", help="入库前清空旧数据")
    p_crawl.add_argument("--offline", action="store_true", help="使用内置样例，不联网")
    p_crawl.set_defaults(func=cmd_crawl)

    p_list = sub.add_parser("list", help="按条件列出书目")
    p_list.add_argument("--category", default=None)
    p_list.add_argument("--min-price", type=float, default=None)
    p_list.add_argument("--max-price", type=float, default=None)
    p_list.add_argument("--order", default="title", choices=["title", "price", "newest"])
    p_list.set_defaults(func=cmd_list)

    p_search = sub.add_parser("search", help="关键词检索")
    p_search.add_argument("keyword")
    p_search.set_defaults(func=cmd_search)

    p_stats = sub.add_parser("stats", help="统计信息")
    p_stats.set_defaults(func=cmd_stats)

    p_export = sub.add_parser("export", help="导出 JSON / CSV")
    p_export.add_argument("--format", default="json", choices=["json", "csv"])
    p_export.add_argument("--output", default=None)
    p_export.set_defaults(func=cmd_export)

    p_capture = sub.add_parser("plate-capture", help="识别图片中的车牌并记入通行台账")
    p_capture.add_argument("--image", default=None, help="单张图片路径")
    p_capture.add_argument("--dir", default=None, help="批量识别整个目录")
    p_capture.add_argument("--camera", default="", help="卡口/位置名称")
    p_capture.add_argument("--direction", default="", choices=["in", "out"],
                           help="入场/出场方向；不填则由配对统计按时间交替推断")
    p_capture.add_argument("--min-text-score", type=float, default=0.3)
    p_capture.set_defaults(func=cmd_plate_capture)

    p_plist = sub.add_parser("plate-list", help="查询通行台账")
    p_plist.add_argument("--plate", default=None, help="按车牌号模糊检索（忽略分隔符）")
    p_plist.add_argument("--camera", default=None)
    p_plist.add_argument("--direction", default=None, choices=["in", "out"])
    p_plist.add_argument("--order", default="newest",
                         choices=["newest", "oldest", "plate"])
    p_plist.add_argument("--limit", type=int, default=100)
    p_plist.set_defaults(func=cmd_plate_list)

    sub.add_parser("plate-stats", help="通行台账统计").set_defaults(func=cmd_plate_stats)

    p_pairs = sub.add_parser("plate-pairs", help="出入场配对与停留时长统计")
    p_pairs.add_argument("--plate", default=None, help="按车牌号模糊检索（忽略分隔符）")
    p_pairs.add_argument("--camera", default=None)
    p_pairs.add_argument("--direction", default=None, choices=["in", "out"])
    p_pairs.add_argument("--format", default="table", choices=["table", "json"])
    p_pairs.add_argument("--output", default=None, help="将 JSON 结果保存到文件")
    p_pairs.set_defaults(func=cmd_plate_pairs)

    p_trace = sub.add_parser("plate-trace", help="多卡口轨迹追踪（按车牌跨卡口串联）")
    p_trace.add_argument("--plate", default=None, help="按车牌号模糊检索（忽略分隔符）")
    p_trace.add_argument("--camera", default=None,
                         help="只保留经过该卡口的轨迹，不截断其其他节点")
    p_trace.add_argument("--min-cameras", type=int, default=1,
                         help="至少经过几个不同卡口才输出（默认 1）")
    p_trace.add_argument("--format", default="table", choices=["table", "json"])
    p_trace.add_argument("--output", default=None, help="将 JSON 结果保存到文件")
    p_trace.add_argument("--check", action="store_true",
                         help="启用时空一致性校验（距离/耗时 → 速度，识别瞬移）")
    p_trace.add_argument("--distances", default=None,
                         help="卡口距离 JSON；启用 --check 时默认加载 camera_distances.json")
    p_trace.add_argument("--max-speed", type=float, default=180.0,
                         help="速度上限 km/h，超过判为 teleport（默认 180）")
    p_trace.add_argument("--min-speed", type=float, default=1.0,
                         help="速度下限 km/h，低于判为 too_slow（默认 1）")
    p_trace.add_argument("--road-factor", type=float, default=1.3,
                         help="经纬度直线距离绕行系数（默认 1.3）")
    p_trace.set_defaults(func=cmd_plate_trace)

    p_alert = sub.add_parser("plate-alert", help="轨迹异常告警与通知（日志/Webhook/邮件）")
    p_alert.add_argument("--distances", default=None,
                         help="卡口距离 JSON；省略时默认加载 camera_distances.json")
    p_alert.add_argument("--max-speed", type=float, default=180.0)
    p_alert.add_argument("--min-speed", type=float, default=1.0)
    p_alert.add_argument("--road-factor", type=float, default=1.3)
    p_alert.add_argument("--min-severity", default="warning",
                         choices=["warning", "critical"])
    add_alert_arguments(p_alert)
    p_alert.set_defaults(func=cmd_plate_alert)

    p_health = sub.add_parser("plate-health", help="卡口设备健康监控（活跃度/识别质量告警）")
    p_health.add_argument("--now", default=None,
                          help="评估基准时刻 ISO 格式（默认当前时间，便于离线复现静默）")
    p_health.add_argument("--silence-hours", type=float, default=24.0,
                          help="静默告警阈值小时（默认 24）")
    p_health.add_argument("--low-score", type=float, default=0.7,
                          help="低分识别阈值（默认 0.7）")
    p_health.add_argument("--low-score-rate", type=float, default=0.5,
                          help="低分率告警阈值（默认 0.5）")
    p_health.add_argument("--min-passages", type=int, default=3,
                          help="低分率告警所需最少样本数（默认 3）")
    p_health.add_argument("--min-severity", default="warning",
                          choices=["warning", "critical"])
    add_alert_arguments(p_health)
    p_health.set_defaults(func=cmd_plate_health)

    p_pexport = sub.add_parser("plate-export", help="导出通行台账 JSON / CSV")
    p_pexport.add_argument("--format", default="json", choices=["json", "csv"])
    p_pexport.add_argument("--output", default=None)
    p_pexport.set_defaults(func=cmd_plate_export)

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(args.log_level)
    try:
        return args.func(args)
    except (RuntimeError, ValueError) as e:
        LOGGER.error("%s", e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
