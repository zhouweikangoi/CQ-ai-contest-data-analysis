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

    # 大模型提供商：deepseek（默认）| platform（焕新社区·大模型开发平台的推理服务）
    LLM_PROVIDER: str = os.getenv("LLM_PROVIDER", "deepseek")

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

    # 用户系统
    USERS_DB_PATH: str = str(Path(__file__).parent / "data" / "users.db")
    TOKEN_TTL_SECONDS: int = 7 * 24 * 3600  # token 有效期 7 天
    MAX_CONVERSATIONS_PER_USER: int = 50  # 每用户会话上限

    # 性能监控（请求明细持久化，保留 7 天）
    METRICS_DB_PATH: str = str(Path(__file__).parent / "data" / "metrics.db")

    # 非结构化数据目录（赛题数据，可通过环境变量覆盖）
    NONSTRUCTURED_DATA_DIR: str = os.getenv(
        "NONSTRUCTURED_DATA_DIR",
        str(Path(__file__).parent.parent / "赛题1：智能数据分析系统" / "非结构化数据"),
    )

    @classmethod
    def validate(cls) -> None:
        """启动时校验必要配置"""
        if cls.LLM_PROVIDER.strip().lower() == "platform":
            if not cls.PLATFORM_BASE_URL or not cls.PLATFORM_APPCODE:
                raise RuntimeError(
                    "LLM_PROVIDER=platform 时必须配置 PLATFORM_BASE_URL 与 PLATFORM_APPCODE，"
                    "请在 .env 中补充或改回 LLM_PROVIDER=deepseek"
                )
            return
        if not cls.DEEPSEEK_API_KEY:
            raise RuntimeError(
                "未设置 DEEPSEEK_API_KEY，请在 .env 文件中配置或设置环境变量"
            )


config = Config()
