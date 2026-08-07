# 📊 智能数据分析系统

> 2026 第二届重庆市 AI 大模型创新应用大赛 · 中国移动"九天·梧桐"AI+数据创新赛道 · 赛题 1
> AI 驱动的对话式数据分析工具：自然语言提问 → 自动生成 SQL → 执行分析 → 可视化展示

## ✨ 功能特性

| 能力 | 说明 |
|------|------|
| 🗄️ **结构化问答** | 自然语言 → Text2SQL → 查询结果 + 自动图表（柱状/折线/饼图） |
| 📋 **非结构化表格问答** | 直接解析 Markdown/HTML 表格回答，大表自动转 SQL 分析 |
| 📄 **决策报告** | Agent 化编排：自动拆解 2-4 个分析子问题，综合生成多维决策报告 |
| 🔬 **自动数据建模** | 3σ 异常检测 + 线性回归/指数平滑预测 + 季节性分解 |
| 🧠 **智能路由** | 自动识别问题意图（查询/报告/建模），路由到对应分析链路 |
| 💬 **多轮对话** | 支持追问（"那机构客户呢？"自动结合上文生成 SQL） |
| 🔐 **用户系统** | 注册/登录，对话历史跨设备持久保存（PBKDF2 加密存储） |
| 📁 **多数据源** | SQLite / Excel / CSV / MySQL / PostgreSQL，支持自定义域 |
| 🛡️ **SQL 安全** | 三层校验（危险关键词 → 语法解析 → EXPLAIN 试运行） |

## 🏗️ 技术架构

```
┌─────────────────────────────────────────────────┐
│        前端 React 19 + TypeScript + Vite + ECharts │
│   结构化问答 │ 非结构化表格 │ 上传面板 │ 报告/建模    │
└──────────────────────┬──────────────────────────┘
                       │ HTTP /api
┌──────────────────────┴──────────────────────────┐
│            后端 FastAPI (Python)                  │
│  /api/chat  /api/table-qa  /api/report           │
│  /api/model /api/ask       /api/upload           │
│  ┌──────────────────────────────────────────┐    │
│  │ core/: text2sql│safety│db│table_qa        │    │
│  │        report│modeling│router│session│llm │    │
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
- **Few-shot 示例注入**：6 个高质量示例让 LLM 模仿，准确率 82% → 93.3%
- **双路线表格问答**：小表（<12KB）直接推理，大表（≥12KB）转 SQLite 用 SQL 分析

## 🚀 快速开始

### 环境要求
- Python 3.10+
- Node.js 18+
- DeepSeek API Key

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

### 2. 配置 API Key

```bash
cd backend
cp .env.example .env
# 编辑 .env，填入 DEEPSEEK_API_KEY
```

### 3. 导入比赛数据（可选）

```bash
# 生成 finance.db / healthcare.db / telecom.db
python scripts/import_data.py
```

### 4. 启动

```bash
# 方式一：一键启动（Windows）
双击 start.bat

# 方式二：手动启动
cd backend && python -m uvicorn main:app --host 0.0.0.0 --port 8000
cd frontend && npx vite --host 0.0.0.0
```

访问 http://127.0.0.1:5173

## 🧪 测试

```bash
# 后端单元测试（71+ 用例：安全链/意图路由/图表推断/认证/持久化/错误翻译）
cd backend && pip install -r requirements-dev.txt
python -m pytest tests -q

# 前端 E2E（Playwright，需后端运行 + DeepSeek Key，首次需 npx playwright install chromium）
cd frontend
npm run test:e2e

# 性能监控（API 响应时间统计 + 慢查询日志，重启清零）
curl http://127.0.0.1:8000/api/metrics
```

## 📖 使用指南

### 结构化问答
1. 注册/登录（或游客模式进入）
2. 顶部选择数据域（💰金融 / 🏥医疗 / 📡通信 / 自定义）
3. 输入自然语言问题，如"统计不同类型的客户数量"（输入时自动提示表名/字段名）
4. 系统自动生成 SQL → 校验 → 执行 → 展示表格 + 图表
5. 可点击"📄 生成决策报告"或"🔬 自动数据建模"深度分析
6. 开启"🧠 智能路由"后自动识别问题类型
7. 登录用户：左侧"历史会话"列表可随时恢复之前的对话（跨刷新、跨设备、滚动加载）
8. 对话可"导出"为 Markdown / HTML / Word（.docx）文件，或"打印"（浏览器另存为 PDF）
9. 点击"🌙/☀️"切换暗色/亮色模式（自动记忆，跟随系统偏好）
10. 输入时自动提示表名/字段名（含示例值）/聚合函数
11. 顶部"📊 性能监控"入口：请求耗时趋势图、端点统计、慢请求列表（30s 自动刷新，数据持久化 7 天）

### 非结构化表格问答
1. 切换"📋 非结构化表格"模式
2. 选择任务类型（表格内容理解 / 多步检索分析 / 表格领域运算）
3. 点击示例题目或"🎲 随机出题"
4. 查看 AI 答案（直接推理或 SQL 分析路线）

### 数据上传
1. 点击"📁 上传数据"
2. 选择文件（Excel/CSV）或填写数据库连接（MySQL/PostgreSQL）
3. 选择目标域或创建自定义域
4. 上传后立即可对话查询

## 📁 项目结构

```
├── backend/
│   ├── main.py            # FastAPI 入口
│   ├── config.py          # 配置（API Key、数据库路径）
│   ├── requirements.txt   # 依赖
│   ├── api/               # 接口层
│   │   ├── chat.py        #   结构化问答
│   │   ├── table_qa.py    #   非结构化表格问答
│   │   ├── report.py      #   决策报告
│   │   ├── modeling.py    #   数据建模
│   │   ├── ask.py         #   智能路由
│   │   ├── upload.py      #   数据上传/导入
│   │   ├── auth.py        #   用户注册/登录/登出
│   │   └── conversations.py # 会话历史管理
│   ├── core/              # 核心模块
│   │   ├── text2sql.py    #   Text2SQL 引擎
│   │   ├── safety.py      #   SQL 安全校验链
│   │   ├── db.py          #   数据库管理
│   │   ├── table_qa.py    #   非结构化问答引擎
│   │   ├── report.py      #   报告生成（Agent 编排）
│   │   ├── modeling.py    #   异常检测/趋势预测/季节分解
│   │   ├── router.py      #   意图路由
│   │   ├── session.py     #   多轮对话会话
│   │   ├── auth.py        #   用户认证（users.db + PBKDF2）
│   │   └── llm.py         #   DeepSeek 调用（超时/重试）
│   └── data/              # 数据库文件（gitignore）
├── frontend/
│   └── src/
│       ├── App.tsx        # 主界面
│       ├── api/           # API 客户端
│       ├── components/    # 组件（聊天/表格/图表/上传/报告/建模）
│       └── types/         # 类型定义
├── scripts/
│   ├── import_data.py     # 比赛数据导入
│   ├── build_schema_cn.py # 中文表结构元数据构建
│   ├── batch_sql_submit.py # 680 题 SQL 批量生成
│   ├── batch_table_qa.py  # 787 题非结构化批量生成
│   ├── run_benchmark.py   # 金标准评测
│   └── benchmark.json     # 45 题评测集
├── docs/
│   ├── 技术文档.md         # 作品技术文档
│   ├── 作品运行结果.md      # 样例提问验证报告
│   └── THIRD_PARTY.md     # 第三方开源组件声明
├── output/submission/     # 竞赛提交文件（680 题 SQL）
└── start.bat              # 一键启动脚本
```

## 📊 评测结果

| 指标 | 结果 |
|------|------|
| 结构化 680 题 SQL 可执行率 | **100%** |
| 非结构化 787 题答案生成率 | **100%** |
| 金标准评测（45 题）逻辑正确率 | **93.3%** |
| 金标准完全匹配率 | **42.2%** |
| 官方样例答案匹配（6 道） | 完全一致 |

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
