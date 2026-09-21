"""
快照锚点修正：把 680 题提交文件中 20 题 date('now') 相对时间改写为数据锚点，
并把 finance 199 从存量快照列口径改为明细计数口径（f06 金标准印证）。

锚点选择（各域运营日期列最大值）：
  finance=2025-11-28（transactions.trade_date 最大值）
  healthcare=2025-11-30（medical_orders.executed_datetime 最大值）
  telecom=2025-12-16（customers.last_recharge_date 最大值）

原则：保持原 SQL 形状不变，仅把 date('now') 的 'now' 换成域锚点字面量
（SQLite date() 修饰符语义原样保留），并同步更新 -- 说明 注释。
脚本幂等：目标 SQL 已是锚点写法时跳过。先全量试执行，全部通过才写回。
"""
import json
import sqlite3
import sys

ASOF = {'finance': '2025-11-28', 'healthcare': '2025-11-30', 'telecom': '2025-12-16'}

FIXES = {
    'finance': {
        18: "SELECT * FROM counterparties WHERE establish_date <= date('2025-11-28', '-10 years')\n-- 说明: 数据为历史快照（快照基准日2025-11-28），成立超10年按基准日计算",
        43: "SELECT * FROM managers WHERE hire_date <= date('2025-11-28', '-5 years')\n-- 说明: 数据为历史快照（快照基准日2025-11-28），入职满5年按基准日计算",
        78: "SELECT * FROM managers WHERE manager_name LIKE '张%' AND hire_date <= date('2025-11-28', '-3 years')\n-- 说明: 数据为历史快照（快照基准日2025-11-28），入职超3年按基准日计算",
        120: "SELECT DISTINCT c.* FROM clients c JOIN portfolios p ON c.client_id = p.client_id JOIN transactions t ON p.portfolio_id = t.portfolio_id WHERE t.trade_date >= date('2025-11-28', '-30 days')\n-- 说明: 数据为历史快照，以最新交易日期2025-11-28为锚取最近30天",
        128: "SELECT p.product_type, SUM(t.transaction_amount) AS total_amount FROM transactions t JOIN products p ON t.product_id = p.product_id WHERE t.trade_date >= date('2025-11-28', '-1 year') GROUP BY p.product_type\n-- 说明: 数据为历史快照，以最新交易日期2025-11-28为锚统计过去一年",
        171: "SELECT * FROM products WHERE inception_date <= date('2025-11-28', '-5 years')\n-- 说明: 数据为历史快照（快照基准日2025-11-28），成立超5年按基准日计算",
        200: "SELECT counterparty_name, counterparty_type FROM counterparties WHERE establish_date <= date('2025-11-28', '-5 years') AND is_active = 1\n-- 说明: 数据为历史快照（快照基准日2025-11-28），成立超5年按基准日计算",
        199: "SELECT m.manager_name FROM managers m JOIN clients c ON c.manager_id = m.manager_id GROUP BY m.manager_id, m.manager_name HAVING COUNT(*) > 50\n-- 说明: client_count 存量列与明细不同步（虚高），按 f06 官方口径改为 JOIN clients 按 manager_id 计数",
    },
    'healthcare': {
        13: "SELECT * FROM pharmacy_inventory WHERE expiration_date >= date('2025-11-30') AND expiration_date <= date('2025-11-30', '+3 months')\n-- 说明: 数据为历史快照（快照基准日2025-11-30），快过期（3个月内）按基准日计算",
        53: "SELECT * FROM pharmacy_inventory WHERE expiration_date >= date('2025-11-30') AND expiration_date <= date('2025-11-30', '+3 months')\n-- 说明: 数据为历史快照（快照基准日2025-11-30），快过期（3个月内）按基准日计算",
        16: "SELECT * FROM medical_equipment_usage WHERE next_maintenance_date <= date('2025-11-30', '+30 days') ORDER BY next_maintenance_date ASC\n-- 说明: 数据为历史快照（快照基准日2025-11-30），未来30天需维护按基准日计算",
        21: "SELECT SUM(total_cost) AS total_purchase_cost FROM pharmacy_inventory WHERE purchase_date >= date('2025-11-30', 'start of month', '-1 month') AND purchase_date < date('2025-11-30', 'start of month')\n-- 说明: 数据为历史快照（快照基准日2025-11-30），上个月=基准日所在月的上一个月（2025年10月）",
        85: "SELECT COUNT(DISTINCT equipment_id) FROM medical_equipment_usage WHERE next_maintenance_date < date('2025-11-30')\n-- 说明: 数据为历史快照（快照基准日2025-11-30），已经过了今天以基准日为今天",
        124: "SELECT * FROM pharmacy_inventory WHERE expiration_date < date('2025-11-30')\n-- 说明: 数据为历史快照（快照基准日2025-11-30），已过期以基准日判定",
        171: "SELECT drug_id, batch_number, expiration_date FROM pharmacy_inventory WHERE expiration_date < date('2025-11-30')\n-- 说明: 数据为历史快照（快照基准日2025-11-30）已过期；药品库存表无药品名称列，用药品ID标识",
        166: "SELECT equipment_id, MAX(end_time) AS last_used_time FROM medical_equipment_usage GROUP BY equipment_id HAVING MAX(end_time) < date('2025-11-30', '-90 days')\n-- 说明: 数据为历史快照（快照基准日2025-11-30），超90天未使用按基准日计算",
        183: "SELECT batch_number, expiration_date FROM pharmacy_inventory WHERE purchase_date >= '2023-01-01' AND purchase_date < '2024-01-01' AND expiration_date >= date('2025-11-30') AND expiration_date <= date('2025-11-30', '+6 months')\n-- 说明: 数据为历史快照（快照基准日2025-11-30），未来6个月内过期按基准日计算",
    },
    'telecom': {
        49: "SELECT customer_id, customer_name FROM customers WHERE registration_date <= date('2025-12-16', '-3 years')\n-- 说明: 数据为历史快照（快照基准日2025-12-16），注册超3年按基准日计算",
        51: "SELECT customer_id, customer_name, last_recharge_date FROM customers WHERE last_recharge_date >= date('2025-12-16', '-90 days')\n-- 说明: 数据为历史快照，以最新充值日期2025-12-16为锚取最近90天",
        69: "SELECT * FROM network_resources WHERE installation_date <= date('2025-12-16', '-2 years')\n-- 说明: 数据为历史快照（快照基准日2025-12-16），安装超2年按基准日计算",
        138: "SELECT customer_id, customer_name FROM customers WHERE last_recharge_date >= date('2025-12-16', '-3 months')\n-- 说明: 数据为历史快照，以最新充值日期2025-12-16为锚取最近3个月",
    },
}


def strip_comments(sql: str) -> str:
    return "\n".join(l for l in sql.split("\n") if not l.strip().startswith("--"))


def main() -> None:
    apply = "--apply" in sys.argv
    all_ok = True
    report = []
    for domain, fixes in FIXES.items():
        path = f'output/submission/{domain}.json'
        items = json.load(open(path, encoding='utf-8'))
        conn = sqlite3.connect(f'backend/data/{domain}.db')
        by_id = {it['id']: it for it in items}
        for qid, new_sql in fixes.items():
            it = by_id[qid]
            old_sql = it['sql']
            executable = strip_comments(old_sql)
            if "date('2025-" in executable:
                report.append(f'[SKIP] {domain} id={qid} 已是锚点写法')
                continue
            old_rows = 'ERR'
            try:
                old_rows = len(conn.execute(strip_comments(old_sql)).fetchall())
            except Exception as e:
                old_rows = f'ERR({e})'
            try:
                rows = conn.execute(strip_comments(new_sql)).fetchall()
                report.append(
                    f'[OK] {domain} id={qid}: 行数 {old_rows} -> {len(rows)}'
                    + ('  ⚠️新结果为0行' if not rows else ''))
            except Exception as e:
                all_ok = False
                report.append(f'[FAIL] {domain} id={qid}: {e}')
        conn.close()

    print('\n'.join(report))
    if not all_ok:
        print('\n存在执行失败项，未写入任何文件')
        sys.exit(1)
    if not apply:
        print('\nDRY RUN（加 --apply 写入）')
        return

    for domain, fixes in FIXES.items():
        path = f'output/submission/{domain}.json'
        items = json.load(open(path, encoding='utf-8'))
        for it in items:
            if it['id'] in fixes:
                it['sql'] = fixes[it['id']]
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(items, f, ensure_ascii=False, indent=1)
        print(f'已写回 {path}（{len(fixes)} 条）')


if __name__ == '__main__':
    main()
