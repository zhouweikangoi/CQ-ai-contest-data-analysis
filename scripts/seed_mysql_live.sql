-- 真实 MySQL 实例验证用测试库
-- 目标：造出会触发类型转换边界的列，而不是只测 happy path
--
-- 复现步骤（Windows，免安装、不需要管理员）：
--   1. 建目录 D:\mysqltest\data，写 D:\mysqltest\my.ini：
--        [mysqld]
--        basedir=C:/Program Files/MySQL/MySQL Server 8.0
--        datadir=D:/mysqltest/data
--        port=3307
--        character-set-server=utf8mb4
--        default_authentication_plugin=mysql_native_password
--   2. 初始化（root 空密码）：
--        mysqld --defaults-file=D:\mysqltest\my.ini --initialize-insecure
--   3. 启动：
--        mysqld --defaults-file=D:\mysqltest\my.ini --console
--   4. 灌数据：
--        mysql -h 127.0.0.1 -P 3307 -u root < scripts/seed_mysql_live.sql
--   5. 验证：
--        python scripts/verify_mysql_live.py --port=3307 --user=root --password= --database=demo
--
-- 用 3307 是为了不碰本机已有的 3306 实例（MySQL80 服务）
DROP DATABASE IF EXISTS demo;
CREATE DATABASE demo CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci;
USE demo;

-- 常规业务表：DECIMAL / TINYINT(1) / JSON / DOUBLE / DATETIME / DATE
CREATE TABLE orders (
  order_id BIGINT PRIMARY KEY,
  amount DECIMAL(10,2) NOT NULL,
  paid TINYINT(1) DEFAULT 0,
  channel VARCHAR(32),
  created_at DATETIME,
  snapshot DATE,
  meta JSON,
  ratio DOUBLE,
  hue SMALLINT,
  note TEXT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

INSERT INTO orders VALUES
 (1, 99.50, 1, 'app', '2025-01-01 10:30:00', '2025-01-01', '{"k":"v","n":2}', 0.125, 12, '首单'),
 (2, 1234567.89, 0, 'web', '2025-02-14 23:59:59', '2025-02-14', '{"tags":["a","b"]}', 3.5, -7, NULL);

-- BIGINT UNSIGNED 超过 SQLite INTEGER 上限（2^63-1 = 9223372036854775807）
CREATE TABLE huge_ids (
  id BIGINT UNSIGNED PRIMARY KEY,
  label VARCHAR(16)
) ENGINE=InnoDB;

INSERT INTO huge_ids VALUES (18446744073709551615, 'max'), (1, 'one');

-- 几何点：旧实现按 "INT" 子串会误判成 INTEGER
CREATE TABLE geo (
  id INT PRIMARY KEY,
  pt POINT,
  area POLYGON
) ENGINE=InnoDB;

INSERT INTO geo VALUES (1, ST_GeomFromText('POINT(1 2)'), NULL);

-- 表名带空格 + 保留字风格列名：验证反引号转义
CREATE TABLE `Order Detail` (
  `Line ID` INT PRIMARY KEY,
  `Qty` INT,
  `Desc` VARCHAR(64)
) ENGINE=InnoDB;

INSERT INTO `Order Detail` VALUES (1, 5, 'a'), (2, 8, NULL);

SELECT 'created' AS status, COUNT(*) AS tables FROM information_schema.tables WHERE table_schema='demo';
