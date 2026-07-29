"""
配置管理：从环境变量 / .env 文件读取配置
"""
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()


class Config:
    """全局配置"""

    # DeepSeek API
    DEEPSEEK_API_KEY: str = os.getenv("DEEPSEEK_API_KEY", "")
    DEEPSEEK_BASE_URL: str = os.getenv(
        "DEEPSEEK_BASE_URL", "https://api.deepseek.com"
    )

    # 数据库 — 路径相对于项目根目录（backend/../）
    DB_PATH: str = os.getenv(
        "DB_PATH",
        str(Path(__file__).parent.parent / "backend" / "data" / "sample.db"),
    )

    # 安全
    SQL_TIMEOUT_SECONDS: int = 30
    MAX_RESULT_ROWS: int = 1000

    # 服务
    HOST: str = "0.0.0.0"
    PORT: int = 8000

    @classmethod
    def validate(cls) -> None:
        """启动时校验必要配置"""
        if not cls.DEEPSEEK_API_KEY:
            raise RuntimeError(
                "未设置 DEEPSEEK_API_KEY，请在 .env 文件中配置或设置环境变量"
            )


config = Config()
