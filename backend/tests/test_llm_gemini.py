"""The Gemini provider (default) against a fake google-genai client. Responses and errors use the SDK's own
types, so field names and enums match the real SDK. Calls go through app.llm.client like production does."""

import json
import logging
from types import SimpleNamespace

import httpx
import httpx2
import pytest
from fastapi.testclient import TestClient
from google.genai import errors, types
from pydantic import SecretStr

import app.llm.providers.gemini_provider as provider_module
from app.config import Settings, get_settings
from app.llm.client import LLMError, LLMNotConfiguredError, complete_json
from app.llm.prompt import RESPONSE_SCHEMA

SCHEMA = {
    "type": "object",
    "properties": {"items": {"type": "array", "items": {"type": "object", "additionalProperties": False}}},
    "required": ["items"],
    "additionalProperties": False,
}
KEY = "AIza-test-secret"


def _settings(**overrides) -> Settings:
    values = {"llm_provider": "gemini", "gemini_api_key": SecretStr(KEY), **overrides}
    return Settings(_env_file=None, **values)


def _response(
    text: str | None = '{"ok": true}',
    finish: str | None = "STOP",
    parts: list[types.Part] | None = None,
    block_reason: str | None = None,
    no_candidates: bool = False,
) -> types.GenerateContentResponse:
    if parts is None:
        parts = [types.Part(text=text)] if text is not None else []
    candidates = (
        []
        if no_candidates
        else [types.Candidate(content=types.Content(role="model", parts=parts), finish_reason=finish)]
    )
    feedback = (
        types.GenerateContentResponsePromptFeedback(block_reason=block_reason) if block_reason else None
    )
    return types.GenerateContentResponse(candidates=candidates, prompt_feedback=feedback)


class FakeGenaiClient:
    """Stands in for genai.Client: records constructor args and generate_content calls."""

    instances: list["FakeGenaiClient"] = []
    result: object = None

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.calls: list[dict] = []
        self.closed = False
        FakeGenaiClient.instances.append(self)
        self.models = SimpleNamespace(generate_content=self._generate_content)

    def __enter__(self) -> "FakeGenaiClient":
        return self

    def __exit__(self, *exc) -> None:
        self.closed = True

    def _generate_content(self, **kwargs):
        self.calls.append(kwargs)
        if isinstance(FakeGenaiClient.result, BaseException):
            raise FakeGenaiClient.result
        return FakeGenaiClient.result


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> type[FakeGenaiClient]:
    FakeGenaiClient.instances = []
    FakeGenaiClient.result = _response()
    monkeypatch.setattr(provider_module.genai, "Client", FakeGenaiClient)
    return FakeGenaiClient


def test_request_shape(fake: type[FakeGenaiClient]) -> None:
    assert complete_json(_settings(), "SYSTEM", "USER", SCHEMA) == '{"ok": true}'
    inst = fake.instances[0]
    assert inst.kwargs["api_key"] == KEY
    assert inst.kwargs["vertexai"] is False
    http = inst.kwargs["http_options"]
    assert http.timeout == 45_000  # milliseconds
    assert http.retry_options.attempts == 2  # one retry
    assert 429 not in http.retry_options.http_status_codes  # don't burn free-tier quota on retries
    assert inst.closed

    call = inst.calls[0]
    assert call["model"] == "gemini-3.5-flash-lite"
    assert call["contents"] == "USER"
    config: types.GenerateContentConfig = call["config"]
    assert config.system_instruction == "SYSTEM"
    assert config.max_output_tokens == 8000
    assert config.response_mime_type == "application/json"
    assert config.response_json_schema == {
        "type": "object",
        "properties": {"items": {"type": "array", "items": {"type": "object"}}},
        "required": ["items"],
    }
    assert SCHEMA["additionalProperties"] is False  # the shared schema is not mutated


def test_model_timeout_and_output_cap_are_configurable(fake: type[FakeGenaiClient]) -> None:
    settings = _settings(
        gemini_model="gemini-3.8-flash", llm_timeout_seconds=12.5, llm_max_output_tokens=2000
    )
    complete_json(settings, "S", "U", SCHEMA)
    assert fake.instances[0].kwargs["http_options"].timeout == 12_500
    assert fake.instances[0].calls[0]["model"] == "gemini-3.8-flash"
    assert fake.instances[0].calls[0]["config"].max_output_tokens == 2000


def test_joins_text_parts_and_skips_thoughts(fake: type[FakeGenaiClient]) -> None:
    fake.result = _response(
        parts=[
            types.Part(text="thinking about it...", thought=True),
            types.Part(text='{"a": '),
            types.Part(text="1}"),
        ]
    )
    assert complete_json(_settings(), "S", "U", SCHEMA) == '{"a": 1}'


@pytest.mark.parametrize("key", [None, SecretStr(""), SecretStr("  ")])
def test_missing_key_raises_not_configured(fake: type[FakeGenaiClient], key) -> None:
    # An Anthropic key doesn't configure the Gemini provider.
    settings = _settings(gemini_api_key=key, anthropic_api_key=SecretStr("sk-other"))
    with pytest.raises(LLMNotConfiguredError, match="Set GEMINI_API_KEY"):
        complete_json(settings, "S", "U", SCHEMA)
    assert fake.instances == []


def _api_error(code: int, status: str, message: str = "boom") -> errors.APIError:
    body = {"error": {"code": code, "message": message, "status": status}}
    return errors.ClientError(code, body) if code < 500 else errors.ServerError(code, body)


@pytest.mark.parametrize(
    ("error", "status", "fragment"),
    [
        (
            _api_error(400, "INVALID_ARGUMENT", "API key not valid. Please pass a valid API key."),
            502,
            "rejected the API key",
        ),
        (_api_error(401, "UNAUTHENTICATED"), 502, "rejected the API key"),
        (_api_error(403, "PERMISSION_DENIED"), 502, "isn't allowed"),
        (_api_error(404, "NOT_FOUND"), 502, "'gemini-3.5-flash-lite' was not found"),
        (_api_error(429, "RESOURCE_EXHAUSTED"), 503, "free-tier quotas"),
        (
            _api_error(400, "FAILED_PRECONDITION", "Gemini API free tier is not available in your country."),
            502,
            "free tier isn't available",
        ),
        (_api_error(400, "INVALID_ARGUMENT", "Invalid JSON payload"), 502, "rejected the request"),
        (_api_error(500, "INTERNAL"), 502, "unavailable right now (500)"),
        (_api_error(503, "UNAVAILABLE"), 502, "unavailable right now (503)"),
        (_api_error(504, "DEADLINE_EXCEEDED"), 504, "took too long"),
        (httpx.ReadTimeout("timed out"), 504, "took too long"),
        (httpx2.ReadTimeout("timed out"), 504, "took too long"),
        (httpx.ConnectError("refused"), 502, "Could not reach"),
        (httpx2.ConnectError("refused"), 502, "Could not reach"),
    ],
)
def test_provider_errors_are_mapped(fake: type[FakeGenaiClient], error, status: int, fragment: str) -> None:
    fake.result = error
    with pytest.raises(LLMError) as info:
        complete_json(_settings(), "S", "U", SCHEMA)
    assert info.value.status_code == status
    assert fragment in info.value.message


@pytest.mark.parametrize(
    ("response", "fragment"),
    [
        (_response(block_reason="SAFETY", no_candidates=True), "declined"),
        (_response(block_reason="PROHIBITED_CONTENT", no_candidates=True), "declined"),
        (_response(finish="SAFETY", text=None), "declined"),
        (_response(finish="RECITATION"), "declined"),
        (_response(finish="PROHIBITED_CONTENT", text=None), "declined"),
        (_response(finish="MAX_TOKENS", text='{"answer": "trunc'), "cut off"),
        (_response(finish="MALFORMED_RESPONSE"), "unusable"),
        (_response(finish="OTHER"), "unusable"),
        (_response(no_candidates=True), "empty"),
        (_response(text="   "), "empty"),
        (_response(text=None), "empty"),
        (_response(parts=[types.Part(text="only a thought", thought=True)]), "empty"),
    ],
)
def test_bad_responses_are_errors(fake: type[FakeGenaiClient], response, fragment: str) -> None:
    fake.result = response
    with pytest.raises(LLMError) as info:
        complete_json(_settings(), "S", "U", SCHEMA)
    assert info.value.status_code == 502 and fragment in info.value.message


def test_api_key_never_appears_in_logs_or_repr(
    fake: type[FakeGenaiClient], caplog: pytest.LogCaptureFixture
) -> None:
    settings = _settings()
    fake.result = _api_error(400, "INVALID_ARGUMENT", "Invalid JSON payload")
    with caplog.at_level(logging.DEBUG), pytest.raises(LLMError):
        complete_json(settings, "S", "U", SCHEMA)
    fake.result = _response(finish="SAFETY", text=None)
    with caplog.at_level(logging.DEBUG), pytest.raises(LLMError):
        complete_json(settings, "S", "U", SCHEMA)
    assert KEY not in caplog.text
    assert KEY not in repr(settings)


def test_ask_end_to_end_through_the_gemini_provider(
    client: TestClient, github: dict[str, int], fake: type[FakeGenaiClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """/ask with only the SDK faked: retrieval, the real provider code, and citation validation together."""
    monkeypatch.setattr(get_settings(), "gemini_api_key", SecretStr(KEY))
    repo_id = client.post("/api/repositories", json={"github_url": "https://github.com/acme/sample"}).json()[
        "id"
    ]
    fake.result = _response(
        json.dumps(
            {
                "answer": "`Engine.run` calls `utils.helper` [S1]. It also reads `secrets.py` [S42].",
                "cited_sources": ["S1", "S42"],
                "answerable": True,
            }
        )
    )

    resp = client.post(f"/api/repositories/{repo_id}/ask", json={"question": "What does Engine.run do?"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["answer"] == "`Engine.run` calls `utils.helper` [S1]. It also reads `secrets.py`."
    assert body["model"] == "gemini-3.5-flash-lite"
    cited = [s for s in body["sources"] if s["cited"]]
    assert [(s["id"], s["path"]) for s in cited] == [("S1", "src/sample/core.py")]
    assert cited[0]["url"].endswith("/src/sample/core.py#L22-L24")

    call = fake.instances[0].calls[0]
    assert "<question>" in call["contents"] and 'path="src/sample/core.py"' in call["contents"]
    assert call["config"].response_json_schema["required"] == RESPONSE_SCHEMA["required"]

    # Provider failures reach the client as clean errors, not 500s.
    fake.result = _api_error(429, "RESOURCE_EXHAUSTED")
    resp = client.post(f"/api/repositories/{repo_id}/ask", json={"question": "What does Engine.run do?"})
    assert resp.status_code == 503
    assert "free-tier quotas" in resp.json()["detail"]
