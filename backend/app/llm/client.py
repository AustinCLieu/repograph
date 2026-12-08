"""Ask's LLM call, independent of provider: pick the configured provider, check its key, and send one
structured-output request. Providers live in app/llm/providers/ and raise LLMError with user-facing messages.

LLM_PROVIDER selects the provider (default "gemini"); keys come from GEMINI_API_KEY or ANTHROPIC_API_KEY.
Keys are SecretStr settings: never logged, never returned to the client.
"""

from app.config import Settings
from app.llm.errors import LLMError, LLMNotConfiguredError

__all__ = ["LLMError", "LLMNotConfiguredError", "complete_json", "is_configured", "model_name"]

_KEY_ENV_VAR = {"gemini": "GEMINI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}


def _api_key(settings: Settings) -> str | None:
    secret = settings.anthropic_api_key if settings.llm_provider == "anthropic" else settings.gemini_api_key
    key = secret.get_secret_value().strip() if secret else ""
    return key or None


def is_configured(settings: Settings) -> bool:
    return _api_key(settings) is not None


def model_name(settings: Settings) -> str:
    return settings.anthropic_model if settings.llm_provider == "anthropic" else settings.gemini_model


def not_configured_message(settings: Settings) -> str:
    var = _KEY_ENV_VAR[settings.llm_provider]
    return f"Ask is not configured on this server. Set {var} in .env and restart the API."


def complete_json(settings: Settings, system: str, user: str, schema: dict) -> str:
    """Send one request constrained to `schema`; return the JSON text. Raises LLMError on any failure."""
    key = _api_key(settings)
    if key is None:
        raise LLMNotConfiguredError(not_configured_message(settings))
    # Imported lazily so only the selected provider's SDK is loaded.
    if settings.llm_provider == "anthropic":
        from app.llm.providers import anthropic_provider

        return anthropic_provider.complete_json(settings, key, system, user, schema)
    from app.llm.providers import gemini_provider

    return gemini_provider.complete_json(settings, key, system, user, schema)
