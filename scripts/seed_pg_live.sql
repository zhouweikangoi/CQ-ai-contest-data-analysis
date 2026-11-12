-- 真实 PostgreSQL 实例验证用测试库
--
-- 设计原则：不是造 happy path，而是**专门造会让 psycopg2 返回原生 Python 对象**
-- 的列。sqlite3 的绑定层只认 None/int/float/str/bytes，其余类型会让 executemany
-- 整批失败（不是跳过坏行，是整张表进 failed）。所以要覆盖：
--
--   numeric            -> decimal.Decimal      （金额类字段几乎必有）
--   uuid               -> uuid.UUID            （PG 主键常见）
--   json / jsonb       -> dict / list
--   int[] / text[]     -> list
--   interval           -> datetime.timedelta
--   bytea              -> memoryview
--   timestamptz        -> 带 tzinfo 的 datetime
--   date / time        -> datetime.date / .time
--   boolean            -> bool（True 在 sqlite3 里会被当 int 透传，但 bool 是 int 子类）
--   inet / money / point -> 各自特殊形态
--
-- 另外两张表专门测**表名边界**：
--   "order detail"（含空格） -> 应消毒为 order_detail
--   "UpperTable"（大写）     -> PG 不加引号会被折叠成小写，必须用双引号建
--
-- 完整复现步骤（Windows 免安装版，全程不需要管理员权限）：
--
--   1) 下载 ZIP（不是 exe 安装包）：
--      https://get.enterprisedb.com/postgresql/postgresql-17.10-1-windows-x64-binaries.zip
--   2) 解压到不含中文/空格的路径：
--      tar -xf pg.zip -C D:\pgtest
--   3) 初始化（trust = 本地免密，只监听回环）：
--      D:\pgtest\pgsql\bin\initdb.exe -D D:\pgtest\pgdata -U postgres -A trust -E UTF8 --locale=C
--   4) 启动（5433 避开系统默认的 5432）：
--      D:\pgtest\pgsql\bin\pg_ctl.exe -D D:\pgtest\pgdata -l D:\pgtest\pg.log ^
--          -o "-p 5433 -c listen_addresses=127.0.0.1" -w start
--   5) 建库 + 本脚本：
--      psql -h 127.0.0.1 -p 5433 -U postgres -d postgres -c "CREATE DATABASE demo;"
--      psql -h 127.0.0.1 -p 5433 -U postgres -d demo -f scripts/seed_pg_live.sql
--   6) 验证（先打印驱动返回的 Python 类型，再跑导入并做 31 项断言）：
--      backend\venv\Scripts\python.exe scripts/verify_pg_live.py --port 5433 --database demo
--   7) 关闭：
--      D:\pgtest\pgsql\bin\pg_ctl.exe -D D:\pgtest\pgdata -m fast -w stop
--
-- 执行方式（psql 或 pgAdmin 均可）：
--   psql -h 127.0.0.1 -p 5433 -U postgres -d demo -f scripts/seed_pg_live.sql

DROP TABLE IF EXISTS "pg_orders";
DROP TABLE IF EXISTS "pg_wide_types";
DROP TABLE IF EXISTS "pg_uuid_pk";
DROP TABLE IF EXISTS "pg_all_nulls";
DROP TABLE IF EXISTS "order detail";
DROP TABLE IF EXISTS "UpperTable";

-- ── 1. 业务表：一个真实订单表的典型形态 ───────────────────────
CREATE TABLE "pg_orders" (
    id          BIGSERIAL PRIMARY KEY,
    order_no    UUID           NOT NULL DEFAULT gen_random_uuid(),
    amount      NUMERIC(12, 2) NOT NULL,
    paid        BOOLEAN        DEFAULT FALSE,
    meta        JSONB,
    tags        TEXT[],
    dur         INTERVAL,
    created_at  TIMESTAMPTZ    DEFAULT now(),
    raw         BYTEA,
    ip          INET
);
COMMENT ON TABLE "pg_orders" IS '真实入库验证：覆盖 Decimal/UUID/dict/list/timedelta/bytes';

INSERT INTO "pg_orders" (order_no, amount, paid, meta, tags, dur, created_at, raw, ip) VALUES
 ('11111111-1111-4111-8111-111111111111', 99.50, TRUE,
  '{"k": "v", "n": 1}'::jsonb, ARRAY['red', 'blue'],
  INTERVAL '1 day 02:03:04', '2026-03-01 08:30:00+08', '\xdeadbeef'::bytea,
  '192.168.1.7'),
 ('22222222-2222-4222-8222-222222222222', 0.10, FALSE,
  '{"k": "w", "arr": [1, 2]}'::jsonb, ARRAY[]::text[],
  INTERVAL '00:00:30', '2026-03-02 09:00:00+08', NULL,
  '10.0.0.1'),
 ('33333333-3333-4333-8333-333333333333', 1234567.89, NULL,
  NULL, NULL, NULL, NULL, NULL, NULL);

-- ── 2. 宽类型表：一列一个类型，逐列看落库结果 ─────────────────
CREATE TABLE "pg_wide_types" (
    id          BIGSERIAL PRIMARY KEY,
    c_numeric   NUMERIC(20, 4),
    c_uuid      UUID,
    c_json      JSON,
    c_jsonb     JSONB,
    c_int_arr   INTEGER[],
    c_bool_arr  BOOLEAN[],
    c_interval  INTERVAL,
    c_date      DATE,
    c_time      TIME,
    c_timetz    TIME WITH TIME ZONE,
    c_ts        TIMESTAMP,
    c_tstz      TIMESTAMP WITH TIME ZONE,
    c_bytea     BYTEA,
    c_inet      INET,
    c_cidr      CIDR,
    c_macaddr   MACADDR,
    c_bool      BOOLEAN,
    c_char      CHAR(5),
    c_varchar   VARCHAR(32),
    c_text      TEXT,
    c_real      REAL,
    c_double    DOUBLE PRECISION,
    c_money     MONEY,
    c_point     POINT,
    c_int8      BIGINT,
    c_int2      SMALLINT
);

INSERT INTO "pg_wide_types" VALUES (
    DEFAULT,
    12345.6789,
    '44444444-4444-4444-8444-444444444444',
    '{"a": 1}',
    '{"b": [1, 2, 3]}',
    ARRAY[1, 2, 3],
    ARRAY[TRUE, FALSE],
    INTERVAL '3 days 04:05:06',
    DATE '2026-05-20',
    TIME '13:45:00',
    TIMETZ '13:45:00+08',
    TIMESTAMP '2026-05-20 13:45:00',
    TIMESTAMPTZ '2026-05-20 13:45:00+08',
    '\x00ff10'::bytea,
    '172.16.0.9',
    '192.168.0.0/24',
    '08:00:27:12:34:56',
    TRUE,
    'AB',
    'hello',
    '世界',
    1.5,
    2.718281828459045,
    '1234.56'::money,
    '(1.5,2.5)',
    9223372036854775807,
    32767
);

-- ── 3. uuid 主键表：id 列不是 INTEGER，不能当自增主键 ─────────
CREATE TABLE "pg_uuid_pk" (
    id      UUID PRIMARY KEY,
    label   TEXT
);
INSERT INTO "pg_uuid_pk" VALUES
 ('55555555-5555-4555-8555-555555555555', 'first'),
 ('66666666-6666-4666-8666-666666666666', 'second');

-- ── 4. 全 NULL 表：空值不能被当成 0 或空串 ────────────────────
CREATE TABLE "pg_all_nulls" (
    id       BIGSERIAL PRIMARY KEY,
    n_num    NUMERIC(10, 2),
    n_uuid   UUID,
    n_jsonb  JSONB,
    n_arr    INTEGER[],
    n_ts     TIMESTAMPTZ,
    n_bool   BOOLEAN
);
INSERT INTO "pg_all_nulls" (n_num, n_uuid, n_jsonb, n_arr, n_ts, n_bool)
VALUES (NULL, NULL, NULL, NULL, NULL, NULL);

-- ── 5. 表名含空格：应消毒为 order_detail ──────────────────────
CREATE TABLE "order detail" (
    id       BIGSERIAL PRIMARY KEY,
    qty      INTEGER,
    price    NUMERIC(10, 2)
);
INSERT INTO "order detail" (qty, price) VALUES (2, 19.99), (5, 4.50);

-- ── 6. 大写表名：PG 不加引号会折叠成小写，双引号建才保留 ──────
CREATE TABLE "UpperTable" (
    id       BIGSERIAL PRIMARY KEY,
    name     TEXT
);
INSERT INTO "UpperTable" (name) VALUES ('case_sensitive');

-- 让 psql 输出一眼能看到建了几张
SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename;
