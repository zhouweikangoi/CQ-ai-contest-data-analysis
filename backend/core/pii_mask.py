# -*- coding: utf-8 -*-
"""出网脱敏：把送进大模型的标识性字段替换掉。

为什么需要这一层
----------------
摘要、决策报告、表格问答、建模判型这四条链路会把结果集前 N 行随提示词发给
模型（分别 30 / 30 / 50 / 5 行），而赛题金融域的 clients 表含 client_name
与 contact_info。数据行出网无法完全避免——模型要看到数字才能写解读——但
标识性字段没有任何理由出去。

判定原则
--------
1. **只按列名判定，不看值**：避免把恰好长得像手机号的业务编码误伤；
2. **数值列一律不动**：模型要靠它算数、写结论；
3. 掩码保持可读（张*、138****1234），不破坏摘要语义；
4. **幂等**：含 `*` 的值视为已脱敏，原样返回。

这一层只作用于「发给模型的文本」，返回给用户的结果集仍是原始值——
数据在本机展示不构成出网。
"""
from __future__ import annotations

import json
import re

# 列名 → 敏感类型。判定顺序有意义：证件/电话/邮箱优先于姓名
_ID_RE = re.compile(r"(id_?card|idcard|身份证|证件|passport|护照)", re.I)
_PHONE_RE = re.compile(r"(phone|mobile|\btel\b|telephone|电话|手机|联系方式)", re.I)
_EMAIL_RE = re.compile(r"(e_?mail|邮箱)", re.I)
_BANK_RE = re.compile(r"(bank_?card|卡号|账号|account_?no)", re.I)
_ADDR_RE = re.compile(r"(address|addr|地址|住址|籍贯)", re.I)
_NAME_CN_RE = re.compile(r"(姓名|名字|联系人|客户名|患者名|医生名)")
_NAME_EN_RE = re.compile(
    r"^(full_?name|name)$"
    r"|(client|customer|patient|user|person|staff|doctor|nurse|employee|member|contact|manager)_?name$",
    re.I,
)
_INFO_RE = re.compile(r"(contact_info|profile|个人信息)", re.I)

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def kind_of(column: object) -> str | None:
    """列名 → 敏感类型（name / phone / email / id / bank / addr / info），非敏感返回 None。"""
    c = str(column or "").strip().strip('"').strip("`").strip()
    if not c:
        return None
    if _ID_RE.search(c):
        return "id"
    if _PHONE_RE.search(c):
        return "phone"
    if _EMAIL_RE.search(c):
        return "email"
    if _BANK_RE.search(c):
        return "bank"
    if _ADDR_RE.search(c):
        return "addr"
    if _INFO_RE.search(c):
        return "info"
    if _NAME_CN_RE.search(c) or _NAME_EN_RE.search(c):
        return "name"
    return None


def _already_masked(s: str) -> bool:
    return "*" in s


def _mask_name(s: str) -> str:
    if _CJK_RE.search(s):
        return s[0] + "*"          # 张三 → 张*；欧阳锋 → 欧*
    return (s[:2] + "***") if len(s) > 2 else "***"


def _mask_phone(s: str) -> str:
    digits = re.sub(r"\D", "", s)
    if len(digits) >= 8:
        return digits[:3] + "****" + digits[-4:]
    return "***"


def _mask_email(s: str) -> str:
    local, sep, domain = s.partition("@")
    if sep and domain:
        return (local[:1] or "*") + "***@" + domain
    return "***"


def _mask_id(s: str) -> str:
    if len(s) >= 10:
        return s[:4] + "*" * (len(s) - 8) + s[-4:]
    return "***"


def _mask_addr(s: str) -> str:
    return (s[:6] + "***") if len(s) > 6 else "***"


def _mask_info(s: str) -> str:
    """联系方式类：可能是 JSON、电话、邮箱或自由文本，按内容猜。"""
    t = s.strip()
    if t[:1] in "{[":
        try:
            return json.dumps(_mask_json(json.loads(t)), ensure_ascii=False)
        except (ValueError, TypeError):
            pass
    if "@" in t:
        return _mask_email(t)
    if re.fullmatch(r"[\d\-\s+()]{8,}", t):
        return _mask_phone(t)
    return _mask_addr(t)


_MASKERS = {
    "name": _mask_name,
    "phone": _mask_phone,
    "email": _mask_email,
    "id": _mask_id,
    "bank": _mask_id,
    "addr": _mask_addr,
    "info": _mask_info,
}


def mask_value(value: object, kind: str | None) -> object:
    """按类型脱敏单个值；非字符串、空值、已脱敏值原样返回。"""
    if not kind or value is None or isinstance(value, (int, float, bool)):
        return value
    s = str(value)
    if not s.strip() or _already_masked(s):
        return value
    fn = _MASKERS.get(kind)
    return fn(s) if fn else value


def _mask_json(obj: object) -> object:
    """保留 JSON 结构，只掩叶子；键名能判断类型时按类型掩。"""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            kk = kind_of(k) or "info"
            out[k] = _mask_json_leaf(v, kk)
        return out
    if isinstance(obj, list):
        return [_mask_json_leaf(v, "info") for v in obj]
    return _mask_json_leaf(obj, "info")


def _mask_json_leaf(v: object, kind: str) -> object:
    if isinstance(v, (dict, list)):
        return _mask_json(v)
    if isinstance(v, (int, float, bool)) or v is None:
        return v
    return mask_value(v, kind)


def mask_rows(columns: list, rows: list[list], *, limit: int | None = None) -> list[list]:
    """脱敏结果集；列名不含敏感字段时原样返回（零拷贝）。

    limit 只截取前 N 行（调用方本就只要前 N 行），返回行的列数与原行一致。
    """
    kinds = [kind_of(c) for c in columns]
    if not any(kinds):
        return rows[:limit] if limit else rows
    out: list[list] = []
    for row in (rows[:limit] if limit else rows):
        new_row = list(row)
        for i, kind in enumerate(kinds):
            if kind and i < len(new_row):
                new_row[i] = mask_value(new_row[i], kind)
        out.append(new_row)
    return out


def mask_dataframe(df):
    """DataFrame 版本（表格问答用）；无敏感列时返回原对象。"""
    kinds = {c: kind_of(c) for c in df.columns}
    if not any(kinds.values()):
        return df
    df = df.copy()
    for col, kind in kinds.items():
        if kind:
            df[col] = df[col].map(lambda v: mask_value(v, kind))
    return df


def mask_text_table(text: str, max_rows: int | None = None) -> str:
    """对已序列化的表格文本（题库表格）脱敏：首行当表头，按 ` | ` 或制表符切分。

    表头没有敏感列时原样返回——绝大多数报表题走这条零改动路径。
    """
    lines = (text or "").splitlines()
    if len(lines) < 2:
        return text
    header = lines[0]
    sep = "\t" if "\t" in header else (" | " if " | " in header else None)
    if not sep:
        return text
    kinds = [kind_of(c) for c in header.split(sep)]
    if not any(kinds):
        return text

    out = [header]
    body = lines[1:] if max_rows is None else lines[1:1 + max_rows]
    for line in body:
        cells = line.split(sep)
        for i, kind in enumerate(kinds):
            if kind and i < len(cells):
                cells[i] = str(mask_value(cells[i], kind))
        out.append(sep.join(cells))
    out.extend(lines[1 + len(body):])
    return "\n".join(out)
