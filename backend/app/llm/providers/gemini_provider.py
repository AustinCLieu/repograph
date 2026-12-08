"""Google Gemini provider (default; LLM_PROVIDER=gemini) via the official google-genai SDK. One
generate_content request with JSON output constrained to the response schema; SDK errors, safety blocks,
truncation, and empty output are mapped to user-facing messages."""

import copy
import logging

from google import genai
from google.genai import errors, types

from app.config import Settings
from app.llm.errors import LLMError

try:  # The SDK uses httpx or httpx2 for transport; catch timeouts/connect errors from whichever is present.
    import httpx2
except ImportError:  # pragma: no cover
    httpx2 = None  # type: ignore[assignment]
import httpx

logger = logging.getLogger(__name__)

_TIMEOUT_ERRORS: tuple[type[BaseException], ...] = (httpx.TimeoutException,) + (
    (httpx2.TimeoutException,) if httpx2 else ()
)
_CONNECT_ERRORS: tuple[type[BaseException], ...] = (httpx.TransportError,) + (
    (httpx2.TransportError,) if httpx2 else ()
)
# Retry once on transient server errors. 429 is not retried: free-tier quotas are per minute/day, so an
# immediate retry would only spend more quota.
_RETRY = types.HttpRetryOptions(attempts=2, http_status_codes=[408, 500, 502, 503, 504])

_BLOCKED_FINISH = {
    types.FinishReason.SAFETY,
    types.FinishReason.PROHIBITED_CONTENT,
    types.FinishReason.BLOCKLIST,
    types.FinishReason.SPII,
    types.FinishReason.RECITATION,
    types.FinishReason.LANGUAGE,
}
_OK_FINISH = {None, types.FinishReason.STOP, types.FinishReason.FINISH_REASON_UNSPECIFIED}


def _gemini_schema(schema: dict) -> dict:
    """Copy of the JSON Schema without `additionalProperties`, which Gemini's structured output may reject.
    Extra keys are harmless: ask.py validates the answer with a strict model anyway."""
    cleaned = copy.deepcopy(schema)

    def strip(node: object) -> None:
        if isinstance(node, dict):
            node.pop("additionalProperties", None)
            for value in node.values():
                strip(value)
        elif isinstance(node, list):
            for value in node:
                strip(value)

    strip(cleaned)
    return cleaned


def _map_api_error(exc: errors.APIError, model: str) -> LLMError:
    code, status, message = exc.code, (exc.status or ""), (exc.message or "")
    logger.warning("Gemini API error %s %s", code, status)  # never log request content or the key
    if code == 401 or (code == 400 and "api key" in message.lower()):
        return LLMError(502, "Gemini rejected the API key. Check GEMINI_API_KEY.")
    if code == 403:
        return LLMError(
            502, "The Gemini API key isn't allowed to use this model or project. Check GEMINI_API_KEY."
        )
    if code == 404:
        return LLMError(502, f"The Gemini model {model!r} was not found. Check GEMINI_MODEL.")
    if code == 429:
        return LLMError(
            503,
            "Gemini is rate limiting requests (free-tier quotas are per minute and per day). "
            "Try again later.",
        )
    if code == 400 and status == "FAILED_PRECONDITION":
        return LLMError(
            502,
            "Gemini can't serve this request for this project "
            "(e.g. the free tier isn't available in your region).",
        )
    if code == 504 or status == "DEADLINE_EXCEEDED":
        return LLMError(504, "The LLM provider took too long to respond. Try again.")
    if 400 <= code < 500:
        return LLMError(502, "The LLM provider rejected the request.")
    return LLMError(502, f"The LLM provider is unavailable right now ({code}).")


def complete_json(settings: Settings, api_key: str, system: str, user: str, schema: dict) -> str:
    model = settings.gemini_model
    config = types.GenerateContentConfig(
        system_instruction=system,
        max_output_tokens=settings.llm_max_output_tokens,  # includes thinking tokens
        response_mime_type="application/json",
        response_json_schema=_gemini_schema(schema),
    )
    http_options = types.HttpOptions(timeout=int(settings.llm_timeout_seconds * 1000), retry_options=_RETRY)
    try:
        with genai.Client(api_key=api_key, vertexai=False, http_options=http_options) as client:
            response = client.models.generate_content(model=model, contents=user, config=config)
    except errors.APIError as exc:
        raise _map_api_error(exc, model) from exc
    except _TIMEOUT_ERRORS as exc:
        raise LLMError(504, "The LLM provider took too long to respond. Try again.") from exc
    except _CONNECT_ERRORS as exc:
        raise LLMError(502, "Could not reach the LLM provider.") from exc

    feedback = response.prompt_feedback
    if feedback is not None and feedback.block_reason is not None:
        logger.warning("Gemini blocked the prompt: %s", feedback.block_reason)
        raise LLMError(502, "The model declined to answer this question.")
    candidates = response.candidates or []
    if not candidates:
        raise LLMError(502, "The model returned an empty answer.")
    candidate = candidates[0]
    finish = candidate.finish_reason
    if finish == types.FinishReason.MAX_TOKENS:
        raise LLMError(502, "The model's answer was cut off. Try a narrower question.")
    if finish in _BLOCKED_FINISH:
        logger.warning("Gemini stopped generation: %s", finish)
        raise LLMError(502, "The model declined to answer this question.")
    if finish not in _OK_FINISH:
        logger.warning("Gemini finished abnormally: %s", finish)
        raise LLMError(502, "The model returned an unusable answer. Try again.")

    parts = candidate.content.parts if candidate.content and candidate.content.parts else []
    text = "".join(p.text for p in parts if isinstance(p.text, str) and not p.thought)
    if not text.strip():
        raise LLMError(502, "The model returned an empty answer.")
    return text
