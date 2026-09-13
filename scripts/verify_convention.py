import re
import sys
sys.path.insert(0, 'backend')
import core.text2sql as t2s


def rules(p):
    return [int(m.group(1)) for m in re.finditer(r'^(\d+)\.\s', p, re.M)]


def suffix(p):
    return p.split('领域惯例')[-1] if '领域惯例' in p else ''


r = rules(t2s.SYSTEM_PROMPT)
assert len(r) == 25 and set(r) == set(range(1, 26)), r
assert not {'欠费', '5G', '北京市'}.intersection(t2s.SYSTEM_PROMPT), '基底仍有领域内容'
assert '前N' in t2s.SYSTEM_PROMPT and 'is_alert' not in t2s.SYSTEM_PROMPT  # 24/25 在基底，is_alert 仅在finance惯例

fin = t2s.build_system_prompt('finance')
tel = t2s.build_system_prompt('telecom')
hel = t2s.build_system_prompt('healthcare')
assert len(rules(fin)) == 25
assert '风险等级' in suffix(fin) and 'is_alert' in suffix(fin)  # finance 现含 risk-flag 映射
assert '欠费' in suffix(tel) and '5G' in suffix(tel)
assert '北京市' not in suffix(tel)  # 地址习惯不硬编码（参考答案用 %北京%）
assert '顾客' not in suffix(tel)
assert 'department_id' in suffix(hel) and hel != t2s.SYSTEM_PROMPT  # healthcare 现注入科室id惯例

src = open('backend/core/text2sql.py', encoding='utf-8').read()
n = src.count('content": build_system_prompt(domain)')
assert n == 3, n
assert src.count('content": SYSTEM_PROMPT}') == 0

print('base rules:', r)
print('finance 约定注入:', '风险等级' in suffix(fin))
print('telecom 约定注入:', all(w in suffix(tel) for w in ('欠费', '5G', '北京市')))
print('healthcare 无注入 == base:', hel == t2s.SYSTEM_PROMPT)
print('三处调用点均改用 build_system_prompt(domain):', n == 3)
print('ALL OK')