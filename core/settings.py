"""Application settings loaded from environment variables (and `.env` locally)."""

from functools import lru_cache

from pydantic import Field, PostgresDsn, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Every external URL, key and limit lives here; never hard-code them elsewhere."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # LLM providers (all calls go through LiteLLM)
    groq_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None
    openrouter_api_key: SecretStr | None = None
    # LiteLLM model names. The judge must be a different model family from the generator.
    generator_model: str = "groq/openai/gpt-oss-120b"
    router_model: str = "groq/openai/gpt-oss-20b"  # short JSON plans; its own quota
    judge_model: str = "gemini/gemini-3.5-flash-lite"
    # Tried in order when a model is rate limited or down (skipped when no key is set).
    llm_fallbacks: list[str] = ["gemini/gemini-3.5-flash-lite"]

    # Vector DB
    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: SecretStr | None = None

    # Postgres: the agent only ever uses the read-only DSN
    database_url: PostgresDsn = PostgresDsn(
        "postgresql://finsight:finsight@localhost:5433/finsight"
    )
    database_url_readonly: PostgresDsn = PostgresDsn(
        "postgresql://finsight_ro:finsight_ro@localhost:5433/finsight"
    )

    # Cache
    upstash_redis_url: str | None = None
    upstash_redis_token: SecretStr | None = None

    # Observability
    langfuse_public_key: SecretStr | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_host: str = "http://localhost:3000"  # self-hosted: infra/docker/langfuse.yml
    langfuse_ui_url: str | None = None  # where a browser opens traces, if not langfuse_host
    langfuse_tracing: bool = True  # tests set LANGFUSE_TRACING=false
    environment: str = "local"  # local | staging | production, on every trace
    release: str | None = None  # set by CI; else the git commit
    sentry_dsn: SecretStr | None = None

    # Auth
    supabase_url: str | None = None
    supabase_anon_key: SecretStr | None = None

    # API and UI
    require_user_keys: bool = True  # visitors bring their own Groq key; ours are never used
    api_url: str = "http://localhost:8000"  # where the UI finds the API

    # Limits
    max_agent_steps: int = Field(default=8, ge=1, le=20)
    daily_token_budget_per_user: int = Field(default=200_000, ge=0)


@lru_cache
def get_settings() -> Settings:
    return Settings()
