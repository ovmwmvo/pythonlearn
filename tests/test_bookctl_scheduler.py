"""bookctl_scheduler 定时抓取调度测试（纯离线、注入时钟、零真实等待）。"""
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime

import pytest

import bookctl
import bookctl_scheduler as sched


# ---------- cron 字段与触发时刻 ----------

@pytest.mark.parametrize("raw,field,low,high,expected", [
    ("*", "minute", 0, 59, set(range(60))),
    ("*/15", "minute", 0, 59, {0, 15, 30, 45}),
    ("5", "minute", 0, 59, {5}),
    ("1-5", "minute", 0, 59, {1, 2, 3, 4, 5}),
    ("1-10/3", "minute", 0, 59, {1, 4, 7, 10}),
    ("1,3,5", "minute", 0, 59, {1, 3, 5}),
    ("MON-FRI", "dow", 0, 6, {1, 2, 3, 4, 5}),
    ("JAN,MAR", "month", 1, 12, {1, 3}),
])
def test_parse_field_variants(raw, field, low, high, expected):
    assert set(sched.parse_field(raw, field, low, high)) == expected


@pytest.mark.parametrize("raw", ["", "60", "-1", "5-2", "*/0", "*/x", "1,,3", "FOO"])
def test_parse_field_invalid(raw):
    with pytest.raises(ValueError):
        sched.parse_field(raw, "minute", 0, 59)


def test_cron_next_after_minute_step():
    t = sched.CronTrigger.parse("*/5 * * * *")
    start = datetime(2026, 12, 24, 12, 3, 20)
    assert t.next_after(start) == datetime(2026, 12, 24, 12, 5, 0)
    assert t.next_after(datetime(2026, 12, 24, 12, 5, 0)) == datetime(2026, 12, 24, 12, 10, 0)


def test_cron_next_after_weekday_and_sunday():
    # 2026-12-25 是周五，工作日 08:00 跳过周末到下周一 12-28
    workday = sched.CronTrigger.parse("0 8 * * MON-FRI")
    assert workday.next_after(datetime(2026, 12, 25, 8, 0, 1)) == datetime(2026, 12, 28, 8, 0)
    # cron 周 0=周日；2026-12-26 周六的下一次周日是 12-27
    sunday = sched.CronTrigger.parse("0 0 * * SUN")
    assert sunday.next_after(datetime(2026, 12, 26, 10, 0)) == datetime(2026, 12, 27, 0, 0)


def test_cron_dom_dow_or_semantics():
    # 日与周均非 * 时按传统 cron OR 语义：每月 15 号 或 每周一
    t = sched.CronTrigger.parse("0 0 15 * MON")
    # 2026-12-14 周一命中；2026-12-15 周二因 dom=15 也命中
    assert t.next_after(datetime(2026, 12, 14, 0, 0, 1)) == datetime(2026, 12, 15, 0, 0)
    assert t.next_after(datetime(2026, 12, 15, 0, 0, 1)) == datetime(2026, 12, 21, 0, 0)


def test_cron_impossible_date_raises():
    t = sched.CronTrigger.parse("0 0 30 2 *")
    with pytest.raises(ValueError, match="5 年内没有合法触发时刻"):
        t.next_after(datetime(2026, 1, 1))


def test_interval_trigger_and_validation():
    t = sched.IntervalTrigger(2.5)
    assert t.next_after(datetime(2026, 1, 1, 0, 0, 0)) == datetime(2026, 1, 1, 0, 0, 2, 500000)
    assert t.describe() == "every(2.5s)"
    for bad in (0, -1):
        with pytest.raises(ValueError):
            sched.IntervalTrigger(bad)


def test_parse_trigger_exclusivity():
    assert isinstance(sched.parse_trigger(cron="* * * * *"), sched.CronTrigger)
    assert isinstance(sched.parse_trigger(every=10), sched.IntervalTrigger)
    for kwargs in ({}, {"cron": "* * * * *", "every": 10}, {"every": 0}):
        with pytest.raises(ValueError):
            sched.parse_trigger(**kwargs)


# ---------- 调度器核心行为 ----------

def test_scheduler_fake_clock_runs_and_records():
    clock = datetime(2026, 12, 24, 10, 0, 0)
    s = sched.Scheduler(clock=lambda: clock)
    calls = []
    s.add_job("demo", sched.IntervalTrigger(5), lambda: calls.append(clock) or 3)
    assert s.status() == [{"name": "demo", "trigger": "every(5s)",
                           "next_run": "2026-12-24T10:00:05", "due": False}]
    assert s.run_pending() == []
    clock = datetime(2026, 12, 24, 10, 0, 5)
    runs = s.run_pending()
    assert len(runs) == 1 and runs[0].ok and runs[0].books == 3
    assert s.status()[0]["next_run"] == "2026-12-24T10:00:10"
    assert s.history()[0]["duration"] == 0.0
    assert calls == [clock]


def test_scheduler_job_failure_does_not_kill_loop():
    clock = datetime(2026, 12, 24, 10, 0, 0)
    s = sched.Scheduler(clock=lambda: clock)
    count = {"n": 0}

    def flaky():
        count["n"] += 1
        if count["n"] == 1:
            raise RuntimeError("临时故障")
        return 7

    s.add_job("flaky", sched.IntervalTrigger(5), flaky)
    clock = datetime(2026, 12, 24, 10, 0, 5)
    first = s.run_pending()[0]
    assert not first.ok and "临时故障" in first.error
    clock = datetime(2026, 12, 24, 10, 0, 10)
    second = s.run_pending()[0]
    assert second.ok and second.books == 7
    assert len(s.history()) == 2


def test_scheduler_no_catchup_after_long_pause():
    clock = datetime(2026, 12, 24, 10, 0, 0)
    s = sched.Scheduler(clock=lambda: clock)
    calls = {"n": 0}

    def work():
        calls["n"] += 1
        return 1

    s.add_job("work", sched.IntervalTrigger(5), work)
    # 暂停 1 小时，恢复后只应补跑一次，下一次按当前时刻重新计时
    clock = datetime(2026, 12, 24, 11, 0, 0)
    assert len(s.run_pending()) == 1
    assert calls["n"] == 1
    assert s.status()[0]["next_run"] == "2026-12-24T11:00:05"


def test_scheduler_lock_prevents_overlapping_runs():
    clock = datetime(2026, 12, 24, 10, 0, 0)
    s = sched.Scheduler(clock=lambda: clock)
    state = {"active": 0, "max_active": 0}

    def slow():
        state["active"] += 1
        state["max_active"] = max(state["max_active"], state["active"])
        time.sleep(0.05)
        state["active"] -= 1
        return 1

    s.add_job("slow", sched.IntervalTrigger(0.01), slow)
    clock = datetime(2026, 12, 24, 10, 0, 5)  # 快进使任务到期
    threads = [threading.Thread(target=s.run_pending) for _ in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert state["max_active"] == 1
    assert len(s.history()) == 1


def test_run_forever_max_runs_and_stop_event():
    s = sched.Scheduler()
    s.add_job("fast", sched.IntervalTrigger(0.01), lambda: 1)
    assert s.run_forever(tick=0.005, max_runs=3) == 3

    s2 = sched.Scheduler()
    s2.add_job("fast", sched.IntervalTrigger(0.01), lambda: 1)
    threading.Timer(0.06, s2.stop).start()
    assert s2.run_forever(tick=0.005) >= 1


# ---------- 与 bookctl 业务集成 ----------

def test_make_crawl_job_offline_writes_sqlite_idempotently(tmp_path):
    db = tmp_path / "sched.db"
    job = sched.make_crawl_job(db=str(db), offline=True)
    assert job() == 5
    assert bookctl.BookStore(db).stats()["total"] == 5
    assert job() == 5
    assert bookctl.BookStore(db).stats()["total"] == 5  # 按 url upsert，不重复


def test_make_crawl_job_uses_injected_crawler(tmp_path):
    seen = {}

    class FakeCrawler:
        def __init__(self, pool):
            seen["pool"] = pool
            self.stats = {"ok": 1, "failed": 0}
            self.errors = []

        def crawl(self, max_pages, limit):
            seen["args"] = (max_pages, limit)
            return bookctl.BookCrawler.offline_books()[:2]

    job = sched.make_crawl_job(
        db=str(tmp_path / "fake.db"),
        crawler_factory=FakeCrawler,
        proxy_list="1.2.3.4:8080",
        pages=3, limit=2,
    )
    assert job() == 2
    assert seen["args"] == (3, 2)
    assert seen["pool"].get()["http"] == "1.2.3.4:8080"


def test_cli_dry_run(practice_dir):
    proc = subprocess.run(
        [sys.executable, str(practice_dir / "bookctl_scheduler.py"),
         "--cron", "*/5 * * * *", "--dry-run"],
        cwd=practice_dir, capture_output=True, text=True, timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    lines = [x.strip() for x in proc.stdout.strip().splitlines() if x.strip()]
    assert lines[0] == "触发规则: cron(*/5 * * * *)"
    assert len(lines) == 6
    assert lines[1].endswith(":00") or lines[1].endswith(":05") or lines[1].endswith(":10")


def test_cli_max_runs_end_to_end(practice_dir, tmp_path):
    db = tmp_path / "cli.db"
    proc = subprocess.run(
        [sys.executable, str(practice_dir / "bookctl_scheduler.py"),
         "--every", "0.05", "--offline", "--db", str(db), "--max-runs", "2"],
        cwd=practice_dir, capture_output=True, text=True, timeout=20,
    )
    assert proc.returncode == 0, proc.stderr
    assert "共执行 2 次" in proc.stderr
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT COUNT(*) FROM books").fetchone()[0] == 5
    conn.close()


@pytest.mark.parametrize("args,code,expected", [
    ([], 2, "one of the arguments --cron --every is required"),
    (["--cron", "* * * * *", "--every", "5"], 2, "not allowed with argument"),
    (["--cron", "bad expr"], 1, "cron 表达式需要 5 个字段"),
    (["--every", "0"], 1, "必须是正数秒"),
])
def test_cli_bad_arguments(practice_dir, args, code, expected):
    proc = subprocess.run(
        [sys.executable, str(practice_dir / "bookctl_scheduler.py"), *args],
        cwd=practice_dir, capture_output=True, text=True, timeout=15,
    )
    assert proc.returncode == code
    assert expected in proc.stderr
