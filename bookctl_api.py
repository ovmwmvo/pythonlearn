"""bookctl 的简易 HTTP 查询接口（第 8 周）：把 CLI 能力暴露为 REST 服务。

纯标准库实现（`http.server` + `urllib.parse` + `json`），零新依赖。
对照 Java Spring MVC：≈ `@RestController` + `@GetMapping("/books")` +
`@RequestParam` 类型转换/白名单校验 + 统一 JSON 异常响应。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 健康检查与后端名 |
| GET | `/books` | 列表：`category` / `min_price` / `max_price` / `order` / `limit` / `offset` |
| GET | `/books/search?q=...` | 关键词检索（标题/简介/分类） |
| GET | `/books/<id>` | 单本详情，不存在返回 404 |
| GET | `/stats` | 总数、价格区间、分类分布 |
| POST | `/crawl` | 触发抓取入库；**需 `X-API-Key` 与 `BOOKCTL_API_TOKEN` 匹配**，未配置则禁用 |

安全约定：
- 默认只监听 `127.0.0.1`，不对外暴露；
- 所有 SQL 仍走 `BookStore` / `MysqlBookStore` 的参数化与 ORDER BY 白名单；
- 写操作用 `hmac.compare_digest` 校验 token，避免时序侧信道。

用法：
    BOOKCTL_API_TOKEN='local-secret' python bookctl_api.py --db books.db --port 8000
    curl http://127.0.0.1:8000/books?min_price=50&order=price
    curl -H 'X-API-Key: local-secret' -H 'Content-Type: application/json' \
         -d '{"offline": true}' http://127.0.0.1:8000/crawl
"""
import argparse
import hmac
import json
import logging
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import bookctl

LOGGER = logging.getLogger("bookctl_api")
MAX_LIMIT = 100


class ApiError(Exception):
    """统一的 HTTP 业务异常，由 handler 转成 JSON 错误响应。"""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _float_param(qs, name):
    raw = qs.get(name, [None])[0]
    if raw is None or raw == "":
        return None
    try:
        return float(raw)
    except ValueError as exc:
        raise ApiError(400, f"{name} 必须是数字: {raw!r}") from exc


def _int_param(qs, name, default, low, high):
    raw = qs.get(name, [None])[0]
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ApiError(400, f"{name} 必须是整数: {raw!r}") from exc
    if not (low <= value <= high):
        raise ApiError(400, f"{name} 必须在 {low}~{high} 之间: {value}")
    return value


def _check_order(order):
    allowed = {"title", "price", "newest"}
    if order not in allowed:
        raise ApiError(400, f"order 必须是 {sorted(allowed)} 之一: {order!r}")
    return order


def make_handler(store, token=None):
    """构造绑定指定 store 与 token 的 Handler 类（便于测试注入真实 SQLite 库）。"""

    class BookHandler(BaseHTTPRequestHandler):
        server_version = "BookctlAPI/1.0"

        def log_message(self, fmt, *args):
            LOGGER.info("%s - %s", self.address_string(), fmt % args)

        def _json(self, status, payload):
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _dispatch(self, method):
            try:
                parsed = urlsplit(self.path)
                path = parsed.path.rstrip("/") or "/"
                qs = parse_qs(parsed.query, keep_blank_values=True)
                if method == "GET":
                    return self._json(200, self._handle_get(path, qs))
                return self._json(200, self._handle_post(path))
            except ApiError as e:
                return self._json(e.status, {"error": e.message})
            except (RuntimeError, ValueError) as e:
                LOGGER.exception("请求处理失败: %s %s", method, self.path)
                return self._json(500, {"error": str(e)})

        def _handle_get(self, path, qs):
            if path == "/health":
                return {"status": "ok", "backend": type(store).__name__,
                        "total": store.stats()["total"]}
            if path == "/stats":
                return store.stats()
            if path == "/books":
                order = _check_order(qs.get("order", ["title"])[0])
                rows = store.list_books(
                    category=qs.get("category", [None])[0],
                    min_price=_float_param(qs, "min_price"),
                    max_price=_float_param(qs, "max_price"),
                    order=order,
                )
                limit = _int_param(qs, "limit", len(rows), 1, MAX_LIMIT)
                offset = _int_param(qs, "offset", 0, 0, 100000)
                return {"total": len(rows), "limit": limit, "offset": offset,
                        "items": rows[offset:offset + limit]}
            if path == "/books/search":
                kw = qs.get("q", [""])[0].strip()
                if not kw:
                    raise ApiError(400, "q 不能为空")
                rows = store.search(kw)
                return {"total": len(rows), "items": rows}
            if path.startswith("/books/"):
                raw_id = path[len("/books/"):]
                if not raw_id.isdigit():
                    raise ApiError(404, f"未知路径: {path}")
                row = store.get_by_id(int(raw_id))
                if row is None:
                    raise ApiError(404, f"书籍不存在: {raw_id}")
                return {"item": row}
            raise ApiError(404, f"未知路径: {path}")

        def _handle_post(self, path):
            if path != "/crawl":
                raise ApiError(404, f"未知路径: {path}")
            given = self.headers.get("X-API-Key", "")
            if not token or not hmac.compare_digest(given, token):
                raise ApiError(401, "未设置 BOOKCTL_API_TOKEN 或 X-API-Key 不匹配，写操作已禁用")
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length > 65536:
                raise ApiError(400, "请求体过大")
            raw = self.rfile.read(length).decode("utf-8") if length else ""
            try:
                payload = json.loads(raw) if raw.strip() else {}
            except json.JSONDecodeError as exc:
                raise ApiError(400, f"JSON 格式错误: {exc}") from exc
            if not isinstance(payload, dict):
                raise ApiError(400, "请求体必须是 JSON 对象")

            offline = bool(payload.get("offline", False))
            if offline:
                books = bookctl.BookCrawler.offline_books()
            else:
                try:
                    timeout = float(payload.get("timeout", 5))
                except (TypeError, ValueError) as exc:
                    raise ApiError(400, f"timeout 必须是数字: {payload.get('timeout')!r}") from exc
                proxy_list = payload.get("proxy_list")
                if proxy_list is not None and not isinstance(proxy_list, str):
                    raise ApiError(400, "proxy_list 必须是逗号分隔的字符串")
                crawler = bookctl.BookCrawler(
                    retries=_int_param({"retries": [str(payload.get("retries", 3))]},
                                       "retries", 3, 1, 10),
                    timeout=timeout,
                    pool=bookctl.ProxyPool.load(proxy_list),
                )
                books = crawler.crawl(
                    max_pages=_int_param({"pages": [str(payload.get("pages", 1))]},
                                         "pages", 1, 1, 20),
                    limit=_int_param({"limit": [str(payload.get("limit", 10))]},
                                     "limit", 10, 1, 100),
                )
            n = store.upsert_many(books)
            return {"inserted": n, "offline": offline}

        def do_GET(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

        def _method_not_allowed(self):
            self._json(405, {"error": "仅支持 GET / POST"})

        do_PUT = do_DELETE = do_PATCH = _method_not_allowed

    return BookHandler


def serve(host="127.0.0.1", port=8000, backend=None, db=None, token=None):
    """启动多线程 HTTP 服务；只绑定本机回环地址，Ctrl+C 优雅退出。"""
    store = bookctl.open_store(backend, db)
    httpd = ThreadingHTTPServer((host, port), make_handler(store, token))
    LOGGER.info("bookctl API 已启动: http://%s:%d (backend=%s, write=%s)",
                host, port, type(store).__name__, "enabled" if token else "disabled")
    print(f"bookctl API: http://{host}:{port}  (写操作 {'已启用' if token else '已禁用'})")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


def build_parser():
    parser = argparse.ArgumentParser(prog="bookctl_api", description="bookctl 简易 HTTP 查询接口")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址，默认仅本机")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--backend", default=None, choices=["sqlite", "mysql"],
                        help="存储后端，默认读 BOOKCTL_DB_BACKEND，否则 sqlite")
    parser.add_argument("--db", default=str(bookctl.DEFAULT_DB), help="SQLite 数据库路径")
    parser.add_argument("--token", default=None,
                        help="写操作令牌，默认读 BOOKCTL_API_TOKEN；不设置则禁用 POST /crawl")
    parser.add_argument("--log-level", default="INFO",
                        choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=getattr(logging, args.log_level.upper(), logging.INFO),
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s", force=True)
    try:
        return serve(args.host, args.port, args.backend, args.db,
                     args.token or os.environ.get("BOOKCTL_API_TOKEN"))
    except (RuntimeError, ValueError) as exc:
        LOGGER.error("%s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
