# 评测结果归档

本目录存放历次评测的中间结果，只作追溯用，脚本不会读写这里。
当前有效结果在上一级目录：

| 文件 | 说明 |
|---|---|
| `../benchmark_results.json` | 45 题金标准评测，**最新一次**逐题结果 |
| `../benchmark_heldout_results.json` | held-out 30 题，最新一次（含泄漏探针） |
| `../bench_final3.json` | 45 题，示例库清洗后、双集同批测的版本（技术文档 4.4 引用） |
| `../heldout_both_final.json` | held-out RAG 开/关双组同批测（技术文档 4.5.4 引用） |
| `../bench_before_deleak.json` | 45 题，**示例库清洗前**（含 11 道原题的泄题版本），用于量化泄题红利 |
| `../benchmark_orig_probe.json` | 45 题的索引同题探针（45/45 命中同题） |

本目录内的文件按时间顺序：

- `bench_rules_baseline.json` / `bench_rules_merged.json` — 提示词规则合并 28→17 前后（清洗前）
- `benchmark_results_before_rule28.json` — 新增"按月聚合截断"规则前
- `benchmark_t0_run1.json` / `benchmark_t0_run2.json` — 温度固定 0 的两次连跑（验证可复现）
- `benchmark_ablation_full.json` — 分层注入消融（全量展开组）
- `benchmark_results_before_layer.json` — 分层注入前
- `bench_deleak.json` / `bench_deleak2.json` — 去泄漏后、规则 10 修正前
- `bench_final2.json` — 规则 10 修正后、字段描述（roaming_partner）修正前
- `heldout_before_layer.json` / `heldout_final3.json` — held-out 的对应历史版本
