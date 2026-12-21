# practice/pool_fixed.py
# Day02 连接池 bug 修复版（参考答案）
# 运行：MALL_DB_PASSWORD='<从 Nacos 文件读到的值>' .venv/Scripts/python.exe practice/pool_fixed.py

import os
import pymysql
from pymysql.cursors import DictCursor
from dbutils.pooled_db import PooledDB


class Config:
    """连接参数从环境变量读，密码不落盘"""
    @staticmethod
    def get_content():
        pwd = os.environ.get("MALL_DB_PASSWORD")
        if not pwd:
            raise RuntimeError("请先用环境变量 MALL_DB_PASSWORD 传入密码")
        return {
            "host": os.environ.get("MALL_DB_HOST", "localhost"),
            "port": int(os.environ.get("MALL_DB_PORT", "3306")),
            "user": os.environ.get("MALL_DB_USER", "mall_server"),
            "password": pwd,
            "db_name": os.environ.get("MALL_DB_NAME", "mall_pro_learn"),
        }


class BasePymysqlPool:
    def __init__(self, host, port, user, password, db_name):
        self.db_host = host
        self.db_port = int(port)
        self.user = user
        self.password = str(password)
        self.db = db_name
        self.conn = None
        self.cursor = None


class MyPymysqlPool(BasePymysqlPool):
    __pool = None                       # 第 64 行：类属性，全体实例共享，不用改

    def __init__(self):
        conf = Config.get_content()
        super().__init__(**conf)
        self._conn = self.__getConn()
        self._cursor = self._conn.cursor()

    def __getConn(self):
        if MyPymysqlPool.__pool is None:
            MyPymysqlPool.__pool = PooledDB(   # 修复①：赋给类属性，不是局部变量
                creator=pymysql,
                mincached=1,
                maxcached=20,
                host=self.db_host,
                port=self.db_port,
                user=self.user,
                password=self.password,
                db=self.db,
                use_unicode=True,
                charset="utf8",
                cursorclass=DictCursor,
            )
                                               # 修复②：删掉 print("12211212")
        return MyPymysqlPool.__pool.connection()   # 修复③：从类属性读

    @classmethod
    def get_pool(cls):
        """给外部安全地查看池对象，避免在类外写 _MyPymysqlPool__pool"""
        return cls.__pool

    def execute(self, sql, param=None):
        return self._cursor.execute(sql, param) if param else self._cursor.execute(sql)

    def getAll(self, sql, param=None):
        count = self.execute(sql, param)
        return self._cursor.fetchall() if count > 0 else False

    def insert(self, sql, param=None):
        return self.execute(sql, param)

    def dispose(self, commit=True):
        # PyMySQL 默认 autocommit=False，不 commit 的话插入会丢失
        # Day04 原代码把这步藏在 dispose(isEnd=1) → end('commit') 里
        if commit:
            self._conn.commit()
        else:
            self._conn.rollback()
        self._cursor.close()
        self._conn.close()


if __name__ == '__main__':
    a = MyPymysqlPool()
    b = MyPymysqlPool()

    # 验收 1：两个实例拿到同一个池
    print("池对象相同?", a.get_pool() is b.get_pool())
    print("池 id:", id(a.get_pool()), id(b.get_pool()))

    # 验收 4：实际跑一条查询
    print("SELECT VERSION():", a.getAll("SELECT VERSION() AS v"))
    print("goods_category:", a.getAll("SELECT id, name FROM goods_category LIMIT 5"))

    a.dispose()
    b.dispose()
