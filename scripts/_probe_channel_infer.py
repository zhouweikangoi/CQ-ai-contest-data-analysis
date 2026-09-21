"""统计推断 telecom channel_code 与 preferred_channel 的映射关系（若有相关性）"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))
from core.db import get_connection  # noqa: E402

conn = get_connection("telecom")
print("preferred_channel 取值分布:")
for r in conn.execute("SELECT preferred_channel, COUNT(*) FROM customers GROUP BY preferred_channel"):
    print("  ", tuple(r))

print()
print("channel_code × preferred_channel 交叉表（订阅占比）:")
rows = [tuple(r) for r in conn.execute("""
    SELECT s.channel_code, c.preferred_channel, COUNT(*) AS n
    FROM subscriptions s JOIN customers c ON s.customer_id = c.customer_id
    GROUP BY s.channel_code, c.preferred_channel
    ORDER BY s.channel_code, n DESC
""")]
cur = None
for code, ch, n in rows:
    if code != cur:
        cur = code
        print(f"  {code}:")
    print(f"    {ch}: {n}")
conn.close()
