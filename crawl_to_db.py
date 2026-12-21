# practice/crawl_to_db.py
# Day04 四步闭环的可运行副本：本地 HTML → BeautifulSoup 解析 → 参数化入库 → 查回
# 运行：MALL_DB_PASSWORD='<Nacos 里的值>' .venv/Scripts/python.exe practice/crawl_to_db.py

import os
import sqlite3
from pathlib import Path

from bs4 import BeautifulSoup

from pool_fixed import MyPymysqlPool   # 复用第 7 课修好的连接池

SAMPLE = Path(__file__).parent / "sample"
DB_FILE = Path(__file__).parent / "novel.db"


# ① 请求目录页：这里用本地文件代替已失效的 www.biquge.cm
def get_html(name, encoding="utf-8"):
    # Day04 原代码写死 str(html, 'gbk')；网络版更稳的是 res.encoding = res.apparent_encoding
    return (SAMPLE / name).read_text(encoding=encoding)


# ② 解析章节列表
def parse_chapters(html_doc):
    soup = BeautifulSoup(html_doc, "html.parser")
    links = soup.find("div", id="list").find_all("a")
    return [(a.get("href"), a.string) for a in links]


# ③ 逐章取正文
def get_content(href):
    soup = BeautifulSoup(get_html(href), "html.parser")
    text = soup.find("div", id="content").text
    text = text.replace("\xa0" * 4, "\n")   # &nbsp; 解析后是 \xa0；字符串不可变，必须重新赋值
    return text.strip()                      # 去掉开头多出的换行


# ④ 参数化入库
DDL = """CREATE TABLE IF NOT EXISTS novel (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    content TEXT NOT NULL
)"""

# sqlite3 用命名占位符 :name；pymysql 用 %(name)s；JDBC PreparedStatement 用 ?
INSERT = "INSERT INTO novel (title, content) VALUES(:title, :content)"


def main():
    print("=== ①② 读取目录页并解析 ===")
    chapters = parse_chapters(get_html("index.html"))
    print("总章节数:", len(chapters))

    conn = sqlite3.connect(DB_FILE)
    try:
        conn.execute("DROP TABLE IF EXISTS novel")   # 每次重建，保证可重复运行
        conn.execute(DDL)
        for href, title in chapters:
            content = get_content(href)
            conn.execute(INSERT, {"title": title, "content": content})
            print(f"  写入: {title} ({len(content)} 字)")
        conn.commit()                         # 显式提交，对应 Day04 的 dispose() → end('commit')
    finally:
        conn.close()

    print("=== ④ 查回验证 ===")
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row           # 类似 DictCursor，能用 r['title']
    rows = conn.execute("SELECT id, title, content FROM novel ORDER BY id").fetchall()
    for r in rows:
        print(f"  [{r['id']}] {r['title']}")
        print("      ", r["content"].replace("\n", " / "))
    conn.close()

    # 附：修复后的连接池在真实 MySQL 上跑一次，验证它确实可用
    print("=== 附：MyPymysqlPool 真实 MySQL 验证 ===")
    if os.environ.get("MALL_DB_PASSWORD"):
        a = MyPymysqlPool()
        b = MyPymysqlPool()
        print("  池对象复用:", a.get_pool() is b.get_pool())
        print("  SELECT VERSION():", a.getAll("SELECT VERSION() AS v"))
        a.dispose()
        b.dispose()
    else:
        print("  (未设置 MALL_DB_PASSWORD，跳过 MySQL 段)")


if __name__ == "__main__":
    main()
