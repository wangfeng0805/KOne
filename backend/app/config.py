"""全局配置：从项目根目录或 backend 目录的 .env 读取。"""
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
ROOT_DIR = BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(ROOT_DIR / ".env"), str(BACKEND_DIR / ".env")), extra="ignore")

    # 存储：开发默认 SQLite；生产建议 postgresql+psycopg://user:pwd@host:5432/testcase
    DATABASE_URL: str = f"sqlite:///{ROOT_DIR / 'data' / 'testcase.db'}"
    DATA_DIR: str = str(ROOT_DIR / "data")
    MAX_UPLOAD_MB: int = 50

    # 登录
    JWT_SECRET: str = "change-me-in-production-please-use-32+chars"
    JWT_EXPIRE_HOURS: int = 72
    ADMIN_USER: str = "admin"
    ADMIN_PASSWORD: str = "admin123"

    # 对话模型（DeepSeek，OpenAI 兼容协议）
    CHAT_BASE_URL: str = "https://api.deepseek.com"
    CHAT_API_KEY: str = ""
    CHAT_MODEL: str = "deepseek-chat"
    CHAT_TIMEOUT: float = 90

    # 向量库：留空使用 Qdrant 本地持久化目录 DATA_DIR/qdrant；生产可填 http://127.0.0.1:6333
    QDRANT_URL: str = ""
    QDRANT_COLLECTION: str = "test_cases"

    # 向量模型：provider=auto 时，配了 EMBED_API_KEY 用远端 API，否则用本地 BGE 模型
    EMBED_PROVIDER: str = "auto"  # auto / local / openai / off
    LOCAL_EMBED_MODEL: str = "BAAI/bge-small-zh-v1.5"
    EMBED_BASE_URL: str = "https://api.openai.com/v1"
    EMBED_API_KEY: str = ""
    EMBED_MODEL: str = "text-embedding-3-small"

    # 视觉模型（图片附件自动描述；留空则跳过）
    VISION_BASE_URL: str = "https://api.openai.com/v1"
    VISION_API_KEY: str = ""
    VISION_MODEL: str = "gpt-4o-mini"

    AGENT_MAX_STEPS: int = 8
    SESSION_HISTORY_TURNS: int = 6

    # 禅道（读取需求、关联研发任务与附件；建议使用只读的服务账号）
    ZENTAO_BASE_URL: str = ""      # 如 https://lengliwh.chandao.net/ ；粘贴完整需求地址时可自动识别
    ZENTAO_ACCOUNT: str = ""
    ZENTAO_PASSWORD: str = ""
    # 语雀：个人/团队 Token（设置 → Token，勾选读取权限）；不填时只能读取公开文档
    YUQUE_TOKEN: str = ""
    # 飞书：自建应用 App ID / Secret（需开通云文档读取权限，并把应用添加为文档协作者）
    FEISHU_APP_ID: str = ""
    FEISHU_APP_SECRET: str = ""
    # Figma：Personal Access Token（Settings → Security → Personal access tokens，file_content:read）
    FIGMA_TOKEN: str = ""
    EXTERNAL_TIMEOUT: float = 30
    EXTERNAL_MAX_IMAGES: int = 6   # 每篇文档最多识别的图片数（OCR）


settings = Settings()
