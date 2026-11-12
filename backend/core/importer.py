"""
数据导入引擎：Excel/CSV/MySQL/PostgreSQL → SQLite

每个域一个独立的 SQLite 数据库文件，表名无前缀。
"""
import csv
import itertools
import json
import logging
import re
import sqlite3
import unicodedata
import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

import openpyxl

from config import Config

logger = logging.getLogger(__name__)

# 单表列数上限（SQLite 硬上限 2000；这里留出余量并给出友好报错）
MAX_IMPORT_COLUMNS = 1000
# 判断"最后一列有内容"时采样的行数（防幽灵列把表撑宽）
_SAMPLE_ROWS_FOR_WIDTH = 200


def _has_content(v) -> bool:
    return v is not None and str(v).strip() != ""


def _last_meaningful_column(headers: list, sample_rows: list) -> int:
    """
    返回"最后一个有内容的列"的列号（1-based，0 表示整表空）。

    用途：Excel 右侧残留的空单元格/格式会让 openpyxl 的 max_column 远大于
    真实列数（表头是一堆 None），裁剪掉可避免 SQLite "too many columns"。
    """
    last = 0
    for i, h in enumerate(headers):
        if _has_content(h):
            last = i + 1
    for row in sample_rows:
        for i, v in enumerate(row):
            if _has_content(v) and i + 1 > last:
                last = i + 1
    return last


# ─── 脏输入加固（人编辑过的 Excel/CSV 比程序生成的脏得多） ───────

# 日期语义的列名（词边界，避免 one_time_fee / sentiment 这类误判）
_DATE_HEADER_RE = re.compile(r"(^|_)(date|time|month|year|day|dt)($|_)|日期|时间|年月")
# Excel 日期序列号合理区间（1954-09 ~ 2064-05）
_SERIAL_MIN, _SERIAL_MAX = 20000, 60000
_SERIAL_EPOCH = datetime(1899, 12, 30)


def _normalize_value(v):
    """
    datetime/date/time → 字符串。

    sqlite3 的默认日期适配器在 Python 3.12 已弃用（将来会移除），届时直接绑定
    datetime 会报 "Error binding parameter"；这里统一转成文本，顺带把格式规整为
    YYYY-MM-DD（date）与 YYYY-MM-DD HH:MM:SS（datetime）。
    """
    if isinstance(v, datetime):
        # read_only 模式下 openpyxl 把「日期单元格」也返回成零点 datetime，
        # 这种按纯日期输出，避免日期列统一变成 "00:00:00" 结尾
        if v.hour == v.minute == v.second == v.microsecond == 0:
            return v.strftime("%Y-%m-%d")
        return v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, date):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, (time,)):
        return v.strftime("%H:%M:%S")
    return v


def _excel_serial_to_date(v):
    """Excel 日期序列号（如 45000）→ 'YYYY-MM-DD'；非数值原样返回"""
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, (int, float)) and float(v).is_integer() and _SERIAL_MIN <= v <= _SERIAL_MAX:
        try:
            return (_SERIAL_EPOCH + timedelta(days=int(v))).strftime("%Y-%m-%d")
        except (OverflowError, ValueError):
            return v
    return v


def _detect_serial_date_columns(headers: list, sample_rows: list) -> dict:
    """
    识别"列名有日期语义、但值却是 Excel 序列号"的列 → 需要转换。

    场景：表格在生成/导出时日期被写成了数字（45000 而不是 2025-03-15），
    或列名是"入职日期"而整列都是数字。这类列不转换的话，时间类查询全废。
    """
    converters: dict = {}
    for i, h in enumerate(headers):
        if not _DATE_HEADER_RE.search(str(h)):
            continue
        nums = [
            r[i] for r in sample_rows
            if i < len(r) and isinstance(r[i], (int, float)) and not isinstance(r[i], bool)
        ]
        if len(nums) >= 3 and all(
            float(n).is_integer() and _SERIAL_MIN <= n <= _SERIAL_MAX for n in nums
        ):
            converters[h] = _excel_serial_to_date
    return converters


def _forward_fill(row) -> list:
    """合并单元格在 read_only 下只有左上一格有值：向右填充还原（用于表头）"""
    out: list = []
    last = None
    for v in row:
        if _has_content(v):
            last = v
        out.append(last)
    return out


def _looks_multilevel(top_row, sub_row) -> bool:
    """
    两级表头判定：首行非空列占比 ≤50%（合并单元格留下的空格）且第二行更"满"。
    门槛放高是有意的——误判会把数据值混进列名，比不识别更糟。
    """
    used = max(len(top_row), len(sub_row))
    if used < 2:
        return False
    top_nonempty = sum(1 for v in top_row if _has_content(v))
    sub_nonempty = sum(1 for v in sub_row if _has_content(v))
    if top_nonempty < 2 or top_nonempty >= sub_nonempty:
        return False
    return (1 - top_nonempty / used) >= 0.5


def _merge_multilevel_headers(top_row, sub_row) -> list:
    """
    两级表头合并为单级列名："2024年" + "销量" → "2024年_销量"。

    只在明显是"分组表头"时才做（合并单元格会留下大片空格）：
    首行非空列占比 ≤50% 且第二行是满的——避免把"表头有空洞"的普通表误判。
    """
    top = _forward_fill(list(top_row))
    merged: list = []
    for i in range(max(len(top), len(sub_row))):
        t = top[i] if i < len(top) else None
        s = sub_row[i] if i < len(sub_row) else None
        t_s = str(t).strip() if _has_content(t) else ""
        s_s = str(s).strip() if _has_content(s) else ""
        if t_s and s_s and t_s != s_s:
            merged.append(f"{t_s}_{s_s}")
        else:
            merged.append(s_s or t_s)
    return merged


# ─── 自定义域持久化 ─────────────────────────────────────────────

def _custom_domains_path() -> Path:
    return Path(Config.CUSTOM_DOMAINS_FILE)


def load_custom_domains() -> dict[str, dict]:
    """加载自定义域列表 → {key: {label}}"""
    path = _custom_domains_path()
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_custom_domains(domains: dict[str, dict]) -> None:
    """保存自定义域列表"""
    path = _custom_domains_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(domains, f, ensure_ascii=False, indent=2)


def register_custom_domain(key: str, label: str) -> None:
    """注册一个新的自定义域"""
    domains = load_custom_domains()
    domains[key] = {"label": label}
    save_custom_domains(domains)


# ─── 类型推断 ─────────────────────────────────────────────────

def _infer_sqlite_type(values: list) -> str:
    """根据样本值推断 SQLite 列类型"""
    for v in values:
        if v is None:
            continue
        s = str(v).strip()
        if not s:
            continue
        if re.match(r"^-?\d+\.\d+$", s):
            return "REAL"
        if re.match(r"^-?\d+$", s):
            continue
        if s.lower() in ("true", "false"):
            continue
        if re.match(r"\d{4}-\d{2}-\d{2}", s):
            return "TEXT"
        return "TEXT"
    return "INTEGER"


# ─── 通用表创建 + 插入逻辑 ────────────────────────────────────

def _dedupe_headers(headers: list[str]) -> list[str]:
    """
    表头列名去重：Excel/CSV 可能出现重复列名（如两个"补考"），
    SQLite 建表不允许同名列（duplicate column name）。
    重复列追加序号且避开已占用名：补考 → 补考_2、补考_3
    （若原表头已有"补考_2"，则下一个重复列顺延为"补考_3"）
    """
    taken: set[str] = set()
    result: list[str] = []
    for h in headers:
        # 引号消毒：双引号会破坏 SQL 拼接（"a"b" 语法错误/注入），统一移除
        name = h.replace('"', "")
        if name in taken:
            i = 2
            while f"{h}_{i}" in taken:
                i += 1
            name = f"{h}_{i}"
        taken.add(name)
        result.append(name)
    return result


def _create_and_insert(
    conn: sqlite3.Connection,
    table_name: str,
    headers: list[str],
    rows_iter,
    progress_callback=None,
    column_converters: dict | None = None,
) -> int:
    """创建表并批量插入数据，返回插入行数。
    progress_callback(rows_in_table) 可选，每批插入后调用。
    column_converters: {列名: 值转换函数}，如 Excel 序列号日期列
    """
    cursor = conn.cursor()

    # 列名去重（Excel/CSV 两条导入路径都经过此处收口）
    headers = _dedupe_headers(headers)
    # 按列下标准备转换器 + 统一的 datetime 归一化
    _convs = [(column_converters or {}).get(h) for h in headers]

    def _prep(row) -> tuple:
        out = []
        for i in range(len(headers)):
            v = row[i] if i < len(row) else None
            conv = _convs[i]
            if conv is not None:
                v = conv(v)
            out.append(_normalize_value(v))
        return tuple(out)

    # 采样前 100 行推断类型（先转换再推断，保证类型与实际入库值一致）
    sample_values = {h: [] for h in headers}
    sample_rows = []
    row_count = 0
    for row in rows_iter:
        prepared = _prep(row)
        if row_count < 100:
            sample_rows.append(prepared)
            for i, h in enumerate(headers):
                sample_values[h].append(prepared[i])
        row_count += 1
        if row_count >= 100:
            break

    col_types = {h: _infer_sqlite_type(sample_values[h]) for h in headers}

    # DROP + CREATE
    cursor.execute(f'DROP TABLE IF EXISTS "{table_name}"')
    col_defs = []
    pk_set = False
    for h in headers:
        col_type = col_types[h]
        if (h.lower() == "id" or h.endswith("_id")) and col_type == "INTEGER" and not pk_set:
            col_defs.append(f'"{h}" INTEGER PRIMARY KEY')
            pk_set = True
        else:
            col_defs.append(f'"{h}" {col_type}')
    if not pk_set and "id" not in [h.lower() for h in headers]:
        col_defs.insert(0, "id INTEGER PRIMARY KEY AUTOINCREMENT")

    cursor.execute(f'CREATE TABLE "{table_name}" ({", ".join(col_defs)})')

    # 批量插入（加大批次减少 commit 开销）
    quoted_h = ", ".join(f'"{h}"' for h in headers)
    placeholders = ", ".join(["?" for _ in headers])
    sql_insert = f'INSERT OR IGNORE INTO "{table_name}" ({quoted_h}) VALUES ({placeholders})'

    batch = []
    actual_count = 0
    BATCH_SIZE = 10000

    # 先插入已采样的行（采样阶段已完成转换与归一化）
    for row in sample_rows:
        batch.append(row)
        actual_count += 1
        if len(batch) >= BATCH_SIZE:
            cursor.executemany(sql_insert, batch)
            batch = []
            if progress_callback:
                progress_callback(actual_count)

    # 继续插入剩余行
    for row in rows_iter:
        batch.append(_prep(row))
        actual_count += 1
        if len(batch) >= BATCH_SIZE:
            cursor.executemany(sql_insert, batch)
            batch = []
            if progress_callback:
                progress_callback(actual_count)

    if batch:
        cursor.executemany(sql_insert, batch)

    conn.commit()
    return actual_count


# ─── Excel 导入 ──────────────────────────────────────────────

def _apply_sqlite_pragmas(conn: sqlite3.Connection) -> None:
    """设置 SQLite 高性能参数，加速批量导入"""
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=OFF")
    conn.execute("PRAGMA page_size=65536")
    conn.execute("PRAGMA cache_size=-65536")  # 64 MB 缓存
    conn.execute("PRAGMA temp_store=MEMORY")


def import_excel(file_path: str, domain: str, progress_tracker=None) -> dict:
    """
    导入 Excel 文件：每个 sheet → 一张表（无前缀）

    progress_tracker: 可选的 ProgressTracker，用于实时推送进度
    Returns: {"tables": [{"name": str, "rows": int}], "error": str | None}
    """
    db_path = Config.get_db_path(domain)
    imported_tables = []

    try:
        # data_only=True：读公式缓存值（如 Excel 的 ROW() 公式列），
        # 否则公式字符串 '=ROW(A2)-1' 会被当作文本导入
        wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
    except Exception as e:
        return {"tables": [], "error": f"无法打开 Excel 文件: {e}"}

    if progress_tracker:
        progress_tracker.set_importing(len(wb.sheetnames))

    conn = sqlite3.connect(db_path)
    try:
        _apply_sqlite_pragmas(conn)

        for idx, sheet_name in enumerate(wb.sheetnames):
            ws = wb[sheet_name]
            # 表名消毒：sheet 名可能含特殊字符（引号/分号等），直接拼 SQL 会报错或注入
            table_name = re.sub(r"[^\w]", "_", sheet_name)

            try:
                rows_iter_all = ws.iter_rows(min_row=1, max_row=2, values_only=True)
                r1 = next(rows_iter_all, None)
                r2 = next(rows_iter_all, None)
            except StopIteration:
                continue

            # 标题行识别：首行只有 1 个非空单元格、第二行有多个非空单元格
            # → 首行是表标题（如"XX期中考试成绩"），第二行才是真实表头
            def _nonempty(row):
                return sum(1 for v in row if v is not None and str(v).strip() != "")

            if r1 is not None and r2 is not None and _nonempty(r1) == 1 and _nonempty(r2) > 1:
                headers_row = r2
                data_start_row = 3
            elif _looks_multilevel(r1, r2):
                # 两级表头（常见于合并单元格分组表头）：合并为单级列名
                headers_row = _merge_multilevel_headers(r1, r2)
                data_start_row = 3
                logger.info("表 %s 识别为两级表头，已合并列名", sheet_name)
            else:
                headers_row = r1
                data_start_row = 2

            if headers_row is None:
                continue

            # 幽灵列裁剪：Excel 右侧残留的空单元格/格式会把 openpyxl 的
            # max_column 撑到几千（表头全是 None），若原样建表会顶爆 SQLite 的
            # 2000 列上限，报 "too many columns on Sheet1"（实测用户上传踩过）。
            # 规则：保留到"表头非空 或 采样数据非空"的最后一列，其余丢弃。
            raw_headers = list(headers_row)
            sample_rows = list(
                ws.iter_rows(min_row=data_start_row,
                             max_row=data_start_row + _SAMPLE_ROWS_FOR_WIDTH - 1,
                             values_only=True)
            )
            last_col = _last_meaningful_column(raw_headers, sample_rows)
            if last_col == 0:
                continue  # 整表空
            if last_col > MAX_IMPORT_COLUMNS:
                return {
                    "tables": imported_tables,
                    "error": (
                        f"导入失败: 工作表 {sheet_name} 有 {last_col} 列，"
                        f"超过单表上限 {MAX_IMPORT_COLUMNS} 列。"
                        f"请删除多余的空列（Excel 里选中最右侧空列整列删除并保存）后重试"
                    ),
                }
            if last_col < len(raw_headers):
                logger.info("表 %s 裁剪幽灵列: %d → %d", sheet_name, len(raw_headers), last_col)
            headers_row = raw_headers[:last_col]

            headers = [str(h).strip() if h else f"col_{i}" for i, h in enumerate(headers_row)]
            if not headers:
                continue

            # 构造进度回调
            def _progress_cb(rows_count, _tn=table_name, _td=idx):
                if progress_tracker:
                    progress_tracker.update_table_progress(_tn, rows_count, _td)

            # 采样行已消费，拼回迭代器（采样行 → 首个生成器，之后继续读剩余行）
            rows_iter = itertools.chain(
                sample_rows,
                ws.iter_rows(min_row=data_start_row + len(sample_rows), values_only=True),
            )
            # 列名有日期语义、值却是 Excel 序列号（如 45000）→ 转成 YYYY-MM-DD
            date_converters = _detect_serial_date_columns(headers, sample_rows)
            if date_converters:
                logger.info("表 %s 检测到序列号日期列: %s", table_name, list(date_converters))
            actual_count = _create_and_insert(
                conn, table_name, headers, rows_iter,
                progress_callback=_progress_cb,
                column_converters=date_converters,
            )
            imported_tables.append({"name": table_name, "rows": actual_count})

            # 表完成后再通知一次（确保 progress 更新到整表完成）
            if progress_tracker:
                progress_tracker.update_table_progress(table_name, actual_count, idx + 1)

        return {"tables": imported_tables, "error": None}
    except Exception as e:
        return {"tables": imported_tables, "error": f"导入失败: {e}"}
    finally:
        conn.close()
        wb.close()


# ─── CSV 导入 ─────────────────────────────────────────────────

def import_csv(file_path: str, domain: str, table_name: str | None = None, progress_tracker=None) -> dict:
    """导入 CSV 文件 → 一张表（无前缀）"""
    db_path = Config.get_db_path(domain)

    if not table_name:
        table_name = Path(file_path).stem
    table_name = re.sub(r"[^\w]", "_", table_name)

    # 流式读取：文件句柄保持打开直到导入完成（避免全量读入内存）
    # 编码兜底：Excel「另存为 CSV」多为 GBK/GB18030，直接用 utf-8 会 UnicodeDecodeError
    f = None
    for enc in ("utf-8-sig", "gb18030"):
        try:
            f_try = open(file_path, "r", encoding=enc, newline="")
            f_try.read(4096)  # 探测：能解码才认为编码正确
            f_try.seek(0)
            f = f_try
            if enc != "utf-8-sig":
                logger.info("CSV 以 %s 编码读取: %s", enc, file_path)
            break
        except UnicodeDecodeError:
            f_try.close()
    if f is None:
        return {
            "tables": [],
            "error": "无法读取 CSV 文件: 编码无法识别（请用 Excel 另存为 UTF-8 后重试）",
        }
    try:
        reader = csv.reader(f)
        headers = next(reader)
        # 幽灵列裁剪：CSV 行尾多余逗号会产生大量空列，原样建表会顶爆 SQLite
        # 列数上限（同 Excel 路径，见 _last_meaningful_column）
        sample_rows = []
        for _ in range(_SAMPLE_ROWS_FOR_WIDTH):
            try:
                sample_rows.append(next(reader))
            except StopIteration:
                break
        last_col = _last_meaningful_column(headers, sample_rows)
        if last_col == 0:
            return {"tables": [], "error": "CSV 文件无有效表头"}
        if last_col > MAX_IMPORT_COLUMNS:
            return {
                "tables": [],
                "error": (
                    f"导入失败: CSV 文件有 {last_col} 列，超过单表上限 "
                    f"{MAX_IMPORT_COLUMNS} 列，请清理多余的空列后重试"
                ),
            }
        if last_col < len(headers):
            logger.info("表 %s 裁剪幽灵列: %d → %d", table_name, len(headers), last_col)
        headers = headers[:last_col]
        # 空表头补 col_N（与 Excel 一致，避免表头缺失导致数据错位）
        headers = [h.strip() if h and h.strip() else f"col_{i}" for i, h in enumerate(headers)]

        if progress_tracker:
            progress_tracker.set_importing(1)

        conn = sqlite3.connect(db_path)
        try:
            _apply_sqlite_pragmas(conn)

            def _progress_cb(rows_count):
                if progress_tracker:
                    progress_tracker.update_table_progress(table_name, rows_count, 0)

            # 采样行已消费，拼回迭代器
            rows_iter = itertools.chain(sample_rows, reader)
            actual_count = _create_and_insert(conn, table_name, headers, rows_iter, progress_callback=_progress_cb)

            if progress_tracker:
                progress_tracker.update_table_progress(table_name, actual_count, 1)

            return {"tables": [{"name": table_name, "rows": actual_count}], "error": None}
        except Exception as e:
            return {"tables": [], "error": f"导入失败: {e}"}
        finally:
            conn.close()
    except Exception as e:
        return {"tables": [], "error": f"无法读取 CSV 文件: {e}"}
    finally:
        f.close()


# ─── 数据库类型映射 ────────────────────────────────────────────

# 方言相关 SQL 集中一处：便于逐条断言"没有把 MySQL 的语句抄到 PG 分支"。
# 历史 bug 的类型：SHOW TABLES / DESCRIBE 是 MySQL 专有，pg_tables 是 PG 专有，
# 两者混用会直接报语法错误（而不是返回空），用户看到的是"连接成功但零张表"。
REMOTE_SQL = {
    "mysql": {
        "list_tables": "SHOW TABLES",
        # MySQL 标识符用反引号
        "describe": "DESCRIBE `{table}`",
        "select_all": "SELECT * FROM `{table}`",
    },
    "postgresql": {
        # pg_tables 只含当前库，且 schemaname='public' 才是用户默认 schema
        "list_tables": "SELECT tablename FROM pg_tables WHERE schemaname = 'public'",
        # information_schema 的列名是 snake_case 小写，%s 为 psycopg2 占位符
        "describe": (
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_name = %s AND table_schema = 'public' ORDER BY ordinal_position"
        ),
        # PG 标识符用双引号（大写/保留字表名不加引号会被折叠成小写）
        "select_all": 'SELECT * FROM "{table}"',
    },
}

# 整数型 token（按完整词匹配，不能用子串——见下方 _map_db_type_to_sqlite）
_INT_TOKENS = {
    "int", "integer", "bigint", "smallint", "tinyint", "mediumint",
    "int2", "int4", "int8",
    "serial", "bigserial", "smallserial", "serial2", "serial4", "serial8",
}
_REAL_TOKENS = {
    "float", "float4", "float8", "double", "real",
    "decimal", "numeric", "dec", "fixed",
}
# `money` 故意不放进 _REAL_TOKENS：psycopg2 把 PG 的 money 解成**按 lc_monetary
# 本地化的字符串**（实测 `'$1,234.56'`），不是 float/Decimal。声明成 REAL 会
# 让数值列里躺着无法解析的文本——SQLite 动态类型不报错，但 SUM()/AVG() 会把它
# 当 0，聚合静默出错（真机实测：c_money 声明 REAL、typeof() 返回 text）。
# 落到 TEXT 至少声明与内容一致；需要数值分析时应在查询里显式 `money::numeric`。
_BOOL_TOKENS = {"boolean", "bool"}

# SQLite 的 INTEGER 是有符号 64 位；MySQL 的 BIGINT UNSIGNED 能存到 2^64-1。
# 实测 18446744073709551615 绑定会抛 OverflowError 并中断整批。
_SQLITE_INT_MIN = -(2 ** 63)
_SQLITE_INT_MAX = 2 ** 63 - 1


def _map_db_type_to_sqlite(type_str: str) -> str:
    """将 MySQL/PostgreSQL 类型映射为 SQLite 类型

    必须按**完整词**匹配：旧实现用 `"INT" in t` 判断，`POINT`（几何点）、
    `INTERVAL`（时间间隔）、`PRINT` 都会命中 `INT`，被错误建成 INTEGER 列。
    同理 `REAL` 是 `REALTY` 等词的前缀，子串匹配同样会误伤。

    解析步骤：去掉长度/精度修饰 → 小写 → 按空格与下划线切词 → 集合取交。
    `numeric(10,2)` → {numeric}；`timestamp with time zone` → {timestamp, with,
    time, zone}（落到 TEXT）；`double precision` → {double, precision}（REAL）。
    """
    t = (type_str or "").strip()
    base = re.sub(r"\([^)]*\)", "", t).strip().lower()
    tokens = set(re.split(r"[\s_]+", base))
    if tokens & _BOOL_TOKENS:
        return "INTEGER"
    # BIGINT UNSIGNED 上限 2^64-1 超出 SQLite 有符号 64 位，落 TEXT 保精度。
    # 不能落 REAL：18 位整数转双精度只剩 15~16 位有效数字，主键会撞号。
    if "bigint" in tokens and "unsigned" in tokens:
        return "TEXT"
    if tokens & _INT_TOKENS:
        return "INTEGER"
    if tokens & _REAL_TOKENS:
        return "REAL"
    return "TEXT"


def _coerce_value(v):
    """把远程驱动返回的 Python 原生对象压成 sqlite3 可绑定的类型

    psycopg2 默认把 PG 类型解成真实 Python 对象，而 sqlite3 的绑定层只认
    None/int/float/str/bytes。探针实测（scripts/_probe_pg_types.py）：

        Decimal(NUMERIC)   FAIL  InterfaceError
        UUID(uuid)         FAIL  InterfaceError
        dict(list)(jsonb)  FAIL  InterfaceError
        list(ARRAY)        FAIL  InterfaceError
        timedelta(interval)FAIL  InterfaceError

    关键点：`executemany` 遇到任一不可绑定值会抛异常并**整批放弃**，
    结果是整张表进 failed —— 不是某一格 NULL，是一张表都没进来。
    一个含 NUMERIC 金额或 UUID 主键的 PG 库，基本上每张表都会踩到。

    取舍说明：NUMERIC→float 会丢十进制精度（SQLite 无 Decimal 类型，
    REAL 只有双精度）。金额场景若需绝对精确，应在查询层用 ROUND 收敛，
    而不是指望存储层保留 Decimal —— SQLite 本身做不到。
    """
    if v is None:
        return None
    # bool 是 int 的子类，必须排在 int 判断之前（否则会原样透传 True）
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, int):
        # 超范围整数（MySQL BIGINT UNSIGNED 最大 2^64-1）转文本保精度。
        # 不能转 float：18 位整数进双精度会丢末尾数字，主键直接撞号。
        if v < _SQLITE_INT_MIN or v > _SQLITE_INT_MAX:
            return str(v)
        return v
    if isinstance(v, (float, str)):
        return v
    if isinstance(v, bytes):
        return v
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, memoryview):
        return bytes(v)
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, timedelta):
        # str(timedelta) 形如 "1 day, 0:00:00"，可读且可逆性要求不高
        return str(v)
    if isinstance(v, datetime):
        # 用空格分隔（而非 isoformat 默认的 T），与 SQLite 默认适配器保持一致，
        # 避免新旧数据混存两种写法导致字符串比较排序错乱
        return v.isoformat(sep=" ")
    if isinstance(v, (date, time)):
        return v.isoformat()
    if isinstance(v, (dict, list, tuple)):
        # jsonb / ARRAY：存 JSON 文本，下游用 json_extract 取值
        return json.dumps(v, ensure_ascii=False, default=str)
    return str(v)


# ─── MySQL / PostgreSQL 导入 ──────────────────────────────────

def _import_from_db(
    db_type: str,
    conn_params: dict,
    domain: str,
    tables_to_import: list[str] | None = None,
) -> dict:
    """通用数据库导入：远程数据库 → 本地 SQLite（无前缀）"""
    db_path = Config.get_db_path(domain)
    imported_tables = []

    remote_conn = None
    try:
        if db_type == "mysql":
            import pymysql
            remote_conn = pymysql.connect(
                host=conn_params.get("host", "127.0.0.1"),
                port=int(conn_params.get("port", 3306)),
                user=conn_params.get("user", "root"),
                password=conn_params.get("password", ""),
                database=conn_params.get("database", ""),
                charset="utf8mb4",
                connect_timeout=10,
            )
        elif db_type == "postgresql":
            import psycopg2
            remote_conn = psycopg2.connect(
                host=conn_params.get("host", "127.0.0.1"),
                port=int(conn_params.get("port", 5432)),
                user=conn_params.get("user", "postgres"),
                password=conn_params.get("password", ""),
                dbname=conn_params.get("database", ""),
                connect_timeout=10,
            )
        else:
            return {"tables": [], "failed": [], "error": f"不支持的数据库类型: {db_type}"}
    except Exception as e:
        return {"tables": [], "failed": [], "error": f"连接 {db_type} 失败: {e}"}

    local_conn = sqlite3.connect(db_path)
    failed: list[dict] = []
    try:
        remote_cursor = remote_conn.cursor()

        if tables_to_import:
            table_names = tables_to_import
        else:
            remote_cursor.execute(REMOTE_SQL[db_type]["list_tables"])
            table_names = [row[0] for row in remote_cursor.fetchall()]

        for tname in table_names:
            safe_name = re.sub(r"[^\w]", "_", tname)
            try:
                describe_sql = REMOTE_SQL[db_type]["describe"]
                if db_type == "mysql":
                    remote_cursor.execute(describe_sql.format(table=tname))
                else:
                    remote_cursor.execute(describe_sql, (tname,))
                columns_info = remote_cursor.fetchall()
                col_names = [col[0] for col in columns_info]
                col_types_raw = [col[1] for col in columns_info]

                if not col_names:
                    continue

                # 列名引号消毒（与 Excel/CSV 路径一致，防 SQL 拼接破坏）
                col_names = [c.replace('"', "") for c in col_names]

                sqlite_types = [_map_db_type_to_sqlite(t) for t in col_types_raw]

                local_conn.cursor().execute(f'DROP TABLE IF EXISTS "{safe_name}"')
                col_defs = []
                pk_set = False
                lowered = {c.lower() for c in col_names}
                for name, stype in zip(col_names, sqlite_types):
                    # 裸 id 也应当主键。此前只认 `*_id`，遇到最常见的
                    # `id BIGINT` 会走 else 分支，随后又插一列自增 `id`，
                    # 建表直接 duplicate column name，整表被跳过（静默丢表）。
                    lname = name.lower()
                    if (lname == "id" or lname.endswith("_id")) and stype == "INTEGER" and not pk_set:
                        col_defs.append(f'"{name}" INTEGER PRIMARY KEY')
                        pk_set = True
                    else:
                        col_defs.append(f'"{name}" {stype}')
                # 已有名为 id 的列（任何类型）时不能再插自增 id，否则重名
                if not pk_set and "id" not in lowered:
                    col_defs.insert(0, "id INTEGER PRIMARY KEY AUTOINCREMENT")
                local_conn.cursor().execute(
                    f'CREATE TABLE "{safe_name}" ({", ".join(col_defs)})'
                )
                local_conn.commit()

                remote_cursor.execute(REMOTE_SQL[db_type]["select_all"].format(table=tname))

                quoted_h = ", ".join(f'"{h}"' for h in col_names)
                placeholders = ", ".join(["?" for _ in col_names])
                sql_insert = f'INSERT OR IGNORE INTO "{safe_name}" ({quoted_h}) VALUES ({placeholders})'
                local_cursor = local_conn.cursor()

                actual_count = 0
                while True:
                    rows = remote_cursor.fetchmany(5000)
                    if not rows:
                        break
                    # 必须逐值压平：psycopg2 会返回 Decimal/UUID/dict/timedelta，
                    # 这些类型 sqlite3 绑定层不认，executemany 会整批失败，
                    # 表现为"这张表没导进来"而不是"这几格为空"。
                    batch = [tuple(_coerce_value(v) for v in row) for row in rows]
                    local_cursor.executemany(sql_insert, batch)
                    actual_count += len(batch)
                local_conn.commit()

                imported_tables.append({"name": safe_name, "rows": actual_count})
            except Exception as e:
                # 单表失败不能静默跳过：以前这里只有 continue，导入照样返回
                # error=None，用户以为 N 张表都进来了，实际少了几张——数据缺失
                # 在下游是查不出来的（查询只是结果偏少，不会报错）。改为记账上报。
                failed.append({"table": tname, "error": f"{type(e).__name__}: {e}"})
                # 已写入的行要撤销：executemany 逐行执行，中途抛错不会回滚前面
                # 的行。实测 huge_ids 报 failed 但表里留了 1 行——failed 的语义
                # 是"整表没导入"，半截表比没表更危险（下游查到少量数据，看不出
                # 少了一半）。这里回滚并删表，保持"要么整张、要么没有"。
                try:
                    local_conn.rollback()
                    local_conn.execute(f'DROP TABLE IF EXISTS "{safe_name}"')
                    local_conn.commit()
                except Exception:
                    pass
                continue

        if failed and not imported_tables:
            return {"tables": [], "failed": failed,
                    "error": f"全部 {len(failed)} 张表导入失败: {failed[0]['error']}"}
        return {"tables": imported_tables, "failed": failed, "error": None}
    except Exception as e:
        return {"tables": imported_tables, "failed": failed,
                "error": f"导入失败: {e}"}
    finally:
        remote_conn.close()
        local_conn.close()


def import_from_mysql(conn_params: dict, domain: str, tables: list[str] | None = None) -> dict:
    """从 MySQL 导入数据"""
    return _import_from_db("mysql", conn_params, domain, tables)


def import_from_postgresql(conn_params: dict, domain: str, tables: list[str] | None = None) -> dict:
    """从 PostgreSQL 导入数据"""
    return _import_from_db("postgresql", conn_params, domain, tables)
