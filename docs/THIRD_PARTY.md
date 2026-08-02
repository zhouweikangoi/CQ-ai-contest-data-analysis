# 第三方开源组件声明

本作品基于以下开源组件构建，特此声明其名称、用途与许可证。

## 后端（Python）

| 组件 | 版本要求 | 用途 | 许可证 |
|------|---------|------|--------|
| FastAPI | >=0.110 | Web 应用框架 | MIT |
| uvicorn | >=0.27 | ASGI 服务器 | BSD-3-Clause |
| httpx | >=0.27 | HTTP 客户端（调用大模型 API） | BSD-3-Clause |
| sqlparse | >=0.5 | SQL 语法解析与安全校验 | BSD-3-Clause |
| python-dotenv | >=1.0 | 环境变量管理 | BSD-3-Clause |
| python-multipart | >=0.0.6 | 文件上传表单解析 | Apache-2.0 |
| openpyxl | >=3.1 | Excel 文件解析 | MIT |
| pandas | >=2.0 | 表格数据解析与分析 | BSD-3-Clause |
| numpy | >=1.24 | 数值计算（回归/统计建模） | BSD-3-Clause |
| pymysql | >=1.1 | MySQL 数据库连接 | MIT |
| psycopg2-binary | >=2.9 | PostgreSQL 数据库连接 | LGPL-3.0（带链接例外） |

## 前端（Node.js / npm）

| 组件 | 版本 | 用途 | 许可证 |
|------|------|------|--------|
| React | ^19.2.7 | UI 框架 | MIT |
| React-DOM | ^19.2.7 | DOM 渲染 | MIT |
| Vite | ^8.1.1 | 前端构建工具 | MIT |
| TypeScript | ~6.0.2 | 类型系统 | Apache-2.0 |
| ECharts | ^6.1.0 | 数据可视化图表库 | Apache-2.0 |
| echarts-for-react | ^3.0.6 | ECharts React 封装 | MIT |
| tslib | ^2.8.1 | TypeScript 运行时辅助 | 0BSD |
| oxlint | ^1.71.0 | 代码静态检查 | MIT |

## 说明

1. 上述组件均为开源软件，其版权归各自作者所有。
2. 除 psycopg2-binary（LGPL-3.0）外，全部为宽松许可（MIT / BSD / Apache / 0BSD），允许自由使用、修改与分发，包括商业用途。
3. psycopg2 以动态链接方式使用（LGPL 允许），且本作品为参赛教育用途，不涉及闭源分发。
4. 完整许可文本见各组件官方仓库。

## 自研代码声明

本项目除上述第三方依赖外，全部业务代码（Text2SQL 引擎、安全校验、非结构化问答、决策报告、数据建模、前端界面等）均为团队自主开发，未复制其他项目的源代码。
