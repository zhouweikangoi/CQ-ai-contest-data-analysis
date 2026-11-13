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
| 🔁 **RAG 自积累** | 执行成功的问答自动沉淀为缓存/示例（非 0 行才入库；索引按 D1~D5 规则定期清洗，防自污染累积） |
| 📊 **性能监控** | API 耗时统计 + 慢查询日志 + 可视化面板（数据持久化 7 天） |
| 🎬 **演示回放** | 现场答辩断网兜底：录制好的问题按原节奏重放（含 SQL 逐字打字与图表），不联网、不调模型 |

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
>
> ⚠️ 内置域（金融/医疗/通信）是基准数据，直接上传会改变表结构与行数且无法回滚，
> 接口默认拒绝写入，需在界面上二次确认；日常演示建议新建自定义域。

#### 部署形态与数据边界

| 环节 | 运行位置 | 是否出网 |
|------|----------|----------|
| 数据存储（SQLite）、SQL 执行、聚合、图表 | **本机** | 否 |
| 表结构读取、元问题回答、演示回放 | **本机** | 否 |
| Text2SQL / 摘要 / 报告生成 | DeepSeek 公有云 API（默认）**或**九天私有化推理服务 | 发「问题文本 + 表结构 + 枚举取值样例」；写解读所需的**结果样本**也发（摘要/报告各前 30 行、表格问答前 50 行、建模前 5 行），标识性字段已按列名自动掩码 |

**口径要说准**：既不是「数据不出内网」，也不是「业务数据行不出本机」——这两句都站不住。
准确的说法是：**全量数据库不出本机**，出网的是问题文本、表结构与少量结果样本。样本里的
姓名、电话、证件号、邮箱、地址（如 `clients.client_name`、`clients.contact_info`）在送模型前
由 `core/pii_mask.py` 按列名掩码（`张*`、`138****8000`），数值列一律原样保留——解读要引用它们。

需要全程内网时，把 `.env` 的 `LLM_PROVIDER` 改为 `platform` 即切到私有化推理，
上层代码零改动；两者都不可用时用 `DEMO_MODE=replay` 走本地录制回放。

### 4. 启动

```bash
# 方式一：一键启动（Windows，推荐；只需 Python，不需要 Node.js）
双击「一键启动_网页版.bat」   # 自动建环境/装依赖/生成 .env → 起后端 8000 → 打开浏览器
双击「一键启动_悬浮球.bat」   # 同上，再拉起 Electron 桌面悬浮球（两者共用同一后端）
双击「一键启动_演示模式.bat」 # 离线回放模式：只重放录制好的问题，不联网（现场答辩用）

# 方式二：开发模式（需要 Node.js，前端热更新用）
双击「启动项目.bat」          # 后端 8000 + 前端 dev 5173 + 悬浮球（连 5173）
双击「清理并启动.bat」        # 先按 PID 释放 8000/5173 并清缓存，再启动

# 方式三：手动
backend\venv\Scripts\python.exe backend\main.py     # 只起后端即可用完整网页版
cd frontend && npm run dev                          # 需要前端热更新时才起
```

### 演示回放（断网兜底）

现场演示最怕网络抖动。系统支持把演示问题**提前录制**，现场以 `DEMO_MODE=replay` 启动后
按原节奏重放（SQL 仍是逐 token 打字、图表照常渲染），完全不联网、不调模型：

```bash
# 1) 有网时录制（先以正常模式起后端）
backend\venv\Scripts\python.exe scripts\record_demo.py
#    内置清单 scripts/demo_questions.json：基础查询 / 多轮追问 / 跨域 / 口径诚实 /
#    元问题 / 决策报告 / 建模 / 表格题，共 13 条
# 2) 现场双击「一键启动_演示模式.bat」
```

- `DEMO_MODE=off` 正常链路（默认）｜`auto` 命中回放、未命中走真实链路｜`replay` 只回放、未命中明确报错
- 命中规则是 `(数据域, 归一化问题)`，只忽略标点/空格/语气词差异；**宁可提示「未收录」，也不会用别的题目的答案冒充**
- 回放不落库（`conversation_id` 为空），演示时请用游客模式进入


- 评审路径：起后端后访问 **http://127.0.0.1:8000** 就是完整网页版（后端托管 `frontend/dist`，免 Node/npm/Electron）。
- 开发模式访问 http://127.0.0.1:5173，后端接口文档 http://127.0.0.1:8000/docs。
- 完整部署说明见 [部署环境配置说明](docs/部署环境配置说明.md)。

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
- **Few-shot + RAG 双层示例注入**：13 条静态示例覆盖 JOIN / 时间窗口 / 分组粒度 / 前N实体 / 相关子查询规避，配合 `bge-m3` 向量 + BM25 + RRF + reranker 检索的历史相似题；静态库守"同域同题唯一、禁墙钟锚点、**与评测集零重叠**"，动态示例守"分数 ≥0.45、与静态去重、不覆盖同题"。金标准 45 题 **SQL 完全匹配 77.8%（35/45）**、结果一致 84.4%（38/45）、逻辑正确 91.1%（41/45）（详见技术文档 4.4、7.12、7.13）。**该 45 题全部在索引内（探针实测 45/45 命中同题），故另建 30 题 held-out 集验证泛化：逻辑正确 100%（30/30）、结果集合一致 90%，RAG 开关零差异（见 4.5）**
- **双路线表格问答**：小表（<12KB）直接推理，大表（≥12KB）转 SQLite 用 SQL 分析；题库匹配用 bigram 相似度 + 引号实体精排
- **对话持久化**：登录用户对话落库 conversations/messages 表（SQLite），重启后端多轮上下文不丢失；游客用内存会话（1h TTL）
- **性能监控**：请求明细写入 metrics.db（保留 7 天），/api/metrics 按分钟聚合趋势
- **执行可靠性三件套**：① 两档执行超时（校验 30s / 最终 90s，progress handler 真中断）；② 慢 SQL 确定性等价改写（"每组最新一条"的相关子查询 → 行值 IN 聚合，不调 LLM、保留并列行）；③ 元问题确定性门控（不调 LLM 直接答）。LLM 改写只做最后兜底——实测它会静默改语义（把外层条件下推进聚合子查询，同一题 15 行变 355 行）
- **回答可信度三件套**：① **数字溯源护栏**——摘要里的每个数字回查结果集，对不上的比例过高就整段丢弃（宁可少一段文字，也不展示模型编的数字）；② **口径注释规范化**——模型把不存在的维度映射到真实字段后会自己补一句"（个人客户近似代表女性客户）"，这类自造等价一律裁掉，只保留"数据无「X」，已改用「Y」"的事实披露；③ **相对时间基准披露**——历史快照下"最近30天"按数据内日期算，凡是落在时间口径的查询都显式告知基准日（不静默换口径）
- **误操作护栏**：内置演示域（金融/医疗/通信）是金标准评测与交付结果的基准数据，上传接口默认拒绝写入、需二次确认；管理接口 `/api/admin/*` 仅本机回环可访问，远程需 `X-Admin-Token`

## 🧪 测试

```bash
# 后端单元测试（454 用例，零 API 调用，约 15 秒；另有 26 个分层用例默认跳过）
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
│   │   ├── cap_meta.py             #     能力清单接口（GET /api/capabilities）
│   │   └── auth.py / conversations.py / admin.py
│   ├── core/                       #   核心模块
│   │   ├── text2sql.py             #     Text2SQL（表结构中文增强 + few-shot + RAG 示例）
│   │   ├── sql_rewrite.py          #     确定性等价改写（慢相关子查询 → 行值 IN 聚合）
│   │   ├── demo_replay.py          #     演示回放（DEMO_MODE 断网兜底：命中录制即重放）
│   │   ├── safety.py               #     SQL 三层安全校验（关键词→语法→EXPLAIN）
│   │   ├── db.py                   #     连接管理 + 两档执行超时
│   │   ├── meta_qa.py              #     元问题确定性门控（表数/行数/列名）
│   │   ├── table_qa.py             #     非结构化问答引擎（小表直推 / 大表 SQL / 预测 / 定位）
│   │   ├── rag.py / fewshot.py     #     RAG 检索与示例自积累
│   │   ├── sql_columns.py          #     列级 schema 缓存与值域校验
│   │   ├── importer.py             #     Excel/CSV 导入（脏输入加固）
│   │   ├── capabilities.py         #     能力注册表（manifest 声明 + 统一信封，主链路单一分支）
│   │   ├── chart_infer.py / summary.py / router.py
│   │   ├── report.py / modeling.py #     报告编排 / 异常检测与趋势预测
│   │   ├── llm.py                  #     LLM 适配（DeepSeek / 平台推理服务）
│   │   └── auth.py / session.py / metrics.py / errors.py / progress.py
│   ├── tests/                      #   454 用例（零 API）+ 26 个分层用例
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
│   ├── 作品运行结果/                #   ★ 全量 1467 题运行结果（按 id 对应，含 xlsx / html / 官方格式副本）
│   ├── 题一_结构化/                 #   batch_test.py 导出目录（历史批次产物，勿当提交文件用）
│   ├── 题一_非结构化/               #   787 题答案提交文件（三个任务）
│   └── slow_sql_report.json        #   慢 SQL 巡检报告
├── archive/                        # 本地归档：历史评审报告等（不入库，可整目录删）
├── docs/                           # 技术文档 / 运行结果 / 第三方组件声明
├── 一键启动_网页版.bat / 一键启动_悬浮球.bat   # 评审与普通使用（只需 Python）
├── 一键启动_演示模式.bat                      # 现场答辩：离线回放（不联网、不调模型）
├── 启动项目.bat / 清理并启动.bat              # 开发模式（需要 Node.js）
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
| `export_works_results.py` | **全量运行结果导出**：逐题校验 id 覆盖 + 执行全部结构化 SQL → `output/作品运行结果/`（xlsx / html / 官方格式副本） |
| `scan_slow_sql.py` | **慢 SQL 巡检**：提交文件里的 SQL 逐条实测，找出超时/慢查询（含相关子查询识别） |
| `scan_meta_questions.py` | 元问题扫描（评估确定性门控的覆盖面与误伤） |
| `quality_check.py` | 答案质量诊断（空答案/格式异常等） |
| `run_benchmark.py` + `benchmark.json` | 金标准 45 题评测 |
| `run_benchmark_heldout.py` + `benchmark_heldout.json` | **泛化验证**：30 题 held-out 集，含索引同题探针（问题相似度 / 表列标识符 Jaccard / SQL 操作形状三信号）与 RAG 开/关对照 |
| `audit_fewshot_coverage.py` | **示例库覆盖度审计**：把 17 条规则转成可检测信号，输出"规则 × 示例"矩阵 + 与两套评测集的泄漏比对（只读） |
| `rebuild_fewshot_clean.py` | **示例库清洗**：把与评测集重叠的示例置为停用（保留可审计），补入不与评测集重叠的新示例；`--dry-run` / `--apply` |
| `probe_sql.py` | 单题 SQL 生成探针，用于快速迭代提示词而不跑整套评测 |
| `batch_sql_submit.py` | 早期 680 题生成脚本，已被 `batch_test.py` 取代（保留备查） |
| `record_demo.py` | **演示回放录制**：把 `scripts/demo_questions.json` 里的问题跑一遍存入 `backend/data/demo_replay.json`（`--list` 查看 / `--only` 单题重录） |

## 📊 评测结果

| 指标 | 结果 |
|------|------|
| 结构化 680 题 SQL 可执行率 | **100%**（当前提交文件逐条实测；超时 0、报错 0，最慢 1.20s） |
| 非结构化 787 题答案生成率 | **100%**（500 + 48 + 239 全部有答案；其中 45 题证据不足以支撑结论时输出「无法确定」，742 题为实质作答） |
| 金标准评测（45 题）SQL 完全匹配率 | **77.8%**（35/45；示例库清洗 + 列选择规则后；此前 84.4% 系示例与题集重叠，见技术文档 7.12/7.13） |
| 金标准结果一致率（含列写法差异） | **84.4%**（38/45） |
| 金标准逻辑正确率 | **91.1%**（41/45；4 题失败中 f13/h14 为参考 SQL 瑕疵、t03 为问法歧义、f14 为去重口径，见技术文档 4.4） |
| **泛化验证：held-out 30 题逻辑正确率** | **100%**（30/30）；其中索引无任何近似题的严格子集 16 题为 **100%**（16/16）；结果集合一致 90.0%（27/30） |
| **泛化验证：RAG 开/关对照** | 30 题逐题判定**完全相同**（提升 0、回退 0）——能力来自表结构上下文 + 静态 few-shot + 规则，非检索记忆 |
| 官方样例答案匹配（6 道） | 完全一致 |
| 后端单元测试 | **569 passed / 26 skipped**（含 7 条多 worker 行为测试；skipped 为需真实 LLM 的分层用例，加 `LLM_SMOKE=1 SEMANTIC_REGRESSION=1` 后 26 passed） |
| 桌面端单元测试 | **32 passed**（`frontend` 下 `npm run test:desktop`，覆盖悬浮球几何 / `app://` 路径解析 / netstat 解析，不需要 Electron 运行时） |
| 异构库导入测试 | **58 passed**（模拟驱动锁逻辑）+ **真实 MySQL 8.0.45 端到端**（`verify_mysql_live.py`，6 项值校验全过）+ **真实 PostgreSQL 17.10 端到端**（`verify_pg_live.py`，31 项断言全过，含 26 列「声明类型 vs `typeof()`」核对） |

## 📚 文档

- [技术文档（提交版）](docs/技术文档.docx) — 按官方模板撰写，11 页，含业务流程图与技术架构图（封面团队信息待填）
- [技术文档（详细版）](docs/技术文档_详细版.md) — 提交版之外的完整实现细节，可作附录
- [展示 PPT](docs/展示PPT_智能数据分析系统.pptx) — 14 页展示幻灯（封面团队信息待填）
- [演示视频分镜脚本](docs/演示视频分镜脚本.md) — 约 4:30 录屏脚本与提问清单
- [作品运行结果](docs/作品运行结果.md) — 全量 1467 题结果说明 + 样例提问验证报告
- [部署环境配置说明](docs/部署环境配置说明.md) — 环境要求、启动步骤、数据准备与导入、演示回放
- [现场演示操作卡](docs/现场演示操作卡.md) — 决赛现场用的赛前检查、5 分钟脚本与 Plan B
- [能力注册表](docs/能力注册表.md) — 怎么加一个新能力而不动主链路，以及为什么没上 MCP
- [并发与性能](docs/并发与性能.md) — 单机能扛多少、五个瓶颈的实测与改法
- [教师口径分歧裁决清单](docs/教师口径分歧裁决清单.md) — 蒸馏数据 213 条逐条裁决
- [风险清单](docs/风险清单.md) — 已知风险、口径决策依据与残余风险
- [第三方组件声明](docs/THIRD_PARTY.md) — 开源许可证

## 📦 五件交付物与打包

官方要求（一）技术文档（二）演示视频（三）可运行程序 + 部署说明（四）运行结果（五）展示 PPT。
五件已齐备（视频见 `dist_submit/智能数据分析系统提交版/演示视频.mp4`）。一键校验与打包：

```bash
python scripts/pack_submission.py --dry-run              # 只校验交付物完整性 + 列打包清单
python scripts/pack_submission.py --team 你的队名         # 生成「梧桐_1_你的队名.zip」（含库版，约 137MB）
python scripts/pack_submission.py --team 你的队名 --no-db # 精简版（约 18MB，解压后需先 import_data.py）
```

打包脚本会自动排除 `backend/.env`、数据库（`--no-db` 时）、上传目录、向量索引与构建产物，并放行
`backend/.env.example` 供评审配置密钥。

## 🏆 竞赛信息

- 赛道：中国移动"九天·梧桐"AI+数据创新赛道
- 赛题：智能数据分析系统（初级）
- 提交物：技术文档 + 演示视频 + 可运行程序 + 运行结果 + PPT

## 📄 许可

本项目为参赛作品，业务代码自主开发。第三方依赖均为开源软件（MIT/BSD/Apache/LGPL），详见 [docs/THIRD_PARTY.md](docs/THIRD_PARTY.md)。
