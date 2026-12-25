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

CREATE TABLE IF NOT EXISTS plate_passages (
    id            INT AUTO_INCREMENT PRIMARY KEY,
    plate_no      VARCHAR(16) NOT NULL,
    plate_display VARCHAR(32) NOT NULL,
    rec_score     DECIMAL(6, 4) NOT NULL,
    det_score     DECIMAL(6, 4) NOT NULL,
    camera        VARCHAR(64) NOT NULL DEFAULT '',
    image_path    VARCHAR(500) NOT NULL DEFAULT '',
    passed_at     VARCHAR(32) NOT NULL,
    source        VARCHAR(32) NOT NULL DEFAULT 'ocr',
    direction     VARCHAR(8) NOT NULL DEFAULT '',
    UNIQUE KEY uk_passage (plate_no, camera, image_path),
    KEY idx_passages_plate (plate_no),
    KEY idx_passages_time (passed_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 若数据库里已有旧版 plate_passages 表（无 direction 列），手工补列：
-- ALTER TABLE plate_passages ADD COLUMN direction VARCHAR(8) NOT NULL DEFAULT '';
