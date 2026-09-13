"""手写复核：9 题 0 行结果，判定"数据本质0" vs "字面量/枚举/日期写错导致假0" """
import sqlite3
import sys
sys.path.insert(0, "backend")
from config import Config


def q(db, sql, cap=6):
    con = sqlite3.connect(db)
    try:
        rows = con.execute(sql).fetchall()
        return rows[:cap]
    finally:
        con.close()


fin = Config.get_db_path("finance")
tel = Config.get_db_path("telecom")


def probe(title, db, sql, cap=6):
    print(f"\n### {title}")
    try:
        for r in q(db, sql, cap or 6):
            print("   ", r)
    except Exception as e:
        print("    ERR", e)


probe("id=65 portfolios 列 & inception_date 范围（春节2025-01-29±1月）", fin,
      "SELECT MIN(inception_date), MAX(inception_date), COUNT(*) FROM portfolios")
probe("id=65 存在的表列名", fin,
      "SELECT name FROM pragma_table_info('portfolios') WHERE name LIKE '%date%' OR name LIKE '%incep%'")
probe("id=73 products 表 product_name 最大长度", fin,
      "SELECT MAX(LENGTH(product_name)), COUNT(*) FROM products")
probe("id=120 transactions.trade_date 最大日期", fin,
      "SELECT MAX(trade_date), MIN(trade_date) FROM transactions")
probe("id=196 clients.risk_level 取值分布", fin,
      "SELECT risk_level, COUNT(*) FROM clients GROUP BY risk_level")
probe("id=196 portfolios 目标收益率列名", fin,
      "SELECT name FROM pragma_table_info('portfolios') WHERE name LIKE '%target%' OR name LIKE '%return%' OR name LIKE '%yield%'")
probe("id=196 portfolios 目标收益率范围", fin,
      "SELECT MIN(target_return), MAX(target_return) FROM portfolios", 2)
probe("id=258 transactions.trade_date 2025 Q3 是否存在", fin,
      "SELECT MIN(trade_date), MAX(trade_date), SUM(trade_date>='2025-07-01' AND trade_date<='2025-09-30') FROM transactions")
probe("id=13 telecom subscriptions.channel_code 取值分布", tel,
      "SELECT channel_code, COUNT(*) FROM subscriptions GROUP BY channel_code ORDER BY 2 DESC")
probe("id=51/138 customers.last_recharge_date 范围 & 最近90天", tel,
      "SELECT MAX(last_recharge_date), MIN(last_recharge_date), SUM(last_recharge_date>=date('now','-90 day')) FROM customers")
probe("id=166 monthly_bills.payment_status 取值分布 & billing_month 范围", tel,
      "SELECT payment_status, COUNT(*) FROM monthly_bills GROUP BY payment_status")
probe("id=166 monthly_bills 最近月坏账（未付）", tel,
      "SELECT billing_month, COUNT(*), SUM(unpaid_amount) FROM monthly_bills GROUP BY billing_month ORDER BY billing_month DESC LIMIT 3")