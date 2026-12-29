"""bookctl 定时调度（第 9/12 周）：纯标准库实现 cron / 固定间隔调度。

对照 Java 生态：
- `Trigger` 抽象接口 ≈ Quartz `org.quartz.Trigger` / Spring `Trigger`
- `CronTrigger` ≈ `@Scheduled(cron = "*/5 * * * *")`
- `IntervalTrigger` ≈ `@Scheduled(fixedDelay = 30000)`（按上次完成时刻计时，不补拍）
- `Scheduler.add_job` ≈ `ScheduledExecutorService.scheduleAtFixedRate`
- `run_pending(now=...)` 注入时钟 ≈ 单元测试里的 `Clock` 固定时间，无需真的 sleep

支持两种触发方式（二选一）：
- `--cron "分 时 日 月 周"`：5 字段标准 cron，周 0=周日..6=周六（也支持 SUN..SAT）
  日与周同时限定为非 `*` 时按传统 Vixie cron 的 OR 语义（任一命中即触发）
- `--every 秒`：固定间隔，距上次执行完成时刻重新计时；调度暂停期间不补跑历史任务

用法示例：
    python bookctl_scheduler.py --cron "*/5 * * * *" --dry-run
    python bookctl_scheduler.py --every 30 --offline --db tmp.db --max-runs 3
    python bookctl_scheduler.py --cron "0 8 * * 1-5" --pages 2 --limit 20

    # 第 12 周：定时巡检卡口截图目录，识别新图并自动记入通行台账
    python bookctl_scheduler.py --every 60 --watch-dir ./gate_shots --camera 东门
    python bookctl_scheduler.py --cron "*/5 * * * *" --watch-dir ./gate_shots \
        --watch-state ./watcher.json --camera 东门 --min-text-score 0.3
"""
import argparse
import logging
import os
import sys
import threading
from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import bookctl

LOGGER = logging.getLogger("bookctl_scheduler")

# 字段顺序：分、时、日、月、周；周采用 cron 惯例 0=周日..6=周六
_CRON_BOUNDS = (("minute", 0, 59), ("hour", 0, 23),
                ("dom", 1, 31), ("month", 1, 12), ("dow", 0, 6))
_NAMES = {
    "month": {"JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
              "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12},
    "dow": {"SUN": 0, "MON": 1, "TUE": 2, "WED": 3, "THU": 4, "FRI": 5, "SAT": 6},
}


def _parse_value(token, field_name, low, high):
    """解析单个数字或英文缩写，越界/非法抛 ValueError。"""
    names = _NAMES.get(field_name, {})
    key = token.upper()
    if key in names:
        return names[key]
    try:
        value = int(token)
    except ValueError as exc:
        raise ValueError(
            f"cron 字段 {field_name} 含非法值 {token!r}（允许 {low}~{high}"
            + (f" 或 {list(names)}" if names else "") + "）"
        ) from exc
    if not (low <= value <= high):
        raise ValueError(f"cron 字段 {field_name} 超出范围 {low}~{high}: {value}")
    return value


def parse_field(raw, field_name, low, high):
    """解析一个 cron 字段，返回允许值的 frozenset。

    支持：`*`、单值、`1,3,5`、`1-5`、`*/5`、`1-10/2`、`MON-FRI`（名称仅限月/周）。
    """
    if not raw or not raw.strip():
        raise ValueError(f"cron 字段 {field_name} 不能为空")
    result = set()
    for part in raw.split(","):
        part = part.strip()
        if not part:
            raise ValueError(f"cron 字段 {field_name} 含空分段: {raw!r}")
        step = 1
        if "/" in part:
            base, _, step_text = part.partition("/")
            try:
                step = int(step_text)
            except ValueError as exc:
                raise ValueError(f"cron 步长必须是正整数: {part!r}") from exc
            if step < 1:
                raise ValueError(f"cron 步长必须 >= 1: {part!r}")
        else:
            base = part

        if base == "*":
            start, end = low, high
        elif "-" in base:
            left, _, right = base.partition("-")
            start = _parse_value(left.strip(), field_name, low, high)
            end = _parse_value(right.strip(), field_name, low, high)
            if start > end:
                raise ValueError(f"cron 范围起点不能大于终点: {base!r}")
        else:
            start = _parse_value(base.strip(), field_name, low, high)
            end = high if "/" in part else start
        result.update(range(start, end + 1, step))
    return frozenset(result)


class Trigger(ABC):
    """触发器接口（对照 Java Quartz Trigger / Spring Trigger）。"""

    @abstractmethod
    def next_after(self, moment):
        """返回严格晚于 moment 的下一次触发时刻（datetime）。"""

    def describe(self):
        return type(self).__name__


@dataclass(frozen=True)
class CronTrigger(Trigger):
    """5 字段 cron 触发器，按本地时间计算，对齐到整分钟。"""
    expression: str
    minute: frozenset
    hour: frozenset
    dom: frozenset     # day of month
    month: frozenset
    dow: frozenset     # day of week: 0=Sunday
    dom_limited: bool
    dow_limited: bool

    @classmethod
    def parse(cls, expression):
        fields = (expression or "").split()
        if len(fields) != 5:
            raise ValueError(
                f"cron 表达式需要 5 个字段（分 时 日 月 周），实际 {len(fields)} 个: {expression!r}"
            )
        parsed = {}
        for raw, (name, low, high) in zip(fields, _CRON_BOUNDS):
            parsed[name] = parse_field(raw, name, low, high)
        return cls(
            expression=" ".join(fields),
            minute=parsed["minute"], hour=parsed["hour"], dom=parsed["dom"],
            month=parsed["month"], dow=parsed["dow"],
            dom_limited=fields[2] != "*",
            dow_limited=fields[4] != "*",
        )

    def _day_matches(self, moment):
        """传统 Vixie cron 规则：日/周均限定则 OR；仅限定一个则按该字段。"""
        dom_ok = moment.day in self.dom
        # Python weekday 0=周一..6=周日，转成 cron 的 0=周日..6=周六
        dow_ok = ((moment.weekday() + 1) % 7) in self.dow
        if self.dom_limited and self.dow_limited:
            return dom_ok or dow_ok
        if self.dom_limited:
            return dom_ok
        if self.dow_limited:
            return dow_ok
        return True

    def next_after(self, moment):
        cur = moment.replace(second=0, microsecond=0) + timedelta(minutes=1)
        limit = cur.replace(year=cur.year + 5)  # 防止 2 月 30 日之类永不命中的死循环
        while cur < limit:
            if cur.month not in self.month:
                cur = (datetime(cur.year + 1, 1, 1) if cur.month == 12
                       else datetime(cur.year, cur.month + 1, 1))
                continue
            if not self._day_matches(cur):
                cur = (cur + timedelta(days=1)).replace(hour=0, minute=0)
                continue
            if cur.hour not in self.hour:
                cur = (cur + timedelta(hours=1)).replace(minute=0)
                continue
            if cur.minute not in self.minute:
                cur += timedelta(minutes=1)
                continue
            return cur
        raise ValueError(f"cron 表达式在 5 年内没有合法触发时刻: {self.expression!r}")

    def describe(self):
        return f"cron({self.expression})"


@dataclass(frozen=True)
class IntervalTrigger(Trigger):
    """固定间隔触发器，距上次执行完成时刻计时（fixedDelay 语义）。"""
    seconds: float

    def __post_init__(self):
        if self.seconds <= 0:
            raise ValueError(f"间隔必须 > 0 秒: {self.seconds}")

    def next_after(self, moment):
        return moment + timedelta(seconds=self.seconds)

    def describe(self):
        return f"every({self.seconds:g}s)"


def parse_trigger(cron=None, every=None):
    """从 CLI 参数构造触发器；cron 与 every 必须且只能指定一个。"""
    if (cron is None) == (every is None):
        raise ValueError("请在 --cron 与 --every 中恰好选择一个")
    if cron is not None:
        return CronTrigger.parse(cron)
    try:
        return IntervalTrigger(float(every))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"--every 必须是正数秒: {every!r}") from exc


@dataclass
class JobRun:
    """一次任务执行的完整记录（对照 Quartz JobExecutionContext 的结果摘要）。"""
    name: str
    scheduled_at: datetime
    started_at: datetime
    finished_at: datetime
    ok: bool
    books: int = 0
    error: str = ""

    @property
    def duration(self):
        return (self.finished_at - self.started_at).total_seconds()

    def to_dict(self):
        return {
            "name": self.name, "scheduled_at": self.scheduled_at.isoformat(timespec="seconds"),
            "started_at": self.started_at.isoformat(timespec="seconds"),
            "finished_at": self.finished_at.isoformat(timespec="seconds"),
            "duration": round(self.duration, 3), "ok": self.ok,
            "books": self.books, "error": self.error,
        }


@dataclass
class Job:
    name: str
    trigger: Trigger
    func: object
    next_run: datetime = field(default=None)


class Scheduler:
    """单进程内存调度器：不重叠执行、单次失败不影响后续调度、支持注入时钟。"""

    def __init__(self, clock=None, history_size=100):
        self._clock = clock or datetime.now
        self._lock = threading.Lock()
        self._jobs = []
        self._history = deque(maxlen=history_size)
        self._stop_event = threading.Event()

    def add_job(self, name, trigger, func, start=None):
        """注册任务；start 为首次评估时刻（默认当前时钟），首次在下一个触发点运行。"""
        now = start or self._clock()
        self._jobs.append(Job(name=name, trigger=trigger, func=func,
                              next_run=trigger.next_after(now)))
        LOGGER.info("注册任务 %s：下次触发 %s (%s)",
                    name, self._jobs[-1].next_run.isoformat(timespec="milliseconds"),
                    trigger.describe())
        return self._jobs[-1]

    def status(self, now=None):
        now = now or self._clock()
        return [{"name": j.name, "trigger": j.trigger.describe(),
                 "next_run": j.next_run.isoformat(timespec="seconds"),
                 "due": now >= j.next_run} for j in self._jobs]

    def peek_next(self, count=5, start=None):
        """预览指定任务的未来触发时刻（--dry-run 用）。"""
        if len(self._jobs) != 1:
            raise ValueError("peek_next 仅支持单任务调度器")
        trigger = self._jobs[0].trigger
        cur = start or self._clock()
        result = []
        for _ in range(count):
            cur = trigger.next_after(cur)
            result.append(cur)
        return result

    def history(self):
        return [run.to_dict() for run in self._history]

    def _execute(self, job, scheduled_at, started_at):
        ok, books, error = True, 0, ""
        try:
            books = int(job.func() or 0)
        except Exception as exc:                      # 调度器不能因单次任务异常而死亡
            ok, error = False, f"{type(exc).__name__}: {exc}"
            LOGGER.exception("任务 %s 执行失败", job.name)
        finished_at = self._clock()
        run = JobRun(job.name, scheduled_at, started_at, finished_at, ok, books, error)
        self._history.append(run)
        LOGGER.info("任务 %s %s：%d 条，耗时 %.3fs%s", job.name,
                    "成功" if ok else "失败", books, run.duration,
                    f"，错误: {error}" if error else "")
        return run

    def run_pending(self, now=None):
        """执行所有已到期的任务并返回本轮 JobRun 列表；持锁保证任务不重叠。"""
        with self._lock:
            now = now or self._clock()
            runs = []
            for job in self._jobs:
                if now < job.next_run:
                    continue
                scheduled = job.next_run
                run = self._execute(job, scheduled, now)
                # 基于「实际完成时刻」与「原计划时刻」较大者算下次，暂停期间不补拍
                job.next_run = job.trigger.next_after(max(run.finished_at, scheduled))
                runs.append(run)
            return runs

    def stop(self):
        self._stop_event.set()

    def run_forever(self, tick=0.5, max_runs=0):
        """阻塞式主循环；stop() 或 Ctrl+C 优雅退出，max_runs>0 时限定执行次数。"""
        self._stop_event.clear()
        executed = 0
        LOGGER.info("调度器启动：%s", ", ".join(j.trigger.describe() for j in self._jobs))
        try:
            while not self._stop_event.is_set():
                now = self._clock()
                runs = self.run_pending(now)
                executed += len(runs)
                if max_runs and executed >= max_runs:
                    break
                if self._stop_event.is_set():
                    break
                waits = [(j.next_run - now).total_seconds() for j in self._jobs]
                wait = max(0.0, min(min(waits), tick))
                self._stop_event.wait(wait)
        except KeyboardInterrupt:
            LOGGER.info("收到中断信号，调度器退出")
        finally:
            self._stop_event.set()
        LOGGER.info("调度器已停止，共执行 %d 次", executed)
        return executed


def make_crawl_job(backend=None, db=None, offline=False, pages=2, limit=20,
                   retries=3, timeout=5, interval=0.2, proxy_list=None,
                   proxy_backend=None, store=None, crawler_factory=None):
    """创建「执行一次抓取并入库」的可调用对象，供 Scheduler.add_job 使用。"""
    shared_store = store

    def run_once():
        target_store = shared_store or bookctl.open_store(backend, db)
        if offline:
            books = bookctl.BookCrawler.offline_books()
        else:
            pb = proxy_backend or os.environ.get("BOOKCTL_PROXY_BACKEND", "env")
            if pb not in ("env", "redis"):
                raise ValueError(f"未知代理来源: {pb!r}（可选 env / redis）")
            if pb == "redis":
                proxy_pool = bookctl.ProxyPool.from_redis(
                    bookctl.RedisProxyPool.from_env(), on_failed=True)
            else:
                proxy_pool = bookctl.ProxyPool.load(proxy_list)
            if crawler_factory is not None:
                crawler = crawler_factory(proxy_pool)
            else:
                crawler = bookctl.BookCrawler(retries=retries, timeout=timeout,
                                              interval=interval, pool=proxy_pool)
            books = crawler.crawl(max_pages=pages, limit=limit)
            LOGGER.info("抓取统计: %s  失败URL: %d",
                        crawler.stats, len(crawler.errors))
        return target_store.upsert_many(books)

    return run_once


def make_plate_watch_job(scan_dir, camera="", min_text_score=0.3,
                         backend=None, db=None, store=None, watcher=None,
                         state_path=None, direction="", alert_webhook=None,
                         alert_token=None, alert_distances=None,
                         alert_min_severity="critical", alert_notifiers=None):
    """创建「增量巡检卡口截图 → OCR 识别新图 → 写入通行台账」任务。

    返回本轮入库条数，与 make_crawl_job 一样符合 Scheduler 的 `int` 返回值约定。
    依赖注入 store / watcher / alert_notifiers 便于离线测试；watcher 记住已处理文件签名，
    不会每轮重复跑 ONNX；配置告警时对新增车牌做时空校验，并按异常指纹去重，不重复轰炸。
    """
    import plate_ledger
    import alert_notify as an
    shared_store = store
    shared_watcher = watcher or plate_ledger.PlateWatcher(
        camera=camera, min_text_score=min_text_score,
        state_path=state_path, direction=direction)

    cmap, notifiers, alerted = None, [], set()
    if alert_webhook or alert_notifiers is not None:
        path = alert_distances
        if path is None:
            default = Path(__file__).parent / "camera_distances.json"
            path = default if default.is_file() else None
        if path is None:
            raise ValueError("巡检告警需提供 --alert-distances 或 camera_distances.json")
        cmap = bookctl.CameraMap(path)
        notifiers = (alert_notifiers if alert_notifiers is not None
                     else an.build_notifiers({"webhook": alert_webhook,
                                              "webhook_token": alert_token}))

    def run_once():
        target_store = shared_store or bookctl.open_passage_store(backend, db)
        passages = shared_watcher.scan([scan_dir], target_store)
        LOGGER.info("巡检 %s：本轮处理 %d 张新图，入库 %d 条，累计已见 %d 张",
                    scan_dir, shared_watcher.last_scan["processed"],
                    len(passages), len(shared_watcher.seen))
        if passages and cmap:
            plates = {p.plate_no for p in passages}
            rows = [r for r in target_store.list_passages(order="oldest", limit=500)
                    if r.get("plate_no") in plates]
            checks = bookctl.check_trace_plausibility(bookctl.build_traces(rows), cmap)
            fresh = []
            for a in an.build_alerts(
                    checks, detected_at=datetime.now().isoformat(timespec="seconds")):
                if alert_min_severity == "critical" and a.severity != "critical":
                    continue
                key = (a.plate_no, a.reason, a.from_camera, a.to_camera,
                       a.gap_sec, a.speed_kmh)
                if key in alerted:
                    continue
                alerted.add(key)
                fresh.append(a)
            if fresh:
                an.dispatch_alerts(fresh, notifiers)
                LOGGER.warning("巡检产生 %d 条新告警并已分发", len(fresh))
        return len(passages)

    return run_once


def build_parser():
    parser = argparse.ArgumentParser(
        prog="bookctl_scheduler", description="bookctl 定时抓取调度器")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--cron", help='5 字段 cron，例如 "*/5 * * * *" 或 "0 8 * * MON-FRI"')
    group.add_argument("--every", type=float, help="固定间隔秒数（距上次完成时刻计时）")

    parser.add_argument("--dry-run", action="store_true", help="仅打印未来 5 次触发时刻，不执行抓取")
    parser.add_argument("--max-runs", type=int, default=0, help="最多执行几次后退出，0=持续运行")
    parser.add_argument("--tick", type=float, default=0.5, help="主循环最大唤醒间隔（秒）")

    parser.add_argument("--backend", default=None, choices=["sqlite", "mysql"],
                        help="存储后端，默认读 BOOKCTL_DB_BACKEND，否则 sqlite")
    parser.add_argument("--db", default=str(bookctl.DEFAULT_DB), help="SQLite 数据库路径")
    parser.add_argument("--offline", action="store_true", help="使用内置样例，不联网")
    parser.add_argument("--pages", type=int, default=2)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument("--timeout", type=float, default=5)
    parser.add_argument("--interval", type=float, default=0.2, help="请求失败重试间隔（秒）")
    parser.add_argument("--proxy-list", default=None)
    parser.add_argument("--proxy-backend", default=None, choices=["env", "redis"])

    # 第 12 周：卡口截图定时巡检模式（指定 --watch-dir 后替代书籍抓取任务）
    parser.add_argument("--watch-dir", default=None, help="卡口截图目录，启用定时巡检入库")
    parser.add_argument("--camera", default="", help="卡口/位置名称（巡检模式）")
    parser.add_argument("--direction", default="", choices=["in", "out"],
                        help="入场/出场方向（巡检模式；不填则由配对统计自动推断）")
    parser.add_argument("--min-text-score", type=float, default=0.3,
                        help="车牌识别最低置信度（巡检模式，默认 0.3）")
    parser.add_argument("--watch-state", default=None,
                        help="巡检状态 JSON 路径，落盘后重启也不重扫历史截图")
    parser.add_argument("--alert-webhook", default=None,
                        help="巡检发现瞬移时推送告警的 Webhook（或 ALERT_WEBHOOK_URL）")
    parser.add_argument("--alert-token", default=None, help="Webhook Bearer token")
    parser.add_argument("--alert-distances", default=None,
                        help="巡检告警用卡口距离 JSON（默认 camera_distances.json）")
    parser.add_argument("--alert-min-severity", default="critical",
                        choices=["critical", "warning"], help="巡检告警最低级别（默认 critical）")
    parser.add_argument("--log-level", default="INFO",
                        choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    bookctl.configure_logging(args.log_level)
    try:
        trigger = parse_trigger(args.cron, args.every)
        if args.watch_dir:
            if args.offline:
                raise ValueError("--offline 与 --watch-dir 不能同时使用")
            job = make_plate_watch_job(
                scan_dir=args.watch_dir, camera=args.camera,
                min_text_score=args.min_text_score, backend=args.backend,
                db=args.db, state_path=args.watch_state, direction=args.direction,
                alert_webhook=args.alert_webhook, alert_token=args.alert_token,
                alert_distances=args.alert_distances,
                alert_min_severity=args.alert_min_severity,
            )
            job_name = "plate-watch"
        else:
            job = make_crawl_job(
                backend=args.backend, db=args.db, offline=args.offline,
                pages=args.pages, limit=args.limit, retries=args.retries,
                timeout=args.timeout, interval=args.interval,
                proxy_list=args.proxy_list, proxy_backend=args.proxy_backend,
            )
            job_name = "bookctl-crawl"
        scheduler = Scheduler()
        scheduler.add_job(job_name, trigger, job)
        if args.dry_run:
            print(f"触发规则: {trigger.describe()}")
            for dt in scheduler.peek_next(5):
                print(" ", dt.isoformat(timespec="seconds"))
            return 0
        scheduler.run_forever(tick=args.tick, max_runs=args.max_runs)
        return 0
    except (RuntimeError, ValueError) as exc:
        LOGGER.error("%s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
