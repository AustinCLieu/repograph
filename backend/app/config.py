from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    # Reads backend/.env or the repo-root .env (later files win), then real env vars.
    model_config = SettingsConfigDict(
        env_file=(_REPO_ROOT / ".env", _REPO_ROOT / "backend" / ".env"),
        extra="ignore",
    )

    database_url: str = "postgresql+psycopg://repograph:repograph@localhost:5432/repograph"
    redis_url: str = "redis://localhost:6379/0"
    github_token: str | None = None
    cors_origins: str = "http://localhost:3000"

    # Fetch limits (see CLAUDE.md "Fetch limits and filters").
    max_parsable_files: int = 2000
    max_file_bytes: int = 500 * 1024
    max_tarball_bytes: int = 200 * 1024 * 1024
    max_extracted_bytes: int = 1024 * 1024 * 1024

    # Run Celery tasks inline instead of via Redis. Tests and Redis-less local smoke runs only.
    celery_task_always_eager: bool = False

    # Ask. LLM_PROVIDER picks the provider; each has its own key and model settings.
    llm_provider: Literal["gemini", "anthropic"] = "gemini"
    llm_max_output_tokens: int = 8000  # includes the model's thinking
    llm_timeout_seconds: float = 45.0  # per attempt; one retry at most

    # Ask usage protection (enforced in Redis; Ask is refused if Redis is down). Limits can't be disabled.
    ask_rate_limit_per_minute: int = Field(default=5, ge=1)  # per client
    ask_rate_limit_per_day: int = Field(default=50, ge=1)  # per client, UTC day
    ask_global_limit_per_day: int = Field(default=500, ge=1)  # whole server, UTC day
    ask_max_concurrent: int = Field(default=2, ge=1)  # simultaneous LLM requests, whole server

    # Google Gemini (default). gemini-3.5-flash-lite is stable and available on the free tier.
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.5-flash-lite"

    # Anthropic Claude (optional alternative).
    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = "claude-opus-5-5"
    anthropic_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    # Server-side refusal fallback (beta) on models that support it. Set false if your account rejects it.
    anthropic_refusal_fallback: bool = True

    @field_validator("database_url")
    @classmethod
    def _use_psycopg3(cls, v: str) -> str:
        # Accept plain postgres:// URLs but drive them with psycopg 3.
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                return "postgresql+psycopg://" + v[len(prefix) :]
        return v

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
