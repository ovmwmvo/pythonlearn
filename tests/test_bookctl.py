"""第 4 周综合工具：bookctl.py 的单元与端到端测试（全程离线）。"""
import csv
import io
import json

import pytest
import requests

import bookctl as bc


@pytest.fixture
def store(tmp_path):
    s = bc.BookStore(tmp_path / "books.db")
    s.upsert_many(bc.BookCrawler.offline_books())
    return s


def test_proxy_pool_round_robin_and_remove(monkeypatch):
    monkeypatch.setenv("PROXY_LIST", " 1.1.1.1:8080 , , 2.2.2.2:8080 ")
    pool = bc.ProxyPool.load()
    assert len(pool) == 2
    assert pool.get()["http"] == "1.1.1.1:8080"
    pool.mark_failed({"http": "1.1.1.1:8080"})
    assert len(pool) == 1
    assert pool.get()["http"] == "2.2.2.2:8080"


def test_upsert_is_idempotent(store):
    before = store.stats()["total"]
    store.upsert_many(bc.BookCrawler.offline_books())
    assert store.stats()["total"] == before
    # 同 url 但价格变化 -> 更新而非新增
    sample = bc.BookCrawler.offline_books()[0]
    changed = bc.Book(sample.title, 99.99, sample.category, sample.description,
                      sample.url, sample.crawled_at)
    store.upsert_many([changed])
    assert store.stats()["total"] == before
    assert store.list_books(category="Poetry")[0]["price"] == 99.99


def test_list_filters_and_order(store):
    assert len(store.list_books(min_price=50)) == 4
    assert len(store.list_books(max_price=50)) == 1
    assert len(store.list_books(category="Fiction")) == 2  # Fiction + Historical Fiction
    prices = [r["price"] for r in store.list_books(order="price")]
    assert prices == sorted(prices)


def test_search_and_stats(store):
    hits = store.search("history")
    assert len(hits) == 1
    assert "Sapiens" in hits[0]["title"]
    s = store.stats()
    assert s["total"] == 5
    assert s["min_price"] == 47.82
    assert s["max_price"] == 54.23
    assert len(s["categories"]) == 5


def test_crawler_get_status_retries_and_records(monkeypatch):
    crawler = bc.BookCrawler(retries=3, interval=0, pool=bc.ProxyPool(["9.9.9.9:8080"]))
    calls = []

    def fake_get(url, **kwargs):
        calls.append(url)
        raise requests.ConnectionError("offline")

    monkeypatch.setattr(crawler.session, "get", fake_get)
    assert crawler.get_status("http://example.invalid/") is None
    assert len(calls) == 3
    assert crawler.stats == {"ok": 0, "failed": 1}
    assert crawler.errors == ["http://example.invalid/"]
    assert len(crawler.pool) == 0


def test_parse_index_and_detail(monkeypatch):
    INDEX = """
    <html><body>
      <article class="product_pod">
        <h3><a href="catalogue/a.html" title="Book A">Book A</a></h3>
        <p class="price_color">£51.77</p>
      </article>
      <li class="next"><a href="catalogue/page-2.html">next</a></li>
    </body></html>
    """
    DETAIL = """
    <html><body>
      <ul class="breadcrumb"><li><a href="#">Books</a></li>
        <li><a href="#">Poetry</a></li></ul>
      <h1>Book A</h1>
      <p class="price_color">£51.77</p>
      <div id="product_description"></div><p>A nice book.</p>
    </body></html>
    """
    crawler = bc.BookCrawler(pool=bc.ProxyPool([]))

    class Resp:
        def __init__(self, html):
            self.text = html
            self.apparent_encoding = "utf-8"

    monkeypatch.setattr(crawler, "get_status", lambda url: Resp(INDEX if url == bc.BASE_URL else DETAIL))
    links = crawler.parse_index(bc.BASE_URL)
    assert links == [("Book A", "http://books.toscrape.com/catalogue/a.html")]
    book = crawler.parse_detail(links[0][1])
    assert book.title == "Book A"
    assert book.price == 51.77
    assert book.category == "Poetry"
    assert book.description == "A nice book."


def test_cli_offline_workflow(tmp_path, capsys):
    db = str(tmp_path / "cli.db")
    assert bc.main(["--db", db, "--log-level", "WARNING", "crawl", "--offline"]) == 0
    assert "完成：5 本" in capsys.readouterr().out

    assert bc.main(["--db", db, "list", "--min-price", "50"]) == 0
    out = capsys.readouterr().out
    assert "共 4 本" in out

    assert bc.main(["--db", db, "search", "history"]) == 0
    assert "命中 1 本" in capsys.readouterr().out

    assert bc.main(["--db", db, "stats"]) == 0
    assert "总数: 5" in capsys.readouterr().out

    assert bc.main(["--db", db, "export", "--format", "json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert len(data) == 5

    assert bc.main(["--db", db, "export", "--format", "csv"]) == 0
    rows = list(csv.DictReader(io.StringIO(capsys.readouterr().out)))
    assert len(rows) == 5


def test_cli_export_to_file(tmp_path, capsys):
    db = str(tmp_path / "cli.db")
    out = tmp_path / "books.json"
    bc.main(["--db", db, "--log-level", "WARNING", "crawl", "--offline"])
    capsys.readouterr()
    assert bc.main(["--db", db, "export", "--format", "json", "--output", str(out)]) == 0
    assert len(json.loads(out.read_text(encoding="utf-8"))) == 5


def test_cli_rejects_unknown_command():
    with pytest.raises(SystemExit):
        bc.main(["unknown"])
