"""bookctl_api 的真实 HTTP 端到端测试（仅绑定 127.0.0.1 临时端口，全离线）。"""
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

import bookctl
import bookctl_api


@pytest.fixture
def api(tmp_path):
    store = bookctl.BookStore(tmp_path / "api.db")
    store.upsert_many(bookctl.BookCrawler.offline_books())
    httpd = ThreadingHTTPServer(("127.0.0.1", 0),
                                bookctl_api.make_handler(store, token="secret"))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_port}", store
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=3)


def request_json(base, path, method="GET", data=None, headers=None):
    body = None
    hdrs = dict(headers or {})
    if data is not None:
        body = data if isinstance(data, bytes) else json.dumps(data).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(base + path, data=body, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=3) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8")), resp.headers
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8")), e.headers


def test_health_and_stats(api):
    base, _ = api
    status, payload, headers = request_json(base, "/health")
    assert status == 200
    assert payload["status"] == "ok" and payload["backend"] == "BookStore"
    assert payload["total"] == 5
    assert headers["Content-Type"].startswith("application/json")
    assert headers["Cache-Control"] == "no-store"

    status, stats, _ = request_json(base, "/stats")
    assert status == 200 and stats["total"] == 5
    assert "categories" in stats and stats["min_price"] <= stats["max_price"]


def test_books_list_pagination_and_filter(api):
    base, _ = api
    status, data, _ = request_json(base, "/books?order=price&limit=2&offset=1")
    assert status == 200
    assert data["total"] == 5 and data["limit"] == 2 and data["offset"] == 1
    assert len(data["items"]) == 2
    prices = [r["price"] for r in data["items"]]
    assert prices == sorted(prices)

    _, filtered, _ = request_json(base, "/books?min_price=50&category=History")
    assert all(r["price"] >= 50 and "History" in r["category"] for r in filtered["items"])
    assert filtered["total"] >= 1


def test_books_invalid_params_return_400(api):
    base, _ = api
    for path in ("/books?order=price;DROP+TABLE+books",
                 "/books?min_price=abc", "/books?limit=1000", "/books?limit=-1"):
        status, data, _ = request_json(base, path)
        assert status == 400, path
        assert "error" in data


def test_books_search(api):
    base, _ = api
    status, data, _ = request_json(base, "/books/search?q=history")
    assert status == 200 and data["total"] >= 1
    status, _, _ = request_json(base, "/books/search?q=")
    assert status == 400


def test_book_detail_and_404(api):
    base, store = api
    first = store.list_books()[0]
    status, data, _ = request_json(base, f"/books/{first['id']}")
    assert status == 200 and data["item"]["title"] == first["title"]
    assert request_json(base, "/books/99999")[0] == 404
    assert request_json(base, "/books/abc")[0] == 404


def test_unknown_path_and_method_not_allowed(api):
    base, _ = api
    assert request_json(base, "/nope")[0] == 404
    assert request_json(base, "/books", method="PUT", data={})[0] == 405


def test_crawl_requires_token(api):
    base, _ = api
    assert request_json(base, "/crawl", method="POST", data={"offline": True})[0] == 401
    status, data, _ = request_json(
        base, "/crawl", method="POST", data={"offline": True},
        headers={"X-API-Key": "wrong"},
    )
    assert status == 401 and "写操作已禁用" in data["error"]


def test_crawl_with_token_is_idempotent(api):
    base, store = api
    for _ in range(2):
        status, data, _ = request_json(
            base, "/crawl", method="POST", data={"offline": True},
            headers={"X-API-Key": "secret"},
        )
        assert status == 200 and data == {"inserted": 5, "offline": True}
    assert store.stats()["total"] == 5  # 重复抓取不产生重复行


def test_post_bad_json(api):
    base, _ = api
    status, data, _ = request_json(
        base, "/crawl", method="POST", data=b"{not json",
        headers={"X-API-Key": "secret", "Content-Type": "application/json"},
    )
    assert status == 400 and "JSON" in data["error"]


def test_write_disabled_when_no_token(tmp_path):
    store = bookctl.BookStore(tmp_path / "no_token.db")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), bookctl_api.make_handler(store))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{httpd.server_port}"
        assert request_json(base, "/health")[0] == 200
        assert request_json(base, "/crawl", method="POST", data={"offline": True})[0] == 401
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=3)
