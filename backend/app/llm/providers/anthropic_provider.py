"""Anthropic Claude client for Ask: one structured-output request, with provider errors mapped to
user-facing messages. The API key comes from settings (LLM_API_KEY / ANTHROPIC_API_KEY) and is never logged.
"""

import logging

import anthropic

from app.config import Settings

logger = logging.getLogger(__name__)

# Models that accept the server-side refusal fallback (beta) in "default" mode.
_FALLBACK_MODELS = {
    "claude-fable-5-2",
    "claude-fable-5-1",
    "claude-opus-5-5",
    "claude-opus-5",
    "claude-sonnet-5-5",
}
_FALLBACK_BETA = "server-side-fallback-2026-07-01"


class LLMNotConfiguredError(Exception):
    """No API key is configured, so Ask is unavailable."""


class LLMError(Exception):
    """A provider failure with a user-facing message and the HTTP status our API should return."""

    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def is_configured(settings: Settings) -> bool:
    return bool(settings.llm_api_key and settings.llm_api_key.get_secret_value().strip())


def _make_client(settings: Settings) -> anthropic.Anthropic:
    if not is_configured(settings):
        raise LLMNotConfiguredError
    return anthropic.Anthropic(
        api_key=settings.llm_api_key.get_secret_value().strip(),  # type: ignore[union-attr]
        timeout=settings.llm_timeout_seconds,
        max_retries=1,  # bounds total wait at about 2x the timeout
    )


def complete_json(settings: Settings, system: str, user: str, schema: dict) -> str:
    """Send one request constrained to `schema`; return the JSON text. Raises LLMError on any failure."""
    client = _make_client(settings)
    params: dict = {
        "model": settings.llm_model,
        "max_tokens": settings.llm_max_output_tokens,
        "system": system,
        "messages": [{"role": "user", "content": user}],
        "output_config": {"effort": settings.llm_effort, "format": {"type": "json_schema", "schema": schema}},
    }
    use_fallback = settings.llm_refusal_fallback and settings.llm_model in _FALLBACK_MODELS
    try:
        if use_fallback:
            response = client.beta.messages.create(**params, betas=[_FALLBACK_BETA], fallbacks="default")
        else:
            response = client.messages.create(**params)
    except anthropic.AuthenticationError as exc:
        raise LLMError(502, "The LLM provider rejected the API key. Check LLM_API_KEY.") from exc
    except anthropic.PermissionDeniedError as exc:
        raise LLMError(502, "The API key isn't allowed to use this model. Check LLM_MODEL.") from exc
    except anthropic.NotFoundError as exc:
        raise LLMError(502, f"The model {settings.llm_model!r} was not found. Check LLM_MODEL.") from exc
    except anthropic.RateLimitError as exc:
        raise LLMError(503, "The LLM provider is rate limiting requests. Try again in a minute.") from exc
    except anthropic.BadRequestError as exc:
        logger.warning("LLM rejected the request (request id %s): %s", exc.request_id, exc.message)
        raise LLMError(502, "The LLM provider rejected the request.") from exc
    except anthropic.APIStatusError as exc:
        logger.warning("LLM provider error %s (request id %s)", exc.status_code, exc.request_id)
        raise LLMError(502, f"The LLM provider is unavailable right now ({exc.status_code}).") from exc
    except anthropic.APITimeoutError as exc:
        raise LLMError(504, "The LLM provider took too long to respond. Try again.") from exc
    except anthropic.APIConnectionError as exc:
        raise LLMError(502, "Could not reach the LLM provider.") from exc

    if response.stop_reason == "refusal":
        raise LLMError(502, "The model declined to answer this question.")
    if response.stop_reason == "max_tokens":
        raise LLMError(502, "The model's answer was cut off. Try a narrower question.")
    text = "".join(block.text for block in response.content if block.type == "text")
    if not text.strip():
        raise LLMError(502, "The model returned an empty answer.")
    return text
