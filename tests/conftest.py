"""pytest 公共配置。

把 practice/ 根目录加入 sys.path，让测试可以直接 import
oop_demo / pool_fixed / crawl_to_db / crawl_online 等练习模块。
"""
import sys
from pathlib import Path

import pytest

PRACTICE_DIR = Path(__file__).resolve().parent.parent
if str(PRACTICE_DIR) not in sys.path:
    sys.path.insert(0, str(PRACTICE_DIR))


@pytest.fixture
def practice_dir():
    return PRACTICE_DIR
