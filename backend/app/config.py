from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"


def _split_csv(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: str = "development"
    app_name: str = "Twiggy Genie API"
    log_level: str = "INFO"

    database_url: str = ""
    alembic_database_url: str = ""

    allowed_hosts: str = "localhost,127.0.0.1,localhost:8000,127.0.0.1:8000,testserver"
    allowed_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    mcp_issuer_url: str = ""

    token_prefix: str = "twg_"
    token_ttl_days: int = 30

    primary_llm_model: str = "gemini-3.8-flash"
    fallback_llm_model: str = "openai/gpt-oss-120b"
    llm_timeout_seconds: int = 25
    gemini_api_key: str = ""
    groq_api_key: str = ""

    max_tool_calls_per_turn: int = 8
    eval_token_rate_limit_per_min: int = 200
    login_rate_limit_per_min: int = 10
    chat_rate_limit_per_min: int = 30

    # Optional LangSmith tracing (disabled by default; zero overhead when false).
    langchain_tracing_v2: bool = False
    langchain_api_key: str = ""
    langchain_project: str = "twiggy-genie"

    @property
    def langsmith_enabled(self) -> bool:
        return bool(self.langchain_tracing_v2 and self.langchain_api_key.strip())

    @property
    def allowed_hosts_list(self) -> list[str]:
        return _split_csv(self.allowed_hosts)

    @property
    def allowed_origins_list(self) -> list[str]:
        return _split_csv(self.allowed_origins)

    @property
    def effective_alembic_url(self) -> str:
        return self.alembic_database_url or self.database_url


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
