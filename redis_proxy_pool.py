"""Day24 Redis 现代版对照：连接池、现代 API 与基于 ZSET 的代理池（第 6 周）。

对照原教程 `Day24/Predis.py`、`Day24/redis.py`、`Day24/spider.py` 的主要坑：

| # | Day24 原写法（2019 / redis-py 2.x~3.x） | 现代版修法（redis-py 5+/8.x） |
|---|---|---|
| 1 | 硬编码 `192.168.50.23`、`password="landray123"` | 全部走 `MALL_REDIS_*` 环境变量，默认值仅 localhost |
| 2 | `get_pool(cls, ...)` 带 `cls` 却不是类方法；`main()` 里又 `Redis(connection_pool=pool)` 包一层 | `RedisConnection.get_client()` 用类属性 `_pool` 复用，直接返回 client |
| 3 | `TestRedis.openRedis()` 没有 `return`，`r = self.openRedis()` 拿到 `None` | `from_env()` / `get_client()` 明确返回 redis.Redis 实例 |
| 4 | `hmset()` / `hmsetnx` 早已废弃，redis-py 5+ 直接 `AttributeError` | `hset(name, mapping={...})`、`mset(mapping={...})` |
| 5 | 用 LIST 存代理，无失败计数、无摘除与恢复 | ZSET 存"代理 -> 连续失败次数"，黑名单 SET 隔离坏代理 |
| 6 | `spider.py` 抓西刺代理（站点已关停）+ 死循环 + 写死代理 | 代理来源解耦：环境变量 `PROXY_LIST` 或本模块 Redis 池 |

对照 Java：≈ `LettuceConnectionFactory` + `StringRedisTemplate` + `ZSetOperations`，
序列化交给 redis-py 的 `decode_responses=True`，不再手动处理 `bytes`。

用法：
    python redis_proxy_pool.py probe                    # 探测本机 Redis（需已启动）
    python redis_proxy_pool.py demo                     # 现代数据结构 API 演示
    python redis_proxy_pool.py add 1.2.3.4:8080,5.6.7.8:80   # 写入代理池
    python redis_proxy_pool.py list                     # 查看可用代理与健康分
    python redis_proxy_pool.py mark-failed 1.2.3.4:8080 # 失败计数 + 超限摘除
"""
import argparse
import logging
import os
import sys

import redis

LOGGER = logging.getLogger("redis_proxy_pool")


def config_from_env(env=None):
    """从环境变量组装连接参数；凭据不落盘、不硬编码。

    对照 Spring Boot 的 `spring.data.redis.*` + 环境变量覆盖。
    """
    env = os.environ if env is None else env
    port_raw = env.get("MALL_REDIS_PORT", "6379")
    try:
        port = int(port_raw)
    except ValueError as exc:
        raise ValueError(f"MALL_REDIS_PORT 必须是整数: {port_raw!r}") from exc
    db_raw = env.get("MALL_REDIS_DB", "0")
    try:
        db = int(db_raw)
    except ValueError as exc:
        raise ValueError(f"MALL_REDIS_DB 必须是整数: {db_raw!r}") from exc

    cfg = {
        "host": env.get("MALL_REDIS_HOST", "127.0.0.1"),
        "port": port,
        "db": db,
        "decode_responses": True,
        "socket_connect_timeout": 2,
        "socket_timeout": 2,
        "health_check_interval": 30,
    }
    password = env.get("MALL_REDIS_PASSWORD")
    if password:  # 无密码实例不能传 password=''，否则报 AUTH 失败
        cfg["password"] = password
    return cfg


class RedisConnection:
    """复用 `redis.ConnectionPool` 的类属性单例（对照 pool_fixed.MyPymysqlPool.__pool）。"""

    _pool = None
    _pool_config = None

    @classmethod
    def get_client(cls, config=None):
        config = config_from_env() if config is None else dict(config)
        if cls._pool is None or cls._pool_config != config:
            # Day24/Predis.py 的问题：pool 建了却没被类持有，调用方还再包一层 Redis。
            cls._pool = redis.ConnectionPool(**config)
            cls._pool_config = config
        # 直接返回客户端，不再 redis.Redis(connection_pool=pool) 重复包装。
        return redis.Redis(connection_pool=cls._pool)

    @classmethod
    def reset(cls):
        """断开并清空池，供测试或配置热切换使用。"""
        if cls._pool is not None:
            cls._pool.disconnect()
        cls._pool = None
        cls._pool_config = None


class RedisProxyPool:
    """代理池：ZSET 记失败次数，超过阈值移入黑名单 SET。

    相比 Day17 的纯内存 ProxyPool，多进程/多机抓取可共享同一份代理健康状态。
    """

    def __init__(self, client=None, key_prefix="proxy", max_failures=3):
        self.client = client if client is not None else RedisConnection.get_client()
        self.zset_key = f"{key_prefix}:pool"
        self.blacklist_key = f"{key_prefix}:blacklist"
        self.max_failures = max_failures
        self._cursor = 0

    @classmethod
    def from_env(cls, **kwargs):
        return cls(client=RedisConnection.get_client(), **kwargs)

    def add(self, proxies, ttl=None):
        """写入代理列表；已存在时失败分保留（幂等，不重置健康度）。"""
        items = [p.strip() for p in proxies if p and p.strip()]
        for proxy in items:
            self.client.zadd(self.zset_key, {proxy: 0}, nx=True)
            self.client.srem(self.blacklist_key, proxy)
        if ttl is not None:
            self.client.expire(self.zset_key, ttl)
            self.client.expire(self.blacklist_key, ttl)
        return len(items)

    def all_proxies(self):
        """返回 [(代理, 失败次数), ...]，按失败次数升序。"""
        return list(self.client.zrange(self.zset_key, 0, -1, withscores=True))

    def get(self):
        """轮询取一个健康代理；与 bookctl.ProxyPool.get() 返回格式一致。"""
        rows = self.all_proxies()
        if not rows:
            return None
        available = [p for p, _ in rows if not self.client.sismember(self.blacklist_key, p)]
        if not available:
            return None
        proxy = available[self._cursor % len(available)]
        self._cursor += 1
        return {"http": proxy, "https": proxy}

    def mark_failed(self, proxy):
        """失败次数 +1；达到 max_failures 则摘除到黑名单。返回当前失败次数。"""
        if not proxy:
            return 0
        score = int(self.client.zincrby(self.zset_key, 1, proxy))
        if score >= self.max_failures:
            self.client.zrem(self.zset_key, proxy)
            self.client.sadd(self.blacklist_key, proxy)
            LOGGER.warning("代理 %s 连续失败 %d 次，已摘除", proxy, score)
        return score

    def restore(self, proxy):
        """人工恢复被摘除的代理，失败分清零。"""
        self.client.srem(self.blacklist_key, proxy)
        self.client.zadd(self.zset_key, {proxy: 0})

    def snapshot(self):
        return {
            "available": {p: int(score) for p, score in self.all_proxies()},
            "blacklist": sorted(self.client.smembers(self.blacklist_key)),
        }

    def clear(self):
        self.client.delete(self.zset_key, self.blacklist_key)


def demo_modern_apis(client, prefix="demo"):
    """演示 Day24/redis.py 涉及的数据结构，全部用 redis-py 8.x 现代写法。

    返回 dict 方便测试直接断言，而不是只 print。
    """
    s_key, h_key, l_key, set_key, z_key = (f"{prefix}:{k}" for k in
                                           ("str", "hash", "list", "set", "zset"))
    try:
        # string: ex 过期、nx 仅新建、xx 仅更新
        client.set(s_key, "hello", ex=60)
        client.set(s_key, "ignored", nx=True)   # 已存在，不覆盖
        first = client.get(s_key)

        # hash: hmset 在 redis-py 5+ 已移除，改用 hset(mapping=...)
        client.hset(h_key, mapping={"k1": "v1", "k2": "v2"})
        client.hsetnx(h_key, "k3", "v3")
        client.hset(h_key, mapping={"k1": "v1-updated"})
        h_all = dict(client.hgetall(h_key))

        # list / set / zset
        client.delete(l_key)
        client.rpush(l_key, "a", "b", "c")
        lst = client.lrange(l_key, 0, -1)

        client.delete(set_key)
        client.sadd(set_key, "m1", "m2")
        members = sorted(client.smembers(set_key))

        client.delete(z_key)
        client.zadd(z_key, {"p1": 0, "p2": 2})
        z = client.zrange(z_key, 0, -1, withscores=True)

        return {
            "string": first,
            "hash": h_all,
            "list": lst,
            "set": members,
            "zset": [(k, int(v)) for k, v in z],
        }
    finally:
        client.delete(s_key, h_key, l_key, set_key, z_key)


def probe(client=None):
    """探测 Redis 连通性与版本；失败给明确诊断。"""
    client = client if client is not None else RedisConnection.get_client()
    try:
        pong = client.ping()
        info = client.info("server")
        return {"pong": pong, "version": info.get("redis_version", "unknown")}
    except redis.RedisError as exc:
        cfg = getattr(RedisConnection, "_pool_config", None) or config_from_env()
        raise RuntimeError(
            f"Redis 连接失败 {cfg['host']}:{cfg['port']}/{cfg['db']}: {exc}；"
            "请确认 Redis 已启动，并通过 MALL_REDIS_HOST/PORT/DB/PASSWORD 配置"
        ) from exc


def build_parser():
    parser = argparse.ArgumentParser(prog="redis_proxy_pool", description="Day24 Redis 现代版对照工具")
    parser.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("probe", help="探测 Redis 连通性")
    sub.add_parser("demo", help="演示 string/hash/list/set/zset 现代 API")

    p_add = sub.add_parser("add", help="写入逗号分隔的代理")
    p_add.add_argument("proxies", help="例如 1.2.3.4:8080,5.6.7.8:80")
    p_add.add_argument("--ttl", type=int, default=None, help="键过期秒数")
    p_add.add_argument("--max-failures", type=int, default=3)

    p_list = sub.add_parser("list", help="列出可用代理与失败次数")
    p_list.add_argument("--max-failures", type=int, default=3)

    p_fail = sub.add_parser("mark-failed", help="标记代理失败")
    p_fail.add_argument("proxy")
    p_fail.add_argument("--max-failures", type=int, default=3)

    p_restore = sub.add_parser("restore", help="恢复被摘除的代理")
    p_restore.add_argument("proxy")
    p_restore.add_argument("--max-failures", type=int, default=3)

    sub.add_parser("clear", help="清空代理池与黑名单")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(level=getattr(logging, args.log_level.upper(), logging.INFO),
                        format="%(levelname)s %(name)s: %(message)s", force=True)
    try:
        if args.command == "probe":
            result = probe()
            print(f"Redis OK: version={result['version']} ping={result['pong']}")
        elif args.command == "demo":
            print(demo_modern_apis(RedisConnection.get_client()))
        elif args.command == "add":
            pool = RedisProxyPool.from_env(max_failures=args.max_failures)
            items = [p.strip() for p in args.proxies.split(",") if p.strip()]
            print(f"已写入 {pool.add(items, ttl=args.ttl)} 个代理")
        elif args.command == "list":
            pool = RedisProxyPool.from_env(max_failures=args.max_failures)
            snap = pool.snapshot()
            print("可用:", snap["available"])
            print("黑名单:", snap["blacklist"])
        elif args.command == "mark-failed":
            pool = RedisProxyPool.from_env(max_failures=args.max_failures)
            print(f"失败次数: {pool.mark_failed(args.proxy)}")
        elif args.command == "restore":
            pool = RedisProxyPool.from_env(max_failures=args.max_failures)
            pool.restore(args.proxy)
            print(f"已恢复 {args.proxy}")
        elif args.command == "clear":
            RedisProxyPool.from_env().clear()
            print("已清空")
        return 0
    except (RuntimeError, ValueError, redis.RedisError) as exc:
        LOGGER.error("%s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
