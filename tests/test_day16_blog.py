"""第 9~13 课：Day16 博客适配版与全部验证脚本。

同样用子进程隔离：day16_blog 有自己的 DJANGO_SETTINGS_MODULE，
避免与 tpl_demo.py 的 settings.configure() 冲突。
"""
import subprocess
import sys
from pathlib import Path

import pytest

BLOG_DIR = Path(__file__).resolve().parent.parent / "day16_blog"


@pytest.fixture(scope="module", autouse=True)
def migrate_blog_db():
    """db.sqlite3 不进 git，CI 首次 checkout 需先建表，否则报 no such table: auth_user。"""
    r = run_script(BLOG_DIR, "manage.py", "migrate", "--noinput")
    assert r.returncode == 0, r.stdout + r.stderr


def run_script(blog_dir, *args):
    return subprocess.run(
        [sys.executable, *args],
        cwd=str(blog_dir),
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )


def test_django_check(practice_dir):
    r = run_script(practice_dir / "day16_blog", "manage.py", "check")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "no issues" in r.stdout


def test_blog_pages_and_login_protection(practice_dir):
    r = run_script(practice_dir / "day16_blog", "seed_and_check.py")
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.count("[OK]") == 5
    assert "302 重定向到 /userprofile/login/?next=" in r.stdout


@pytest.mark.parametrize("script,expect_pass", [
    ("verify_register_fixed.py", 3),
    ("verify_views_fixed.py", 3),
    ("verify_middleware.py", 7),
])
def test_blog_fix_validations(practice_dir, script, expect_pass):
    r = run_script(practice_dir / "day16_blog", script)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.count("[PASS]") == expect_pass
