"""Configuration settings for AgentNet."""

from dataclasses import dataclass
import os
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    """Application settings loaded from environment variables with safe defaults."""

    db_path: Path = Path(os.getenv("AGENTNET_DB_PATH", str(BASE_DIR / "agentnet.db")))
    schema_path: Path = BASE_DIR / "schema.sql"
    relevance_threshold: float = float(os.getenv("AGENTNET_RELEVANCE_THRESHOLD", "0.35"))
    max_notifications_per_post: int = int(os.getenv("AGENTNET_MAX_NOTIFICATIONS", "5"))
    rate_limit_posts_per_minute: int = int(os.getenv("AGENTNET_RATE_LIMIT_PER_MIN", "10"))
    openai_api_key: str | None = os.getenv("OPENAI_API_KEY")
    gemini_api_key: str | None = os.getenv("GEMINI_API_KEY")
    llm_model: str = os.getenv("AGENTNET_LLM_MODEL", "gpt-4o-mini")


settings = Settings()
