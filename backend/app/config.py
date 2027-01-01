"""全局配置：从项目根目录或 backend 目录的 .env 读取。"""
import os
import secrets
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
ROOT_DIR = BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(ROOT_DIR / ".env"), str(BACKEND_DIR / ".env")), extra="ignore")

    # 存储：开发默认 SQLite；生产建议 postgresql+psycopg://user:pwd@host:5432/testcase
    DATABASE_URL: str = Field(default=f"sqlite:///{ROOT_DIR / 'data' / 'testcase.db'}", repr=False)
    DATA_DIR: str = str(ROOT_DIR / "data")
    MAX_UPLOAD_MB: int = 10

    # 私有图片按记录选择存储位置。测试配置不读取本机桶和访问密钥。
    OBJECT_STORAGE_BACKEND: Literal["database", "s3"] = "database"
    OBJECT_STORAGE_ENDPOINT: str = ""
    OBJECT_STORAGE_BUCKET: str = ""
    OBJECT_STORAGE_REGION: str = "garage"
    OBJECT_STORAGE_ADDRESSING_STYLE: Literal["auto", "path", "virtual"] = "path"
    OBJECT_STORAGE_ACCESS_KEY: str = Field(default="", repr=False)
    OBJECT_STORAGE_SECRET_KEY: str = Field(default="", repr=False)

    # 登录
    JWT_SECRET: str = Field(default="change-me-in-production-please-use-32+chars", repr=False)
    JWT_EXPIRE_HOURS: int = 72
    ADMIN_USER: str = "admin"
    ADMIN_PASSWORD: str = Field(default="admin123", repr=False)

    # 对话模型（DeepSeek，OpenAI 兼容协议）
    CHAT_BASE_URL: str = "https://api.deepseek.com"
    CHAT_API_KEY: str = Field(default="", repr=False)
    OPENAI_API_KEY: str = Field(default="", repr=False)
    CHAT_MODEL: str = "deepseek-chat"
    CHAT_TIMEOUT: float = 90
    AI_INTERACTIVE_DAILY_TOKENS: int = Field(default=100000, ge=0, le=10**9)
    AI_INTERACTIVE_REQUEST_TOKENS: int = Field(default=16000, ge=0, le=10**7)
    LOCAL_CHAT_MODEL: str = "qwen3.8:27b-q4_K_M"
    LOCAL_CHAT_CONTEXT: int = Field(default=32768, ge=4096, le=131072)
    AI_CONTEXT_LIMITS_JSON: str = "{}"
    AI_TOKENIZER_FILES_JSON: str = "{}"
    LOCAL_CHAT_TIMEOUT: float = Field(default=900, gt=0)
    AI_ALLOW_CLOUD_DATA: bool = True
    AI_ALLOW_CLOUD_IMAGES: bool = False
    # Reporting rate only. The provider charges USD, not this RMB estimate.
    AI_USD_CNY_RATE: float = Field(default=7.0, gt=0, allow_inf_nan=False)
    AI_TASK_MODELS_JSON: str = "{}"
    AI_PRICES_JSON: str = "{}"

    # 向量库：留空使用 Qdrant 本地持久化目录 DATA_DIR/qdrant；生产可填 http://127.0.0.1:6333
    QDRANT_URL: str = ""
    QDRANT_COLLECTION: str = "test_cases"

    # 向量模型：provider=auto 时，配了 EMBED_API_KEY 用远端 API，否则用本地 BGE 模型
    EMBED_PROVIDER: str = "auto"  # auto / local / openai / off
    LOCAL_EMBED_MODEL: str = "BAAI/bge-small-zh-v1.5"
    EMBED_BASE_URL: str = "https://api.openai.com/v1"
    EMBED_API_KEY: str = Field(default="", repr=False)
    EMBED_MODEL: str = "text-embedding-3-small"

    # 视觉模型（图片附件自动描述；留空则跳过）
    VISION_BASE_URL: str = "https://api.openai.com/v1"
    VISION_API_KEY: str = Field(default="", repr=False)
    VISION_MODEL: str = "gpt-4o-mini"

    AI_WORKER_CONCURRENCY: int = Field(default=10, ge=1, le=32)
    AGENT_MAX_STEPS: int = 8
    SESSION_HISTORY_TURNS: int = 6

    # 禅道（读取需求、关联研发任务与附件；建议使用只读的服务账号）
    ZENTAO_BASE_URL: str = ""      # 如 https://lengliwh.chandao.net/ ；粘贴完整需求地址时可自动识别
    ZENTAO_ACCOUNT: str = Field(default="", repr=False)
    ZENTAO_PASSWORD: str = Field(default="", repr=False)
    # 执行中心按 KOne 产品名匹配禅道产品 ID，写入账号与原只读账号隔离。
    ZENTAO_BUG_PRODUCTS: dict[str, int] = Field(default_factory=dict)
    ZENTAO_BUG_ACCOUNT: str = Field(default="", repr=False)
    ZENTAO_BUG_PASSWORD: str = Field(default="", repr=False)
    # 语雀：个人/团队 Token（设置 → Token，勾选读取权限）；不填时可使用已登录的本机工作台与 Chrome 扩展
    YUQUE_TOKEN: str = Field(default="", repr=False)
    # 飞书：自建应用 App ID / Secret（需开通云文档读取权限，并把应用添加为文档协作者）
    FEISHU_APP_ID: str = Field(default="", repr=False)
    FEISHU_APP_SECRET: str = Field(default="", repr=False)
    # 报告归档单独启用，仅允许按资料库配置的目标文件夹。解析失败只禁用归档。
    FEISHU_REPORT_ARCHIVE_ENABLED: bool = False
    FEISHU_REPORT_FOLDERS: str = Field(default="{}", repr=False)
    # Figma：Personal Access Token（Settings → Security → Personal access tokens，file_content:read）
    FIGMA_TOKEN: str = Field(default="", repr=False)
    EXTERNAL_TIMEOUT: float = 30
    EXTERNAL_MAX_IMAGES: int = 6   # 每篇文档最多识别的图片数（OCR）


def running_tests() -> bool:
    # This may run before pytest has collected the first test or loaded fixtures.
    return ("pytest" in sys.modules or "starlette.testclient" in sys.modules
            or "PYTEST_CURRENT_TEST" in os.environ or "KASIQA_TEST_MODE" in os.environ)


class _IsolatedSettings(Settings):
    @classmethod
    def settings_customise_sources(cls, settings_cls, init_settings, **kwargs):
        # No credentials, model endpoints, remote vector stores or other inherited settings.
        return (init_settings,)


_test_dir = None
demo_dir = None
if running_tests():
    if os.environ.get("DATABASE_URL"):
        raise RuntimeError("自动化测试禁止指定 DATABASE_URL，请移除该环境变量后重试")
    _test_dir = TemporaryDirectory(prefix="kasiqa-test-")
    settings = _IsolatedSettings(
        _env_file=None,
        LOCAL_CHAT_MODEL="",  # Tests must opt in with an explicit fixture.
        DATA_DIR=_test_dir.name,
        DATABASE_URL=f"sqlite:///{_test_dir.name}/t.db",
        ADMIN_USER=os.environ.get("KASIQA_TEST_USER", "admin"),
        ADMIN_PASSWORD=os.environ.get("KASIQA_TEST_PASSWORD", "admin123"),
        JWT_SECRET=secrets.token_hex(32),
        EMBED_PROVIDER="local" if "pytest" in sys.modules else "off",
    )
elif os.environ.get("KONE_DEMO") == "1":
    # A rehearsal can never point at an existing DB, an object store or real API keys.
    demo_dir = TemporaryDirectory(prefix="kone-demo-")
    settings = _IsolatedSettings(
        _env_file=None, DATA_DIR=demo_dir.name, DATABASE_URL=f"sqlite:///{demo_dir.name}/demo.db",
        ADMIN_PASSWORD=secrets.token_urlsafe(16), JWT_SECRET=secrets.token_hex(32),
        EMBED_PROVIDER="off", LOCAL_CHAT_MODEL="", AI_ALLOW_CLOUD_DATA=False,
    )
else:
    settings = Settings()


def require_test_database(url: str) -> None:
    """Reject a preloaded engine or settings that do not belong to this test process."""
    if (_test_dir is None or url != f"sqlite:///{_test_dir.name}/t.db"
            or settings.DATABASE_URL != url or settings.DATA_DIR != _test_dir.name):
        raise RuntimeError("未使用本次自动创建的测试数据库，已阻止连接。请在独立进程中运行测试。")
