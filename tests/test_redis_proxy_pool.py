"""Day24 Redis 现代版对照的离线测试。

用内存假客户端替代真实 Redis 服务：无需启动 redis-server、零新依赖，
并故意不实现 `hmset` —— 一旦代码回退到废弃 API 就会直接失败。
"""
import redis
import pytest

import bookctl
import redis_proxy_pool as rpp
from redis_proxy_pool import RedisConnection, RedisProxyPool, config_from_env, demo_modern_apis, probe


class InMemoryRedis:
    """只实现 redis-py 8.x 的现代命令；`hmset` 故意不提供。"""

    def __init__(self):
        self.data = {}
        self.expires = {}
        self.expire_calls = []
        self.pings = 0

    def _typed(self, name, kind):
        entry = self.data.get(name)
        if entry is None:
            entry = (kind, {"str": "", "hash": {}, "list": [], "set": set(), "zset": {}}[kind])
            self.data[name] = entry
        assert entry[0] == kind, f"WRONGTYPE: {name} is {entry[0]}, expected {kind}"
        return entry[1]

    def ping(self):
        self.pings += 1
        return True

    def info(self, section=None):
        return {"redis_version": "7.2.0-fake"}

    def set(self, name, value, ex=None, px=None, nx=False, xx=False):
        exists = name in self.data
        if nx and exists:
            return None
        if xx and not exists:
            return None
        self.data[name] = ("str", str(value))
        if ex is not None:
            self.expires[name] = ex
            self.expire_calls.append((name, ex))
        return True

    def get(self, name):
        entry = self.data.get(name)
        if entry is None or entry[0] != "str":
            return None
        return entry[1]

    def delete(self, *names):
        n = 0
        for name in names:
            if name in self.data:
                del self.data[name]
                self.expires.pop(name, None)
                n += 1
        return n

    def expire(self, name, seconds):
        self.expire_calls.append((name, seconds))
        if name not in self.data:
            return False
        self.expires[name] = seconds
        return True

    def hset(self, name, key=None, value=None, mapping=None):
        mapping = dict(mapping or {})
        if key is not None:
            mapping[key] = value
        store = self._typed(name, "hash")
        added = 0
        for k, v in mapping.items():
            if k not in store:
                added += 1
            store[k] = str(v)
        return added

    def hsetnx(self, name, key, value):
        store = self._typed(name, "hash")
        if key in store:
            return 0
        store[key] = str(value)
        return 1

    def hgetall(self, name):
        store = self._typed(name, "hash")
        return dict(store)

    def rpush(self, name, *values):
        store = self._typed(name, "list")
        store.extend(str(v) for v in values)
        return len(store)

    def lrange(self, name, start, end):
        store = self._typed(name, "list")
        return store[start:] if end == -1 else store[start:end + 1]

    def sadd(self, name, *values):
        store = self._typed(name, "set")
        before = len(store)
        store.update(str(v) for v in values)
        return len(store) - before

    def srem(self, name, *values):
        store = self._typed(name, "set")
        before = len(store)
        store.difference_update(str(v) for v in values)
        return before - len(store)

    def smembers(self, name):
        return set(self._typed(name, "set"))

    def sismember(self, name, value):
        return str(value) in self._typed(name, "set")

    def zadd(self, name, mapping, nx=False):
        store = self._typed(name, "zset")
        added = 0
        for member, score in mapping.items():
            if nx and member in store:
                continue
            if member not in store:
                added += 1
            store[member] = float(score)
        return added

    def zincrby(self, name, amount, value):
        store = self._typed(name, "zset")
        score = store.get(value, 0.0) + amount
        store[value] = float(score)
        return float(score)

    def zrem(self, name, *values):
        store = self._typed(name, "zset")
        before = len(store)
        for v in values:
            store.pop(v, None)
        return before - len(store)

    def zrange(self, name, start, end, withscores=False):
        store = self._typed(name, "zset")
        ordered = sorted(store.items(), key=lambda kv: (kv[1], kv[0]))
        if end == -1:
            selected = ordered[start:]
        else:
            selected = ordered[start:end + 1]
        if withscores:
            return selected
        return [k for k, _ in selected]


@pytest.fixture
def fake_redis():
    return InMemoryRedis()


@pytest.fixture(autouse=True)
def reset_pool():
    RedisConnection.reset()
    yield
    RedisConnection.reset()


def test_config_from_env_defaults(monkeypatch):
    for key in ("MALL_REDIS_HOST", "MALL_REDIS_PORT", "MALL_REDIS_DB", "MALL_REDIS_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    cfg = config_from_env()
    assert cfg["host"] == "127.0.0.1"
    assert cfg["port"] == 6379
    assert cfg["db"] == 0
    assert cfg["decode_responses"] is True
    assert "password" not in cfg  # 无密码实例不能传 password=''


def test_config_from_env_overrides_and_validation(monkeypatch):
    monkeypatch.setenv("MALL_REDIS_HOST", "10.0.0.8")
    monkeypatch.setenv("MALL_REDIS_PORT", "6380")
    monkeypatch.setenv("MALL_REDIS_DB", "3")
    monkeypatch.setenv("MALL_REDIS_PASSWORD", "s3cr3t")
    cfg = config_from_env()
    assert (cfg["host"], cfg["port"], cfg["db"], cfg["password"]) == ("10.0.0.8", 6380, 3, "s3cr3t")
    monkeypatch.setenv("MALL_REDIS_PORT", "not-a-port")
    with pytest.raises(ValueError, match="MALL_REDIS_PORT"):
        config_from_env()


def test_connection_pool_reuse(monkeypatch):
    created = []

    class FakePool(redis.ConnectionPool):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            created.append(self)

        def disconnect(self):
            pass

    monkeypatch.setattr(rpp.redis, "ConnectionPool", FakePool)
    a = RedisConnection.get_client({"host": "127.0.0.1", "port": 6379, "db": 0})
    b = RedisConnection.get_client({"host": "127.0.0.1", "port": 6379, "db": 0})
    assert a.connection_pool is b.connection_pool is created[0]
    assert len(created) == 1
    c = RedisConnection.get_client({"host": "127.0.0.1", "port": 6379, "db": 1})
    assert c.connection_pool is not a.connection_pool and len(created) == 2
    RedisConnection.reset()
    RedisConnection.get_client({"host": "127.0.0.1", "port": 6379, "db": 1})
    assert len(created) == 3


def test_no_day24_hardcoded_credentials_or_deprecated_api():
    # 只检查可执行代码，文档表格与注释里允许引用旧代码的错误写法作对照说明
    with open(rpp.__file__, encoding="utf-8") as f:
        code = "\n".join(line for line in f
                         if not line.lstrip().startswith(("#", "|")))
    assert "192.168.50.23" not in code
    assert "landray123" not in code
    assert "hmset(" not in code


def test_demo_modern_apis(fake_redis):
    # 假客户端没有 hmset；若调用了废弃 API 这里会 AttributeError
    assert not hasattr(fake_redis, "hmset")
    result = demo_modern_apis(fake_redis)
    assert result["string"] == "hello"
    assert result["hash"] == {"k1": "v1-updated", "k2": "v2", "k3": "v3"}
    assert result["list"] == ["a", "b", "c"]
    assert result["set"] == ["m1", "m2"]
    assert result["zset"] == [("p1", 0), ("p2", 2)]
    assert ("demo:str", 60) in fake_redis.expire_calls
    assert not any(k.startswith("demo:") for k in fake_redis.data)  # finally 清理


def test_proxy_pool_round_robin_and_idempotent_add(fake_redis):
    pool = RedisProxyPool(fake_redis, max_failures=3)
    assert pool.get() is None
    assert pool.add(["1.1.1.1:80", "2.2.2.2:80"]) == 2
    pool.mark_failed("1.1.1.1:80")
    assert pool.add(["1.1.1.1:80", "3.3.3.3:80"]) == 2
    # 重复 add 不重置已有代理的失败分
    assert pool.snapshot()["available"] == {"1.1.1.1:80": 1, "2.2.2.2:80": 0, "3.3.3.3:80": 0}
    # ZSET 按失败次数升序轮询：分数低的健康代理优先
    got = [pool.get()["http"] for _ in range(3)]
    assert got == ["2.2.2.2:80", "3.3.3.3:80", "1.1.1.1:80"]


def test_proxy_pool_mark_failed_blacklist_restore(fake_redis):
    pool = RedisProxyPool(fake_redis, max_failures=3)
    pool.add(["1.1.1.1:80", "2.2.2.2:80"])
    assert [pool.mark_failed("1.1.1.1:80") for _ in range(2)] == [1, 2]
    assert pool.get()["http"] == "2.2.2.2:80"  # 分数 0 优先；1.1.1.1 尚未摘除
    assert pool.mark_failed("1.1.1.1:80") == 3
    snap = pool.snapshot()
    assert "1.1.1.1:80" not in snap["available"]
    assert snap["blacklist"] == ["1.1.1.1:80"]
    assert pool.get()["http"] == "2.2.2.2:80"
    # 全进黑名单时返回 None（直连）
    [pool.mark_failed("2.2.2.2:80") for _ in range(3)]
    assert pool.get() is None
    pool.restore("1.1.1.1:80")
    assert pool.get()["http"] == "1.1.1.1:80"
    pool.clear()
    assert pool.snapshot() == {"available": {}, "blacklist": []}


def test_bookctl_proxy_pool_from_redis_and_callback(fake_redis):
    rp = RedisProxyPool(fake_redis, max_failures=2)
    rp.add(["9.9.9.9:8080", "8.8.8.8:8080"])
    bp = bookctl.ProxyPool.from_redis(rp, on_failed=True)
    assert len(bp) == 2
    bp.mark_failed({"http": "9.9.9.9:8080"})
    assert rp.snapshot()["available"]["9.9.9.9:8080"] == 1
    bp.mark_failed({"http": "9.9.9.9:8080"})
    assert rp.snapshot()["blacklist"] == ["9.9.9.9:8080"]


def test_bookctl_cli_proxy_backend_redis(tmp_path, monkeypatch, fake_redis, capsys):
    rp = RedisProxyPool(fake_redis, max_failures=2)
    rp.add(["1.2.3.4:8080"])
    monkeypatch.setattr(RedisProxyPool, "from_env", classmethod(lambda cls: rp))

    def fake_crawl(self, max_pages=2, limit=20, start_url=None):
        self.pool.mark_failed({"http": "1.2.3.4:8080"})
        self.pool.mark_failed({"http": "1.2.3.4:8080"})
        return bookctl.BookCrawler.offline_books()

    monkeypatch.setattr(bookctl.BookCrawler, "crawl", fake_crawl)
    monkeypatch.setenv("BOOKCTL_PROXY_BACKEND", "redis")
    code = bookctl.main(["--db", str(tmp_path / "b.db"), "crawl"])
    assert code == 0
    assert rp.snapshot()["blacklist"] == ["1.2.3.4:8080"]
    assert "完成：5 本" in capsys.readouterr().out


def test_probe_success_and_failure_diagnostic(fake_redis, monkeypatch):
    assert probe(fake_redis) == {"pong": True, "version": "7.2.0-fake"}

    class Broken(InMemoryRedis):
        def ping(self):
            raise redis.ConnectionError("Connection refused")

    with pytest.raises(RuntimeError, match="请确认 Redis 已启动"):
        probe(Broken())


def test_cli_subcommands(fake_redis, monkeypatch, capsys):
    monkeypatch.setattr(RedisConnection, "get_client", classmethod(lambda cls, config=None: fake_redis))
    assert rpp.main(["probe"]) == 0
    assert "Redis OK" in capsys.readouterr().out
    assert rpp.main(["demo"]) == 0
    assert "'hash'" in capsys.readouterr().out
    assert rpp.main(["add", "1.1.1.1:80,2.2.2.2:80"]) == 0
    assert "已写入 2 个代理" in capsys.readouterr().out
    assert rpp.main(["mark-failed", "1.1.1.1:80"]) == 0
    assert rpp.main(["list"]) == 0
    out = capsys.readouterr().out
    assert "1.1.1.1:80" in out and "1" in out
    assert rpp.main(["restore", "1.1.1.1:80"]) == 0
    assert rpp.main(["clear"]) == 0
