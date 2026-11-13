"""
配置管理：从环境变量 / .env 文件读取配置
"""
import os
from pathlib import Path
from dotenv import load_dotenv

# 始终从 backend/.env 加载（无论从哪个目录运行脚本）
_ENV_PATH = Path(__file__).parent / ".env"
if _ENV_PATH.exists():
    load_dotenv(_ENV_PATH)
else:
    load_dotenv()


class Config:
    """全局配置"""

    # DeepSeek API
    DEEPSEEK_API_KEY: str = os.getenv("DEEPSEEK_API_KEY", "")
    DEEPSEEK_BASE_URL: str = os.getenv(
        "DEEPSEEK_BASE_URL", "https://api.deepseek.com"
    )
    # 模型名：用官方现行 ID（deepseek-flash / deepseek-v4-pro）。
    # 旧的 deepseek-chat / deepseek-reasoner 已于 2026-07-24 退役，仅靠兼容路由
    # 转发到 deepseek-flash，随时可能失效，故不再作为默认值。
    DEEPSEEK_MODEL: str = os.getenv("DEEPSEEK_MODEL", "deepseek-flash")
    # 思考模式：disabled（默认，Text2SQL 实测最优）| enabled
    # 开启后推理 token 与正文共用 max_tokens，长推理可能把正文挤成空串。
    DEEPSEEK_THINKING: str = os.getenv("DEEPSEEK_THINKING", "disabled")

    # 大模型提供商：deepseek（默认）| platform（焕新社区·大模型开发平台的推理服务）
    LLM_PROVIDER: str = os.getenv("LLM_PROVIDER", "deepseek")

    # 备用通道（可选）：主通道调用失败时自动降级到该提供商；空 = 不启用
    # 例：主 deepseek + 备 platform（九天）→ 公网抖动/额度用尽时仍能出结果
    LLM_FALLBACK_PROVIDER: str = os.getenv("LLM_FALLBACK_PROVIDER", "")

    # —— 数据生成专用 provider（与 LLM_PROVIDER 完全独立，只在 scripts/ 路径生效）——
    # 用于 SFT 教师样本生成（如 Claude Opus 5），不影响在线推理链路
    LLM_GENERATOR_PROVIDER: str = os.getenv("LLM_GENERATOR_PROVIDER", "anthropic")
    LLM_GENERATOR_MODEL: str = os.getenv("LLM_GENERATOR_MODEL", "claude-opus-5")
    LLM_GENERATOR_CONCURRENCY: int = int(os.getenv("LLM_GENERATOR_CONCURRENCY", "4"))

    # Anthropic API（教师模型专用；不在 LLM_PROVIDER 调度链内）
    ANTHROPIC_API_KEY: str = os.getenv("ANTHROPIC_API_KEY", "")
    ANTHROPIC_BASE_URL: str = os.getenv("ANTHROPIC_BASE_URL", "https://api.anthropic.com")

    # —— platform 提供商配置（在"推理服务-调用"弹窗里取互联网调用地址）——
    # 形如 https://aihuanxin.cn/kunlun/ingress/api-safe/<pool>/<instance>/<service-xxx>/
    PLATFORM_BASE_URL: str = os.getenv("PLATFORM_BASE_URL", "")
    # 应用接入里生成的 AppCode（平台侧鉴权，无需再配 key）
    PLATFORM_APPCODE: str = os.getenv("PLATFORM_APPCODE", "")
    # 接口风格：openai = /v1/chat/completions（vLLM/Qwen3 服务）；
    #          mindie = /generate 原生接口（九天等 atb_mindie 镜像）
    PLATFORM_API_STYLE: str = os.getenv("PLATFORM_API_STYLE", "openai")
    # openai 风格下必须与服务端 mindie_config.json 的 modelName 一致
    PLATFORM_MODEL: str = os.getenv("PLATFORM_MODEL", "Qwen3-8B")

    # 数据库 — 每个域一个独立 SQLite 文件
    DB_DIR: str = os.getenv(
        "DB_DIR",
        str(Path(__file__).parent / "data"),
    )
    # 默认域数据库（兼容旧代码）
    DEFAULT_DB: str = "finance.db"

    @classmethod
    def get_db_path(cls, domain: str = "") -> str:
        """获取域的数据库文件路径"""
        if not domain:
            domain = cls.DEFAULT_DOMAIN
        db_dir = Path(cls.DB_DIR)
        db_dir.mkdir(parents=True, exist_ok=True)
        # 内置域映射
        builtin = {
            "finance": "finance.db",
            "healthcare": "healthcare.db",
            "telecom": "telecom.db",
        }
        filename = builtin.get(domain, f"{domain}.db")
        return str(db_dir / filename)

    # 兼容旧代码的 DB_PATH 属性
    @property
    def DB_PATH(self) -> str:
        return self.get_db_path()

    # 安全
    # SQL 执行预算（秒），两档：
    #   SQL_TIMEOUT_SECONDS        快速预算——首次执行用，慢查询尽快暴露以触发改写重试
    #   SQL_TIMEOUT_EXECUTE_SECONDS 最终预算——改写失败时兜底重跑，避免"正确但慢"的
    #                               查询拿不到结果（正确性优先于速度）
    SQL_TIMEOUT_SECONDS: int = 30
    SQL_TIMEOUT_EXECUTE_SECONDS: int = 90
    MAX_RESULT_ROWS: int = 1000

    # 服务
    HOST: str = "0.0.0.0"
    PORT: int = 8000

    # 代理（DeepSeek 为国内 API 可直连；如需代理访问其他服务可配置）
    HTTP_PROXY: str = os.getenv("HTTP_PROXY", "")

    # 行业域名 → 表名前缀映射
    DOMAIN_PREFIXES: dict = {
        "finance": "finance_",
        "healthcare": "healthcare_",
        "telecom": "telecom_",
    }
    # 默认查询行业
    DEFAULT_DOMAIN: str = os.getenv("DEFAULT_DOMAIN", "finance")

    # 文件上传
    UPLOAD_DIR: str = str(Path(__file__).parent / "data" / "uploads")
    MAX_UPLOAD_SIZE: int = 500 * 1024 * 1024  # 500MB
    ALLOWED_EXTENSIONS: list = [".xlsx", ".csv"]
    CUSTOM_DOMAINS_FILE: str = str(Path(__file__).parent / "data" / "custom_domains.json")

    # 管理接口令牌：留空 = 仅本机（127.0.0.1/::1）可访问 /api/admin/*
    # 非空时，远程请求须在 X-Admin-Token 头携带同值。见 core/admin_guard.py
    ADMIN_TOKEN: str = os.getenv("ADMIN_TOKEN", "")

    # 用户系统
    USERS_DB_PATH: str = str(Path(__file__).parent / "data" / "users.db")
    TOKEN_TTL_SECONDS: int = 7 * 24 * 3600  # token 有效期 7 天
    MAX_CONVERSATIONS_PER_USER: int = 50  # 每用户会话上限

    # 性能监控（请求明细持久化，保留 7 天）
    METRICS_DB_PATH: str = str(Path(__file__).parent / "data" / "metrics.db")

    # 跨进程共享运行时状态（多 worker 下的进度快照 + 缓存版本号）
    # 单机 SQLite + WAL：同一台机器上的多个 worker 进程共享同一份；
    # 跨机器需换 Redis（那时数据层本来也要换 PostgreSQL）。见 core/runtime_state.py
    RUNTIME_DB_PATH: str = os.getenv(
        "RUNTIME_DB_PATH", str(Path(__file__).parent / "data" / "runtime.db"))

    # 缓存版本号校验间隔（秒）。多 worker 下必须 > 0，否则别的 worker 上传后
    # 本进程会一直用旧表结构；单 worker 想省掉这次库读可设为 0。
    CACHE_EPOCH_CHECK_SECONDS: float = float(
        os.getenv("CACHE_EPOCH_CHECK_SECONDS", "1.0"))

    # 非结构化数据目录（赛题数据，可通过环境变量覆盖）
    NONSTRUCTURED_DATA_DIR: str = os.getenv(
        "NONSTRUCTURED_DATA_DIR",
        str(Path(__file__).parent.parent / "赛题1：智能数据分析系统" / "非结构化数据"),
    )

    # —— 多跳检索开关（默认 OFF；开启后首轮 SQL 失败/0 行触发二次 RAG 检索）——
    ENABLE_MULTI_HOP: bool = os.getenv("ENABLE_MULTI_HOP", "0") == "1"

    # —— RAG 升级相关开关 ——
    # 重排序（bge-reranker-base）默认开（纯增益）
    RERANK_ENABLED: bool = os.getenv("RERANK_ENABLED", "1") == "1"
    # 启动后预热 RAG（默认开）：warmup() 自己起 daemon 线程，不阻塞启动，
    # 但能让首问不必等模型加载。实测未预热时首问 22.2s、后续 1.1s，
    # 答辩现场第一问就卡 20 秒很难看；预热后首问约 2s。
    # 内存极紧的机器可设 RAG_PRELOAD_ON_START=0，把加载推给首个请求。
    RAG_PRELOAD_ON_START: bool = os.getenv("RAG_PRELOAD_ON_START", "1") == "1"

    @classmethod
    def validate(cls) -> None:
        """启动时校验必要配置"""
        def _check_provider(provider: str, role: str) -> None:
            if provider == "platform":
                if not cls.PLATFORM_BASE_URL or not cls.PLATFORM_APPCODE:
                    raise RuntimeError(
                        f"{role}=platform 时必须配置 PLATFORM_BASE_URL 与 PLATFORM_APPCODE，"
                        "请在 .env 中补充或改用 deepseek"
                    )
            elif not cls.DEEPSEEK_API_KEY:
                raise RuntimeError(
                    f"未设置 DEEPSEEK_API_KEY（{role}=deepseek 需要），"
                    "请在 .env 文件中配置或设置环境变量"
                )

        _check_provider(cls.LLM_PROVIDER.strip().lower(), "LLM_PROVIDER")

        # 备用通道配了就要能用（配了但缺参数 = 降级时才发现，等于没有）
        fallback = cls.LLM_FALLBACK_PROVIDER.strip().lower()
        if fallback and fallback != cls.LLM_PROVIDER.strip().lower():
            _check_provider(fallback, "LLM_FALLBACK_PROVIDER")


config = Config()
