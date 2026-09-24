# 📊 智能数据分析系统

> 2026 第二届重庆市 AI 大模型创新应用大赛 · 中国移动"九天·梧桐"AI+数据创新赛道 · 赛题 1
> AI 驱动的对话式数据分析工具：自然语言提问 → 自动生成 SQL → 执行分析 → 可视化展示

## ✨ 功能特性

| 能力 | 说明 |
|------|------|
| 🗄️ **结构化问答** | 自然语言 → Text2SQL → 查询结果 + 自动图表（柱状/折线/饼图） |
| 📋 **表格题库问答** | 787 题非结构化题库：直接解析表格回答，大表自动转 SQL 分析 |
| 📄 **决策报告** | Agent 化编排：自动拆解 2-4 个分析子问题，综合生成多维决策报告 |
| 🔬 **自动数据建模** | 3σ 异常检测 + 线性回归/指数平滑预测 + 季节性分解（通俗化解读） |
| 🧠 **智能路由** | 统一提问入口，自动识别意图（查询/报告/建模/表格题）分流 |
| 💬 **多轮对话** | 支持追问（"那机构客户呢？"自动结合上文生成 SQL），落库持久化 |
| 🔐 **用户系统** | 注册/登录，对话历史跨设备持久保存（PBKDF2 加密存储） |
| 📁 **多数据源** | SQLite / Excel / CSV / MySQL / PostgreSQL，支持自定义域 |
| 🛡️ **SQL 安全** | 三层校验（危险关键词 → 语法解析 → EXPLAIN 试运行） |
| 🎯 **元问题门控** | "有多少张表/表里多少行/有哪些字段"类元问题走确定性通道，不调 LLM 直接答 |
| ⏱️ **执行超时保护** | progress handler 真中断（SQLite 无 query_timeout），两档预算 30s/90s |
| 🔧 **慢查询自愈** | 相关子查询确定性等价改写（金融真题实测 150s 未完成 → 0.16s），不改语义 |
| 🔁 **RAG 自积累** | 执行成功的问答自动沉淀为缓存/示例（非 0 行才入库，防错误 SQL 污染） |
| 📊 **性能监控** | API 耗时统计 + 慢查询日志 + 可视化面板（数据持久化 7 天） |

---

# 📖 第一部分：使用指南

## 🚀 快速开始

### 环境要求
- Python 3.10+
- Node.js 18+
- DeepSeek API Key（或平台推理服务的 AppCode，见下节）

### 1. 安装依赖

```bash
# 后端
cd backend
pip install -r requirements.txt

# （可选）以标准包方式安装 core/api，任意目录可直接 import
# cd .. && pip install -e .

# 前端
cd frontend
npm install
```

### 2. 配置模型服务

```bash
cd backend
cp .env.example .env
# 默认走 DeepSeek：填入 DEEPSEEK_API_KEY

# 也可切到平台推理服务（焕新社区·大模型开发平台，九天/千问等镜像）：
#   LLM_PROVIDER=platform
#   PLATFORM_BASE_URL=https://aihuanxin.cn/kunlun/ingress/api/<pool>/<instance>/<service>/
#   PLATFORM_APPCODE=<应用接入生成的 AppCode>
#   PLATFORM_API_STYLE=openai（vLLM/Qwen）| mindie（九天 atb_mindie 镜像）
#   PLATFORM_MODEL=Qwen3-8B（需与服务端 mindie_config.json 的 modelName 一致）
#
# 双通道互备（可选）：主通道失败自动降级到备用通道
#   LLM_FALLBACK_PROVIDER=platform   # 主 DeepSeek + 备平台；留空=不启用
```

### 3. 导入比赛数据（可选）

```bash
# 生成 finance.db / healthcare.db / telecom.db
python scripts/import_data.py
```

> 补充数据集：`datasets/bank_marketing.csv`（UCI Bank Marketing）用于演示自定义域上传——在网页版用「📁 上传数据」导入为 `bank_marketing` 域即可（源文件较大且非赛题数据，不入 git）。

### 4. 启动

```bash
# 方式一：一键启动（Windows，推荐）
双击「启动项目.bat」      # 自动 git pull 最新代码，再启动 后端8000 / 前端5173 / 悬浮球
双击「清理并启动.bat」    # 先清理残留进程与缓存再启动（上一轮没退干净时用）

# 方式二：手动启动
cd backend && python -m uvicorn main:app --host 0.0.0.0 --port 8000
cd frontend && npx vite --host 0.0.0.0
```

访问 http://127.0.0.1:5173（后端接口文档 http://127.0.0.1:8000/docs）

> 也可只起后端：后端会托管 `frontend/dist` 打包产物，直接访问 http://127.0.0.1:8000 即可用网页版。

## 💬 结构化问答

1. 注册/登录（或游客模式进入；登录后对话历史跨刷新/跨设备保存）
2. 顶部选择数据域（💰金融 / 🏥医疗 / 📡通信 / 自定义）
3. 输入自然语言问题，如"统计不同类型的客户数量"
   - 输入时**自动提示**表名/字段名（含示例值）/聚合函数（COUNT/SUM/AVG…）
4. 系统自动生成 SQL → 三层安全校验 → 执行 → 展示表格 + 图表
5. 可追问（"那机构客户呢？"）——同一会话自动结合上文
6. 需要深度分析时，提问带"报告/建议"→ 自动生成决策报告；带"趋势/预测"→ 自动建模
7. 左侧"历史会话"：随时恢复之前的对话（滚动加载，可搜索/删除）
8. 对话可"导出"为 **Markdown / HTML / Word（.docx）**，或"打印"另存为 PDF
9. 点击"🌙/☀️"切换暗色/亮色模式（自动记忆，跟随系统偏好）

## 📋 表格题库问答

1. 顶部切换到"表格题库"入口
2. 选择任务类型（表格内容理解 / 多步检索分析 / 表格领域运算）
3. 点击示例题目或"🎲 随机出题"
4. 查看 AI 答案（直接推理或 SQL 分析路线）

> 提示：在问答框直接输入表格类问题（如"表格中哪一列被称为X"）也会自动匹配题库作答。

## 📁 数据上传

1. 点击"📁 上传数据"
2. 选择文件（Excel/CSV）或填写数据库连接（MySQL/PostgreSQL）
3. 选择目标域或创建自定义域
4. 上传后立即可对话查询

## 📊 性能监控

顶部"性能监控"入口：请求耗时趋势图（最近 60 分钟）、端点统计、慢请求列表（30s 自动刷新，数据持久化 7 天）。也可直接访问 `GET /api/metrics`。

---

# 🛠 第二部分：技术文档

## 🏗️ 技术架构

```
┌─────────────────────────────────────────────────┐
│        前端 React 19 + TypeScript + Vite + ECharts │
│  数据问答 │ 表格题库 │ 性能监控 │ 上传面板 │ 报告/建模  │
└──────────────────────┬──────────────────────────┘
                       │ HTTP /api
┌──────────────────────┴──────────────────────────┐
│            后端 FastAPI (Python)                  │
│  /api/ask（统一入口） /api/table-qa /api/upload    │
│  /api/auth /api/conversations /api/metrics        │
│  ┌──────────────────────────────────────────┐    │
│  │ core/: text2sql│safety│db│table_qa        │    │
│  │        report│modeling│router│auth│metrics │    │
│  │        errors│session│llm                  │    │
│  └──────────────────────────────────────────┘    │
└──────────────────────┬──────────────────────────┘
                       │
        ┌──────────────┼──────────────┬──────────────┐
   finance.db    healthcare.db    telecom.db    DeepSeek API
   (34.2万行)     (76.2万行)      (23.3万行)
```

**核心设计：**
- **按域隔离数据库**：每个数据域一个独立 SQLite 文件，表名与竞赛参考答案格式一致
- **Text2SQL 链路**：中文表结构增强（表名/列名/注释）→ LLM 生成 → 三层安全校验 → 失败修正重试（携带修正历史）
- **Few-shot 示例注入**：10 个高质量示例覆盖 JOIN/时间窗口/分组粒度等场景，金标准逻辑正确率提升至 100%
- **双路线表格问答**：小表（<12KB）直接推理，大表（≥12KB）转 SQLite 用 SQL 分析；题库匹配用 bigram 相似度 + 引号实体精排
- **对话持久化**：登录用户对话落库 conversations/messages 表（SQLite），重启后端多轮上下文不丢失；游客用内存会话（1h TTL）
- **性能监控**：请求明细写入 metrics.db（保留 7 天），/api/metrics 按分钟聚合趋势
- **执行可靠性三件套**：① 两档执行超时（校验 30s / 最终 90s，progress handler 真中断）；② 慢 SQL 确定性等价改写（"每组最新一条"的相关子查询 → 行值 IN 聚合，不调 LLM、保留并列行）；③ 元问题确定性门控（不调 LLM 直接答）。LLM 改写只做最后兜底——实测它会静默改语义（把外层条件下推进聚合子查询，同一题 15 行变 355 行）

## 🧪 测试

```bash
# 后端单元测试（228 用例，零 API 调用，约 30 秒；另有 26 个分层用例默认跳过）
cd backend && pip install -r requirements-dev.txt
python -m pytest tests -q

# 分层测试（默认跳过，显式开启才真实调用 LLM）
LLM_SMOKE=1            python -m pytest tests/test_llm_smoke.py -q     # LLM 连通性冒烟
SEMANTIC_REGRESSION=1  python -m pytest tests/test_llm_semantic.py -q  # 语义回归（45 题金标准）

# 前端 E2E（Playwright 6 条用例：登录/提问/题库/暗色/会话/监控面板）
# 需后端运行 + DeepSeek Key；复用系统 Edge（chromium 不可用时可装）
cd frontend
npm run test:e2e

# 性能监控（API 响应时间统计 + 慢查询日志 + 分钟聚合历史）
curl http://127.0.0.1:8000/api/metrics
```

## 📁 项目结构

```
├── pyproject.toml                  # 标准包结构（backend → core/api 映射）
├── backend/                        # 后端（FastAPI）
│   ├── main.py                     #   入口：路由挂载 + 性能监控中间件 + 前端静态托管
│   ├── config.py                   #   配置：LLM 提供商 / 数据库路径 / 执行超时预算
│   ├── requirements.txt / requirements-dev.txt
│   ├── api/                        #   接口层
│   │   ├── ask.py                  #     智能路由统一入口（对话落库 + 慢 SQL 自愈）
│   │   ├── chat.py                 #     结构化问答（Text2SQL）
│   │   ├── table_qa.py             #     非结构化表格问答
│   │   ├── report.py / modeling.py #     决策报告 / 数据建模
│   │   ├── upload.py               #     数据上传/导入 + schema 补全
│   │   └── auth.py / conversations.py / admin.py
│   ├── core/                       #   核心模块
│   │   ├── text2sql.py             #     Text2SQL（表结构中文增强 + few-shot + RAG 示例）
│   │   ├── sql_rewrite.py          #     确定性等价改写（慢相关子查询 → 行值 IN 聚合）
│   │   ├── safety.py               #     SQL 三层安全校验（关键词→语法→EXPLAIN）
│   │   ├── db.py                   #     连接管理 + 两档执行超时
│   │   ├── meta_qa.py              #     元问题确定性门控（表数/行数/列名）
│   │   ├── table_qa.py             #     非结构化问答引擎（小表直推 / 大表 SQL / 预测 / 定位）
│   │   ├── rag.py / fewshot.py     #     RAG 检索与示例自积累
│   │   ├── sql_columns.py          #     列级 schema 缓存与值域校验
│   │   ├── importer.py             #     Excel/CSV 导入（脏输入加固）
│   │   ├── chart_infer.py / summary.py / router.py
│   │   ├── report.py / modeling.py #     报告编排 / 异常检测与趋势预测
│   │   ├── llm.py                  #     LLM 适配（DeepSeek / 平台推理服务）
│   │   └── auth.py / session.py / metrics.py / errors.py / progress.py
│   ├── tests/                      #   228 用例（零 API）+ 26 个分层用例
│   └── data/                       #   数据库与运行时数据（.gitignore）
├── frontend/                       # 前端（React 19 + TS + Vite + ECharts）
│   ├── src/                        #   主界面 / 组件 / api / 导出工具
│   ├── e2e/                        #   Playwright 用例（6 条）
│   └── release/                    #   Electron 打包产物（.gitignore，提交时单独提供）
├── scripts/                        # 工具脚本（见下表）
├── 赛题1：智能数据分析系统/          # 赛题原始数据（结构化 xlsx / 非结构化 md+json）
├── datasets/                       # 补充数据集：bank_marketing 源数据（本地保留不入库）
├── output/                         # 提交文件与运行产物（除 submission/ 外均不入库）
│   ├── submission/                 #   ★ 结构化 680 题 SQL 提交文件（金融/医疗/通信，已入库）
│   ├── 题一_结构化/                 #   batch_test.py 导出目录（历史批次产物，勿当提交文件用）
│   ├── 题一_非结构化/               #   787 题答案提交文件（三个任务）
│   └── slow_sql_report.json        #   慢 SQL 巡检报告
├── archive/                        # 本地归档：历史评审报告等（不入库，可整目录删）
├── docs/                           # 技术文档 / 运行结果 / 第三方组件声明
├── 启动项目.bat / 清理并启动.bat
└── README.md
```

## 🛠 工具脚本（scripts/）

| 脚本 | 用途 |
|------|------|
| `import_data.py` | 赛题数据导入 → 生成 finance / healthcare / telecom 三个 SQLite 库 |
| `build_schema_cn.py` | 中文表结构元数据构建（提升 Text2SQL 对表名/列名的理解） |
| `build_rag_index.py` | RAG 向量索引重建（换 embedding 模型或清库后用） |
| `batch_test.py` | **结构化 680 题**：批量生成 → 可执行性验证 → 样例比对 → 导出到 `output/题一_结构化/`（`--resume` 断点续跑） |
| `prep_submission_check.py` | 提交前打包自查清单（PASS/WARN/FAIL，只读） |
| `batch_table_qa.py` | **非结构化 787 题**：批量生成答案到 `backend/data/table_qa_results.json`（断点续跑） |
| `export_table_qa_submit.py` | 非结构化结果 → 提交格式（`output/题一_非结构化/`） |
| `scan_slow_sql.py` | **慢 SQL 巡检**：提交文件里的 SQL 逐条实测，找出超时/慢查询（含相关子查询识别） |
| `scan_meta_questions.py` | 元问题扫描（评估确定性门控的覆盖面与误伤） |
| `quality_check.py` | 答案质量诊断（空答案/格式异常等） |
| `run_benchmark.py` + `benchmark.json` | 金标准 45 题评测 |
| `batch_sql_submit.py` | 早期 680 题生成脚本，已被 `batch_test.py` 取代（保留备查） |

## 📊 评测结果

| 指标 | 结果 |
|------|------|
| 结构化 680 题 SQL 可执行率 | **100%**（当前提交文件逐条实测；超时 0、报错 0，最慢 1.20s） |
| 非结构化 787 题答案生成率 | **100%**（500 + 48 + 239 全部有答案，multi_step 5 道超复杂题已补全） |
| 金标准评测（45 题）逻辑正确率 | **97.8%**（44/45；唯一失败 h14 属参考 SQL 口径冲突，见技术文档 4.4） |
| 金标准结果一致率（含列写法差异） | **82.2%**（37/45） |
| 金标准 SQL 完全匹配率 | **53.3%**（24/45） |
| 官方样例答案匹配（6 道） | 完全一致 |
| 后端单元测试 | **309 passed / 26 skipped**（skipped 为需真实 LLM 的分层用例） |

## 📚 文档

- [技术文档](docs/技术文档.md) — 架构设计、核心实现、运行结果
- [作品运行结果](docs/作品运行结果.md) — 样例提问验证报告
- [第三方组件声明](docs/THIRD_PARTY.md) — 开源许可证

## 🏆 竞赛信息

- 赛道：中国移动"九天·梧桐"AI+数据创新赛道
- 赛题：智能数据分析系统（初级）
- 提交物：技术文档 + 演示视频 + 可运行程序 + 运行结果 + PPT

## 📄 许可

本项目为参赛作品，业务代码自主开发。第三方依赖均为开源软件（MIT/BSD/Apache/LGPL），详见 [docs/THIRD_PARTY.md](docs/THIRD_PARTY.md)。
