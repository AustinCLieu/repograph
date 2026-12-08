from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator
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

    # Ask (Anthropic Claude). The key is read from LLM_API_KEY, or ANTHROPIC_API_KEY as a fallback.
    llm_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("LLM_API_KEY", "ANTHROPIC_API_KEY")
    )
    llm_model: str = "claude-opus-5-5"
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    llm_max_output_tokens: int = 8000  # includes the model's thinking
    llm_timeout_seconds: float = 45.0  # per attempt; one retry at most
    # Server-side refusal fallback (beta) on models that support it. Set false if your account rejects it.
    llm_refusal_fallback: bool = True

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
