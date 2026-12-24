-- bookctl.py 的 MySQL 建表脚本
-- 用法：用具备 CREATE 权限的账号执行
--   mysql -u <user> -p <database> < schema_mysql.sql
-- 执行后可用 BOOKCTL_MYSQL_SKIP_DDL=1 跳过程序的自动建表检查。

CREATE TABLE IF NOT EXISTS books (
    id          INT AUTO_INCREMENT PRIMARY KEY,
    title       VARCHAR(255) NOT NULL,
    price       DECIMAL(10, 2) NOT NULL,
    category    VARCHAR(100) NOT NULL DEFAULT '',
    description TEXT,
    url         VARCHAR(500) NOT NULL UNIQUE,
    crawled_at  VARCHAR(32) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
