from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "development"
    log_level: str = "INFO"

    database_url: str = "sqlite:///./sentinelops.db"
    redis_url: str = "redis://localhost:6379/0"

    llm_provider: str = "mock"  # openai | anthropic | mock
    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"
    anthropic_api_key: str | None = None
    anthropic_model: str = "claude-sonnet-4-20250514"

    max_investigation_cycles: int = 3
    agent_task_timeout_seconds: int = 120

    webhook_secret: str = "change-me"

    # Embeddings for investigation memory (pgvector / vector search)
    embedding_provider: str = "mock"  # mock | openai
    embedding_model: str = "text-embedding-3-small"
    embedding_dim: int = 1536
    openai_embedding_api_key: str | None = None  # falls back to openai_api_key

    # Optional Langfuse LLM observability (Phase 8)
    langfuse_public_key: str | None = None
    langfuse_secret_key: str | None = None
    langfuse_host: str = "https://cloud.langfuse.com"


@lru_cache
def get_settings() -> Settings:
    return Settings()
