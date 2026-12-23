"""第 10 课：Django 模板层演示。

用子进程隔离：tpl_demo.py 在 import 时会调用 settings.configure()，
而 Django 全局 settings 只能配置一次，必须和 day16_blog 的测试分开进程。
"""
import subprocess
import sys


def test_tpl_demo_renders_and_reverse(practice_dir):
    r = subprocess.run(
        [sys.executable, str(practice_dir / "tpl_demo.py")],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    assert r.returncode == 0, r.stderr
    assert "article:article_detail 1 -> /article/article-detail/1/" in r.stdout
    assert "article:searchtag Python -> /article/searchtag/Python/" in r.stdout
    assert "NoReverseMatch" in r.stdout
    assert "'staticfiles' is not a registered tag library" in r.stdout
    assert "<title>首页</title>" in r.stdout
    assert "Time:2019 /06 /27" in r.stdout
    assert "/static/bootstrap/css/bootstrap.min.css" in r.stdout
