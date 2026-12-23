"""第 11/12 课：代理池轮转与摘除、超时重试与异常统计（全程离线，不真打网络）。"""
import requests

import crawl_online as co


def test_proxy_pool_round_robin():
    pool = co.ProxyPool(["1.1.1.1:8080", "2.2.2.2:8080"])
    assert [pool.get()["http"] for _ in range(3)] == [
        "1.1.1.1:8080", "2.2.2.2:8080", "1.1.1.1:8080",
    ]


def test_proxy_pool_mark_failed():
    pool = co.ProxyPool(["a:1", "b:2", "c:3"])
    pool.mark_failed({"http": "b:2"})
    assert len(pool) == 2
    assert pool.get()["http"] == "a:1"
    assert pool.get()["http"] == "c:3"
    pool.mark_failed(None)                    # 直连时无代理可摘除，不应报错


def test_proxy_pool_load_from_env(monkeypatch):
    monkeypatch.setenv("PROXY_LIST", " 1.1.1.1:8080 , , 2.2.2.2:8080 ")
    pool = co.ProxyPool.load()
    assert len(pool) == 2
    assert pool.get()["http"] == "1.1.1.1:8080"


def test_get_status_retries_and_removes_failed_proxy(monkeypatch):
    crawler = co.BookCrawler()
    crawler.retries = 3
    crawler.time_interval = 0
    crawler.pool = co.ProxyPool(["1.1.1.1:8080"])
    calls = []

    def fake_get(**kwargs):
        calls.append(kwargs)
        raise requests.ConnectionError("offline")

    monkeypatch.setattr(crawler.session, "get", fake_get)
    assert crawler.get_status("http://example.invalid/") is False
    assert len(calls) == 3                    # 重试 3 次
    assert crawler.errors == ["http://example.invalid/"]
    assert len(crawler.pool) == 0             # 失效代理被摘除


def test_get_status_success(monkeypatch):
    class Resp:
        status_code = 200
        apparent_encoding = "utf-8"
        text = "<html><a title='A Light in the Attic'>x</a></html>"

    crawler = co.BookCrawler()
    crawler.pool = co.ProxyPool([])
    monkeypatch.setattr(crawler.session, "get", lambda **kw: Resp())
    resp = crawler.get_status("http://example.invalid/")
    assert resp is not None and "A Light in the Attic" in resp.text
