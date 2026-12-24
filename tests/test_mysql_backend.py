"""第 5 周：bookctl.py 的 MySQL 后端离线测试。

用假 PooledDB 验证 SQL 方言、参数化与错误诊断，不依赖真实 MySQL 或建表权限。
"""
import pytest

import bookctl as bc


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=None):
        self.conn.calls.append(("execute", sql, params))
        self.conn.last_sql = sql
        self.conn.last_params = params

    def executemany(self, sql, params):
        self.conn.calls.append(("executemany", sql, params))
        self.conn.last_sql = sql
        self.conn.last_params = params

    def fetchall(self):
        if "GROUP BY category" in self.conn.last_sql:
            return [{"category": "Poetry", "n": 2}, {"category": "History", "n": 1}]
        return [{"id": 1, "title": "Book A", "price": 51.77,
                 "category": "Poetry", "description": "desc", "url": "offline/1",
                 "crawled_at": "2026-12-24T10:00:00"}]

    def fetchone(self):
        return {"total": 3, "min_p": 47.82, "max_p": 54.23,
                "avg_p": 51.27, "last": "2026-12-24T10:00:00"}

    def close(self):
        pass


class FakeConn:
    def __init__(self, pool):
        self.pool = pool
        self.calls = []
        self.last_sql = ""
        self.last_params = None

    def cursor(self, cursorclass=None):
        return FakeCursor(self)

    def commit(self):
        self.calls.append(("commit", None, None))

    def rollback(self):
        self.calls.append(("rollback", None, None))

    def close(self):
        pass


class FakePool:
    def __init__(self, error=None):
        self.connections = []
        self.error = error

    def connection(self):
        conn = FakeConn(self)
        self.connections.append(conn)
        if self.error is not None:
            conn.execute = None
            raise self.error
        return conn

    @property
    def calls(self):
        return [c for conn in self.connections for c in conn.calls]


def test_open_store_selects_backend(tmp_path, monkeypatch):
    monkeypatch.delenv("BOOKCTL_DB_BACKEND", raising=False)
    assert isinstance(bc.open_store("sqlite", tmp_path / "a.db"), bc.BookStore)
    monkeypatch.setenv("BOOKCTL_DB_BACKEND", "sqlite")
    assert isinstance(bc.open_store(db=tmp_path / "b.db"), bc.BookStore)
    with pytest.raises(ValueError, match="未知后端"):
        bc.open_store("oracle")


def test_mysql_schema_and_upsert(monkeypatch):
    monkeypatch.delenv("BOOKCTL_MYSQL_SKIP_DDL", raising=False)
    pool = FakePool()
    store = bc.MysqlBookStore(pool=pool)
    assert any("CREATE TABLE IF NOT EXISTS books" in sql for _, sql, _ in pool.calls)

    books = bc.BookCrawler.offline_books()[:2]
    assert store.upsert_many(books) == 2
    exec_calls = [(kind, sql, params) for kind, sql, params in pool.calls if kind == "executemany"]
    assert len(exec_calls) == 1
    _, sql, params = exec_calls[0]
    assert "%(title)s" in sql and ":title" not in sql       # pyformat 方言
    assert "ON DUPLICATE KEY UPDATE" in sql
    assert len(params) == 2


def test_mysql_list_filters_and_order_whitelist():
    pool = FakePool()
    store = bc.MysqlBookStore(pool=pool)
    rows = store.list_books(category="Fiction", min_price=40, max_price=60, order="price")
    assert len(rows) == 1
    sql, params = pool.connections[-1].last_sql, pool.connections[-1].last_params
    assert "category LIKE %(category)s" in sql
    assert "price >= %(min_price)s" in sql
    assert "ORDER BY price" in sql
    assert params == {"category": "%Fiction%", "min_price": 40, "max_price": 60}

    # 非法 order 必须回退到白名单默认值，不能拼接进 SQL
    store.list_books(order="price; DROP TABLE books")
    assert "ORDER BY title" in pool.connections[-1].last_sql
    assert "DROP" not in pool.connections[-1].last_sql


def test_mysql_search_stats_and_clear():
    pool = FakePool()
    store = bc.MysqlBookStore(pool=pool)
    assert len(store.search("history")) == 1
    assert "%(kw)s" in pool.connections[-1].last_sql
    assert pool.connections[-1].last_params == {"kw": "%history%"}

    s = store.stats()
    assert s["total"] == 3 and s["min_price"] == 47.82
    assert s["categories"] == {"Poetry": 2, "History": 1}

    store.clear()
    assert pool.connections[-1].last_sql.strip() == "DELETE FROM books"


def test_mysql_permission_error_is_friendly(monkeypatch):
    monkeypatch.delenv("BOOKCTL_MYSQL_SKIP_DDL", raising=False)
    err = Exception()
    err.args = (1142, "CREATE command denied")
    with pytest.raises(RuntimeError, match="schema_mysql.sql"):
        bc.MysqlBookStore(pool=FakePool(error=err))


def test_mysql_skip_ddl(monkeypatch):
    monkeypatch.setenv("BOOKCTL_MYSQL_SKIP_DDL", "1")
    pool = FakePool()
    bc.MysqlBookStore(pool=pool)
    assert not any("CREATE TABLE" in sql for _, sql, _ in pool.calls)


def test_cli_mysql_backend(monkeypatch, capsys):
    pool = FakePool()
    store = bc.MysqlBookStore(pool=pool)
    monkeypatch.setattr(bc, "open_store", lambda backend=None, db=None, mysql_pool=None: store)
    assert bc.main(["--backend", "mysql", "--log-level", "WARNING", "stats"]) == 0
    out = capsys.readouterr().out
    assert "总数: 3" in out
