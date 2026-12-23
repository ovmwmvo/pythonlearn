"""第 9~13 课：Day16 博客适配版与全部验证脚本。

同样用子进程隔离：day16_blog 有自己的 DJANGO_SETTINGS_MODULE，
避免与 tpl_demo.py 的 settings.configure() 冲突。
"""
import subprocess
import sys

import pytest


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
