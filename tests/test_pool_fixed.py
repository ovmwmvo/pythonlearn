"""第 7 课：Day02 连接池 bug 修复版。

用假 PooledDB 完全离线测试，不依赖真实 MySQL，却能证明
"池对象被全体实例共享"这个核心修复确实生效。
"""
import pytest

import pool_fixed
from pool_fixed import Config, MyPymysqlPool


class FakeCursor:
    def execute(self, sql, param=None):
        return 1

    def fetchall(self):
        return [{"v": "8.0.46"}]

    def close(self):
        pass


class FakeConn:
    def cursor(self):
        return FakeCursor()

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


class FakePooledDB:
    created = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        FakePooledDB.created.append(self)

    def connection(self):
        return FakeConn()


@pytest.fixture(autouse=True)
def fake_pool(monkeypatch):
    MyPymysqlPool._MyPymysqlPool__pool = None
    FakePooledDB.created.clear()
    monkeypatch.setattr(pool_fixed, "PooledDB", FakePooledDB)
    monkeypatch.setenv("MALL_DB_PASSWORD", "test-only-pwd")
    yield
    MyPymysqlPool._MyPymysqlPool__pool = None


def test_config_requires_password(monkeypatch):
    monkeypatch.delenv("MALL_DB_PASSWORD", raising=False)
    with pytest.raises(RuntimeError, match="MALL_DB_PASSWORD"):
        Config.get_content()


def test_config_reads_env_overrides(monkeypatch):
    monkeypatch.setenv("MALL_DB_HOST", "127.0.0.1")
    monkeypatch.setenv("MALL_DB_PORT", "3307")
    conf = Config.get_content()
    assert conf["host"] == "127.0.0.1"
    assert conf["port"] == 3307
    assert conf["user"] == "mall_server"
    assert conf["password"] == "test-only-pwd"


def test_pool_shared_between_instances():
    """回归 Day02 的 bug：__pool 必须是类属性，不能每次重建。"""
    a = MyPymysqlPool()
    b = MyPymysqlPool()
    assert a.get_pool() is b.get_pool()
    assert len(FakePooledDB.created) == 1     # 只建了一个池，而不是两个
    assert FakePooledDB.created[0].kwargs["creator"] is pool_fixed.pymysql


def test_get_all_and_dispose():
    a = MyPymysqlPool()
    assert a.getAll("SELECT VERSION() AS v") == [{"v": "8.0.46"}]
    a.dispose(commit=False)
    a.dispose()
