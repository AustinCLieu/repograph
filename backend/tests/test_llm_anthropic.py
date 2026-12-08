"""The optional Anthropic provider (LLM_PROVIDER=anthropic) against a fake SDK client: request shape, error
mapping, response checks. Calls go through app.llm.client so provider selection is exercised too."""

import logging
from types import SimpleNamespace

import anthropic
import httpx2
import pytest
from pydantic import SecretStr

import app.llm.providers.anthropic_provider as provider_module
from app.config import Settings
from app.llm.client import LLMError, LLMNotConfiguredError, complete_json

SCHEMA = {"type": "object", "properties": {}, "required": [], "additionalProperties": False}
REQUEST = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


def _settings(**overrides) -> Settings:
    values = {"llm_provider": "anthropic", "anthropic_api_key": SecretStr("sk-test-secret"), **overrides}
    return Settings(_env_file=None, **values)


def _response(text='{"ok": true}', stop_reason="end_turn", extra_blocks=()):
    blocks = (
        [*extra_blocks, SimpleNamespace(type="text", text=text)] if text is not None else list(extra_blocks)
    )
    return SimpleNamespace(stop_reason=stop_reason, content=blocks)


class FakeAnthropic:
    """Records constructor args and create() calls; returns `result` or raises it."""

    instances: list["FakeAnthropic"] = []
    result: object = None

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.calls: list[tuple[str, dict]] = []
        FakeAnthropic.instances.append(self)
        self.messages = SimpleNamespace(create=lambda **p: self._create("messages", p))
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=lambda **p: self._create("beta", p)))

    def _create(self, endpoint: str, params: dict):
        self.calls.append((endpoint, params))
        if isinstance(FakeAnthropic.result, Exception):
            raise FakeAnthropic.result
        return FakeAnthropic.result


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> type[FakeAnthropic]:
    FakeAnthropic.instances = []
    FakeAnthropic.result = _response()
    monkeypatch.setattr(provider_module.anthropic, "Anthropic", FakeAnthropic)
    return FakeAnthropic


def test_request_shape_with_refusal_fallback(fake: type[FakeAnthropic]) -> None:
    assert complete_json(_settings(), "SYSTEM", "USER", SCHEMA) == '{"ok": true}'
    inst = fake.instances[0]
    assert inst.kwargs == {"api_key": "sk-test-secret", "timeout": 45.0, "max_retries": 1}
    endpoint, params = inst.calls[0]
    assert endpoint == "beta"
    assert params == {
        "model": "claude-opus-5-5",
        "max_tokens": 8000,
        "system": "SYSTEM",
        "messages": [{"role": "user", "content": "USER"}],
        "output_config": {"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
        "betas": ["server-side-fallback-2026-07-01"],
        "fallbacks": "default",
    }


@pytest.mark.parametrize(
    "overrides",
    [{"anthropic_refusal_fallback": False}, {"anthropic_model": "claude-haiku-5-5"}],
)
def test_plain_endpoint_when_fallback_disabled_or_unsupported(fake: type[FakeAnthropic], overrides) -> None:
    complete_json(_settings(**overrides), "S", "U", SCHEMA)
    endpoint, params = fake.instances[0].calls[0]
    assert endpoint == "messages"
    assert "fallbacks" not in params and "betas" not in params


def test_ignores_non_text_blocks(fake: type[FakeAnthropic]) -> None:
    fake.result = _response(
        '{"a": 1}',
        extra_blocks=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="fallback")],
    )
    assert complete_json(_settings(), "S", "U", SCHEMA) == '{"a": 1}'


@pytest.mark.parametrize("key", [None, SecretStr(""), SecretStr("  ")])
def test_missing_key_raises_not_configured(fake: type[FakeAnthropic], key) -> None:
    with pytest.raises(LLMNotConfiguredError, match="ANTHROPIC_API_KEY"):
        complete_json(_settings(anthropic_api_key=key, gemini_api_key=SecretStr("other")), "S", "U", SCHEMA)
    assert fake.instances == []


def _status_error(cls, status: int):
    return cls("boom", response=httpx2.Response(status, request=REQUEST), body=None)


@pytest.mark.parametrize(
    ("error", "status", "fragment"),
    [
        (_status_error(anthropic.AuthenticationError, 401), 502, "rejected the API key"),
        (_status_error(anthropic.PermissionDeniedError, 403), 502, "isn't allowed"),
        (_status_error(anthropic.NotFoundError, 404), 502, "was not found"),
        (_status_error(anthropic.RateLimitError, 429), 503, "rate limiting"),
        (_status_error(anthropic.BadRequestError, 400), 502, "rejected the request"),
        (_status_error(anthropic.InternalServerError, 500), 502, "unavailable right now (500)"),
        (_status_error(anthropic.APIStatusError, 529), 502, "unavailable right now (529)"),
        (anthropic.APITimeoutError(request=REQUEST), 504, "took too long"),
        (anthropic.APIConnectionError(request=REQUEST), 502, "Could not reach"),
    ],
)
def test_provider_errors_are_mapped(fake: type[FakeAnthropic], error, status: int, fragment: str) -> None:
    fake.result = error
    with pytest.raises(LLMError) as info:
        complete_json(_settings(), "S", "U", SCHEMA)
    assert info.value.status_code == status
    assert fragment in info.value.message


@pytest.mark.parametrize(
    ("response", "fragment"),
    [
        (_response(stop_reason="refusal"), "declined"),
        (_response(stop_reason="max_tokens"), "cut off"),
        (_response(text="   "), "empty"),
        (_response(text=None), "empty"),
    ],
)
def test_bad_responses_are_errors(fake: type[FakeAnthropic], response, fragment: str) -> None:
    fake.result = response
    with pytest.raises(LLMError) as info:
        complete_json(_settings(), "S", "U", SCHEMA)
    assert info.value.status_code == 502 and fragment in info.value.message


def test_api_key_never_appears_in_logs_or_repr(
    fake: type[FakeAnthropic], caplog: pytest.LogCaptureFixture
) -> None:
    settings = _settings()
    fake.result = _status_error(anthropic.BadRequestError, 400)
    with caplog.at_level(logging.DEBUG), pytest.raises(LLMError):
        complete_json(settings, "S", "U", SCHEMA)
    assert "sk-test-secret" not in caplog.text
    assert "sk-test-secret" not in repr(settings)
