#!/usr/bin/env bash
# 分段重跑 680 题：单进程长跑会在 ~200 题后因模型/tensor 累积 OOM 被杀，
# 这里每段最多新生成 SEG 题就重启进程，模型重新加载（约 40s）但内存清零。
set -u
cd "$(dirname "$0")/.." || exit 1
PY=backend/venv/Scripts/python.exe
SEG=60
MAX_ROUNDS=10

count_done() {
  "$PY" - "$1" <<'EOF'
import json, sys
p = f"output/submission/{sys.argv[1]}.json"
try:
    d = json.load(open(p, encoding="utf-8"))
    print(sum(1 for x in d if x.get("sql")))
except Exception:
    print(0)
EOF
}

expected() {
  "$PY" - "$1" <<'EOF'
import json, sys
m = {"finance": ("金融", "merged_problems1_task.json"),
     "healthcare": ("医疗", "merged_problems2_task.json"),
     "telecom": ("通信", "merged_problems3_task.json")}
d, f = m[sys.argv[1]]
print(len(json.load(open(rf"E:\吴组\题一数据\结构化数据\{d}\{f}", encoding="utf-8"))))
EOF
}

for dom in finance healthcare telecom; do
  want=$(expected "$dom")
  echo "=== $dom 目标 $want 题 ==="
  for r in $(seq 1 $MAX_ROUNDS); do
    have=$(count_done "$dom")
    if [ "$have" -ge "$want" ]; then
      echo "  [$dom] 已完成 $have/$want，跳过"
      break
    fi
    echo "  [$dom] 第 $r 段：已有 $have/$want，本段上限 $SEG"
    "$PY" -u scripts/batch_sql_submit.py --domain "$dom" --max-new "$SEG" 2>&1 \
      | tr '\r' '\n' | grep -E "^\s+\[|⏸|失败|✅|❌" | tail -3
    sleep 2
  done
  echo "  [$dom] 结束：$(count_done "$dom")/$want"
done

echo "=== 全部结束 ==="
for dom in finance healthcare telecom; do
  echo "$dom: $(count_done "$dom")/$(expected "$dom")"
done
