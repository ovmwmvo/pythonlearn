# practice/crawl_online.py
# 真网络版爬取入库闭环：分页 + 代理池 + logging，结构对齐 Day17/KuaiDaiLiOps.py
# 运行：.venv/Scripts/python.exe practice/crawl_online.py
# 代理可用 PROXY_LIST 环境变量或 practice/proxies.txt 注入（每行一个 ip:port）

import os
import time
import sqlite3
import logging
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from pool_fixed import MyPymysqlPool

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)

BASE = "http://books.toscrape.com/"
DB_FILE = Path(__file__).parent / "books.db"
PROXY_FILE = Path(__file__).parent / "proxies.txt"

DDL = """CREATE TABLE IF NOT EXISTS books (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    price TEXT,
    description TEXT
)"""
INSERT = "INSERT INTO books (title, price, description) VALUES(:title, :price, :description)"


class ProxyPool(object):
    """代理池：轮转取用、失败摘除；空池表示直连"""

    def __init__(self, proxies=None):
        self._available = list(proxies or [])
        self._idx = 0

    @classmethod
    def load(cls):
        raw = os.environ.get("PROXY_LIST", "")
        items = [p.strip() for p in raw.split(",") if p.strip()]
        if not items and PROXY_FILE.is_file():
            items = [line.strip() for line in PROXY_FILE.read_text(encoding="utf-8").splitlines()
                     if line.strip() and not line.startswith("#")]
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
            logger.warning("剔除失效代理 %s（剩余 %d）", raw, len(self._available))


class BookCrawler(object):
    def __init__(self):
        self.session = requests.session()
        self.timeout = 5
        self.retries = 3
        self.time_interval = 1
        self.pool = ProxyPool.load()
        self.headers = {
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.8",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                          "AppleWebKit/537.36 (KHTML, like Gecko) "
                          "Chrome/55.0.2883.87 Safari/537.36",
        }
        self.stats = {"ok": 0, "failed": 0}
        self.errors = []

    def get_status(self, url):
        for attempt in range(1, self.retries + 1):
            proxies = self.pool.get()
            try:
                response = self.session.get(
                    url=url,
                    headers=self.headers,
                    proxies=proxies,
                    timeout=self.timeout,
                )
                if response.status_code == 200:
                    response.encoding = response.apparent_encoding
                    return response
                logger.warning("status=%s url=%s (第%d次)", response.status_code, url, attempt)
            except requests.RequestException as e:
                logger.warning("%s url=%s proxy=%s (第%d次)",
                               type(e).__name__, url, proxies and proxies["http"], attempt)
                self.pool.mark_failed(proxies)
            if attempt < self.retries:
                time.sleep(self.time_interval)
        self.errors.append(url)
        return False

    def parse_pages(self, max_pages=2):
        """跟随 li.next > a 自动翻页，返回页面 URL 列表（对齐 Day17 的 parse_page）"""
        urls = []
        current = BASE
        while current and len(urls) < max_pages:
            urls.append(current)
            response = self.get_status(current)
            if not response:
                break
            soup = BeautifulSoup(response.text, "html.parser")
            next_a = soup.select_one("li.next > a")
            current = urljoin(current, next_a.get("href")) if next_a else None
        logger.info("分页 URL: %s", urls)
        return urls

    def parse_index_page(self, url):
        response = self.get_status(url)
        if not response:
            return []
        soup = BeautifulSoup(response.text, "html.parser")
        return [(a.get("title"), urljoin(url, a.get("href")))
                for a in soup.select("article.product_pod h3 > a")]

    def parse_detail(self, url):
        response = self.get_status(url)
        if not response:
            return None
        soup = BeautifulSoup(response.text, "html.parser")
        desc_tag = soup.select_one("#product_description")
        desc = desc_tag.find_next_sibling("p").get_text(strip=True) if desc_tag else ""
        return {
            "title": soup.select_one("h1").get_text(strip=True),
            "price": soup.select_one("p.price_color").get_text(strip=True),
            "description": desc,
        }

    def main(self, max_pages=2, limit=5):
        pages = self.parse_pages(max_pages)
        items = []
        for page in pages:
            items.extend(self.parse_index_page(page))
        if not items:
            logger.error("目录页获取失败，终止")
            return
        logger.info("共 %d 页 / %d 本，只取前 %d 本", len(pages), len(items), limit)

        conn = sqlite3.connect(DB_FILE)
        try:
            conn.execute("DROP TABLE IF EXISTS books")
            conn.execute(DDL)
            for title, url in items[:limit]:
                book = self.parse_detail(url)
                if book:
                    conn.execute(INSERT, book)
                    self.stats["ok"] += 1
                    logger.info("OK   %s  %s", book["title"], book["price"])
                else:
                    self.stats["failed"] += 1
                    logger.error("FAIL %s", title)
                time.sleep(self.time_interval)
            conn.commit()
        finally:
            conn.close()

        logger.info("汇总 成功=%d 失败=%d 代理池剩余=%d",
                    self.stats["ok"], self.stats["failed"], len(self.pool))
        for u in self.errors:
            logger.error("失败 URL: %s", u)

        conn = sqlite3.connect(DB_FILE)
        conn.row_factory = sqlite3.Row
        for r in conn.execute("SELECT id, title, price FROM books ORDER BY id"):
            logger.info("[%d] %s %s", r["id"], r["title"], r["price"])
        conn.close()


if __name__ == '__main__':
    crawler = BookCrawler()
    logger.info("代理池初始容量: %d", len(crawler.pool))
    crawler.main(max_pages=2, limit=5)

    if os.environ.get("MALL_DB_PASSWORD"):
        logger.info("附：MyPymysqlPool 真实 MySQL 验证")
        a = MyPymysqlPool()
        b = MyPymysqlPool()
        logger.info("池对象复用: %s", a.get_pool() is b.get_pool())
        logger.info("SELECT VERSION(): %s", a.getAll("SELECT VERSION() AS v"))
        a.dispose()
        b.dispose()
