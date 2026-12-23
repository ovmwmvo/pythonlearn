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
| dataclass、if __name__ 保护 | 第 5/6/8 课 |

用法示例：
    python bookctl.py crawl --pages 2 --limit 10
    python bookctl.py crawl --offline --db tmp.db
    python bookctl.py list --min-price 30 --order price
    python bookctl.py search python
    python bookctl.py stats
    python bookctl.py export --format json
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
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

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
    """代理轮转与失败摘除；空池表示直连（对照 Day17 的 proxies 配置）。"""

    def __init__(self, proxies=None):
        self._available = list(proxies or [])
        self._idx = 0

    @classmethod
    def load(cls, raw=None):
        text = raw if raw is not None else os.environ.get("PROXY_LIST", "")
        items = [p.strip() for p in text.split(",") if p.strip()]
        return cls(items)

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
    store = BookStore(args.db)
    if args.clear:
        store.clear()
        LOGGER.info("已清空旧数据")
    if args.offline:
        books = BookCrawler.offline_books()
        LOGGER.info("离线样例模式：%d 本", len(books))
    else:
        crawler = BookCrawler(retries=args.retries, timeout=args.timeout,
                              interval=args.interval, pool=ProxyPool.load(args.proxy_list))
        LOGGER.info("代理池初始容量: %d", len(crawler.pool))
        books = crawler.crawl(max_pages=args.pages, limit=args.limit)
        LOGGER.info("抓取统计: %s  失败URL: %d", crawler.stats, len(crawler.errors))
    n = store.upsert_many(books)
    LOGGER.info("写入/更新 %d 本到 %s", n, store.path)
    print(f"完成：{n} 本 -> {store.path}")
    return 0


def cmd_list(args):
    rows = BookStore(args.db).list_books(
        category=args.category, min_price=args.min_price,
        max_price=args.max_price, order=args.order,
    )
    for r in rows:
        print(f"{r['id']:>3}  {r['price']:>7.2f}  {r['category']:<22} {r['title']}")
    print(f"共 {len(rows)} 本")
    return 0


def cmd_search(args):
    rows = BookStore(args.db).search(args.keyword)
    for r in rows:
        print(f"{r['id']:>3}  {r['price']:>7.2f}  {r['title']}")
        if r["description"]:
            print(f"      {r['description'][:100]}")
    print(f"命中 {len(rows)} 本")
    return 0


def cmd_stats(args):
    s = BookStore(args.db).stats()
    print(f"总数: {s['total']}")
    print(f"价格: 最低 {s['min_price']} / 最高 {s['max_price']} / 平均 {s['avg_price']}")
    print(f"最近抓取: {s['last_crawled']}")
    print("分类分布:")
    for cat, n in s["categories"].items():
        print(f"  {cat:<24} {n}")
    return 0


def cmd_export(args):
    rows = BookStore(args.db).list_books(order="title")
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


def build_parser():
    parser = argparse.ArgumentParser(prog="bookctl", description="书籍采集与检索命令行工具")
    parser.add_argument("--db", default=str(DEFAULT_DB), help="SQLite 数据库路径")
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

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(args.log_level)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
