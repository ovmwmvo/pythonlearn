# Python 学习对照练习

一套可运行的 Python 练习代码，用于对照阅读 gitee 上的「码农架构」Python 教程仓库
（Day00–Day27 案例合集，2019 年，Python 3.7 + Django 2.1）。

原仓库是**阅读教材**，案例里留有不少 bug 与过时写法；这里的每份代码都针对某个具体
知识点重写或修复过，可以实际运行。原教程目录保持原样不修改。

## 文件清单

| 文件 | 对应知识点 / 原案例 | 内容 |
|---|---|---|
| `oop_demo.py` | 类、继承、抽象类、鸭子类型、dataclass、MRO、访问控制 | 7 段可运行示例，Java/C++ 对照写在注释里 |
| `pool_fixed.py` | Day02 `mysql_DBUtils.py` | 修复连接池 `__getConn()` 把 `__pool` 写成局部变量的 bug；配置从环境变量读 |
| `crawl_to_db.py` | Day04 `book_db.py` | 离线版「读取 → 解析 → 入库 → 查回」四步闭环，SQLite 入库 |
| `sample/*.html` | 同上 | 本地目录页 / 章节页素材，替代已失效的小说站 |
| `crawl_online.py` | Day11/12/17/20 迭代链 | 真网络版：分页、代理池轮转与摘除、超时重试、logging 分级、异常统计 |
| `tpl_demo.py` | Day16 模板层 | 独立启动 Django 模板引擎，演示继承、include、block、过滤器、URL 反向解析 |
| `tpl/*.html` | 同上 | Day16 `templates/` 的精简修复版（`{% load staticfiles %}` → `{% load static %}`） |

## 环境

Python 3.14 虚拟环境，主要依赖：

```
pip install requests beautifulsoup4 pymysql DBUtils Django markdown
```

`sqlite3`、`os`、`logging`、`dataclasses`、`abc`、`urllib.parse` 均为标准库。

## 运行

在项目根目录执行（Windows / Git Bash 写法）：

```bash
.venv/Scripts/python.exe practice/oop_demo.py
.venv/Scripts/python.exe practice/tpl_demo.py
.venv/Scripts/python.exe practice/crawl_online.py
```

`crawl_to_db.py` 与 `pool_fixed.py` 的 MySQL 验证段需要密码，通过环境变量注入，
**不写入任何文件**：

```bash
MALL_DB_PASSWORD='<你的数据库密码>' .venv/Scripts/python.exe practice/pool_fixed.py
MALL_DB_PASSWORD='<你的数据库密码>' .venv/Scripts/python.exe practice/crawl_to_db.py
```

不设置该变量时，离线闭环与模板演示仍可正常运行，MySQL 段会自动跳过。

可选环境变量：`MALL_DB_HOST`、`MALL_DB_PORT`、`MALL_DB_USER`、`MALL_DB_NAME`、
`PROXY_LIST`（逗号分隔的代理列表，供 `crawl_online.py` 的代理池使用）。

## 约定

- 所有脚本都有 `if __name__ == '__main__'` 保护，被 `import` 时不会触发副作用。
- 数据库参数一律用参数化占位符（pymysql `%(name)s` / sqlite3 `:name`），不拼接 SQL。
- 密码、内网地址不硬编码；运行产物 `*.db` 与 IDE 配置不进版本库。
