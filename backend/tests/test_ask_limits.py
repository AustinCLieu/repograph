"""Ask usage protection: per-client rate limits, the server-wide daily cap, the concurrency cap, and Redis
outages (fail closed). Uses fakeredis; the LLM is always mocked."""

import json
import logging
import threading

import fakeredis
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

import app.llm.ask as ask_module
from app.config import Settings, get_settings
from app.llm.client import LLMError
from app.llm.limits import AskLimiter, AskLimiterUnavailable, AskLimitExceeded, client_key

DAY = 86_400
T0 = 1_800_000_000.0  # a fixed instant: 2027-01-15T08:00:00Z, 0 s into its minute
REPLY = json.dumps({"answer": "It runs [S1].", "cited_sources": ["S1"], "answerable": True})


class Clock:
    def __init__(self, now: float = T0):
        self.now = now

    def __call__(self) -> float:
        return self.now


def _settings(**overrides) -> Settings:
    values = {
        "ask_rate_limit_per_minute": 3,
        "ask_rate_limit_per_day": 10,
        "ask_global_limit_per_day": 100,
        "ask_max_concurrent": 2,
        **overrides,
    }
    return Settings(_env_file=None, **values)


def _limiter(redis=None, clock=None, **overrides) -> AskLimiter:
    return AskLimiter(redis or fakeredis.FakeRedis(), _settings(**overrides), clock or Clock())


def _down_redis() -> fakeredis.FakeRedis:
    server = fakeredis.FakeServer()
    server.connected = False  # every command raises redis.ConnectionError
    return fakeredis.FakeRedis(server=server)


# --- Rate limits ---------------------------------------------------------------------------------------


def test_per_minute_limit_with_retry_after_and_reset() -> None:
    clock = Clock(T0 + 20)
    limiter = _limiter(clock=clock)
    for _ in range(3):
        limiter.check_rate("alice")
    with pytest.raises(AskLimitExceeded) as info:
        limiter.check_rate("alice")
    assert info.value.status_code == 429
    assert info.value.retry_after == 40  # until the next minute starts
    assert "3 per minute" in info.value.message and "40 seconds" in info.value.message

    clock.now = T0 + 60  # next minute
    limiter.check_rate("alice")


def test_clients_are_limited_independently() -> None:
    limiter = _limiter()
    for _ in range(3):
        limiter.check_rate("alice")
    with pytest.raises(AskLimitExceeded):
        limiter.check_rate("alice")
    limiter.check_rate("bob")


def test_daily_limit_and_minute_rejections_do_not_count_toward_it() -> None:
    clock = Clock()
    limiter = _limiter(clock=clock, ask_rate_limit_per_minute=2, ask_rate_limit_per_day=3)
    # Minute 0: 2 accepted, 8 rejected by the minute limit. Rejections must not use the daily allowance.
    accepted = 0
    for _ in range(10):
        try:
            limiter.check_rate("alice")
            accepted += 1
        except AskLimitExceeded as exc:
            assert "per minute" in exc.message
    assert accepted == 2

    clock.now += 60
    limiter.check_rate("alice")  # 3rd of 3 for the day
    with pytest.raises(AskLimitExceeded) as info:
        limiter.check_rate("alice")
    assert info.value.status_code == 429 and "daily limit of 3" in info.value.message
    assert info.value.retry_after == DAY - 60 - (T0 % DAY)

    clock.now = (T0 // DAY + 1) * DAY  # next UTC day
    limiter.check_rate("alice")


def test_server_wide_daily_cap_does_not_charge_the_rejected_client() -> None:
    redis = fakeredis.FakeRedis()
    limiter = _limiter(redis, ask_global_limit_per_day=3)
    limiter.check_rate("alice")
    limiter.check_rate("alice")
    limiter.check_rate("bob")
    with pytest.raises(AskLimitExceeded) as info:
        limiter.check_rate("carol")
    assert info.value.status_code == 429 and "server's daily question limit" in info.value.message
    day = int(T0 // DAY)
    assert int(redis.get(f"repograph:ask:rate:carol:d:{day}")) == 0


def test_counters_expire() -> None:
    redis = fakeredis.FakeRedis()
    _limiter(redis).check_rate("alice")
    ttls = {key.decode(): redis.ttl(key) for key in redis.keys("repograph:ask:*")}
    assert ttls and all(0 < ttl <= 2 * DAY for ttl in ttls.values()), ttls


def test_client_key_is_stable_and_does_not_store_the_address() -> None:
    assert client_key("203.0.113.7") == client_key("203.0.113.7")
    assert client_key("203.0.113.7") != client_key("203.0.113.8")
    assert "203.0.113.7" not in client_key("203.0.113.7")
    assert client_key(None) == client_key("unknown")


@pytest.mark.parametrize(
    "field",
    ["ask_rate_limit_per_minute", "ask_rate_limit_per_day", "ask_global_limit_per_day", "ask_max_concurrent"],
)
def test_limits_cannot_be_disabled(field: str) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{field: 0})


# --- Concurrency ---------------------------------------------------------------------------------------


def test_concurrency_cap_and_release() -> None:
    redis = fakeredis.FakeRedis()
    limiter = _limiter(redis)
    with limiter.slot(), limiter.slot():
        with pytest.raises(AskLimitExceeded) as info, limiter.slot():
            pass
        assert info.value.status_code == 503 and info.value.retry_after == 5
        assert redis.zcard("repograph:ask:inflight") == 2  # the rejected request didn't keep a slot
    assert redis.zcard("repograph:ask:inflight") == 0
    with limiter.slot():
        pass


def test_concurrency_cap_holds_when_requests_have_identical_timestamps() -> None:
    """Regression: admission by ZRANK tie-broke equal timestamps on the random token and could admit a new
    request past the cap. Every attempt here shares one timestamp; exactly `ask_max_concurrent` may enter."""
    from contextlib import ExitStack

    redis = fakeredis.FakeRedis()
    limiter = _limiter(redis, ask_max_concurrent=3)
    admitted = 0
    with ExitStack() as held:
        for _ in range(30):
            try:
                held.enter_context(limiter.slot())
                admitted += 1
            except AskLimitExceeded:
                pass
        assert admitted == 3
        assert redis.zcard("repograph:ask:inflight") == 3


def test_slot_is_released_when_the_request_fails() -> None:
    redis = fakeredis.FakeRedis()
    limiter = _limiter(redis)
    with pytest.raises(LLMError), limiter.slot():
        raise LLMError(502, "boom")
    assert redis.zcard("repograph:ask:inflight") == 0


def test_slots_left_by_a_crashed_process_expire() -> None:
    redis = fakeredis.FakeRedis()
    clock = Clock()
    limiter = _limiter(redis, clock)
    redis.zadd("repograph:ask:inflight", {"dead-1": T0 - 1000, "dead-2": T0 - 1000})
    # Still within the slot TTL: they count.
    with pytest.raises(AskLimitExceeded), _limiter(redis, Clock(T0 - 1000 + 10)).slot():
        pass
    with limiter.slot():  # past the TTL: reclaimed
        assert redis.zcard("repograph:ask:inflight") == 1


# --- Redis unavailable: fail closed -------------------------------------------------------------------


def test_redis_down_refuses_rate_check_and_slot() -> None:
    limiter = _limiter(_down_redis())
    with pytest.raises(AskLimiterUnavailable):
        limiter.check_rate("alice")
    with pytest.raises(AskLimiterUnavailable), limiter.slot():
        pytest.fail("the block must not run without a slot")


def test_redis_lost_mid_request_does_not_fail_the_answer(caplog: pytest.LogCaptureFixture) -> None:
    server = fakeredis.FakeServer()
    limiter = _limiter(fakeredis.FakeRedis(server=server))
    with caplog.at_level(logging.WARNING), limiter.slot():
        server.connected = False
    assert "couldn't release a slot" in caplog.text


def test_unreachable_real_redis_fails_fast() -> None:
    """A real client pointed at a closed port raises promptly (no hang), and is reported as unavailable."""
    import redis

    client = redis.Redis(host="127.0.0.1", port=1, socket_connect_timeout=0.5, socket_timeout=0.5)
    with pytest.raises(AskLimiterUnavailable):
        _limiter(client).check_rate("alice")


# --- Endpoint ------------------------------------------------------------------------------------------


@pytest.fixture
def repo_id(client: TestClient, github: dict[str, int]) -> int:
    return client.post("/api/repositories", json={"github_url": "https://github.com/acme/sample"}).json()[
        "id"
    ]


@pytest.fixture
def llm(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    monkeypatch.setattr(get_settings(), "gemini_api_key", SecretStr("test-key"))
    calls: list[str] = []

    def fake(settings, system, user, schema):
        calls.append(user)
        return REPLY

    monkeypatch.setattr(ask_module.llm_client, "complete_json", fake)
    return calls


def _ask(client: TestClient, repo_id: int):
    return client.post(f"/api/repositories/{repo_id}/ask", json={"question": "What does Engine.run do?"})


def test_endpoint_returns_429_with_retry_after_and_stops_calling_the_llm(
    client: TestClient, repo_id: int, llm: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "ask_rate_limit_per_minute", 2)
    assert [_ask(client, repo_id).status_code for _ in range(2)] == [200, 200]
    resp = _ask(client, repo_id)
    assert resp.status_code == 429
    assert "2 per minute" in resp.json()["detail"]
    assert 1 <= int(resp.headers["Retry-After"]) <= 60
    assert len(llm) == 2


def test_endpoint_does_not_count_usage_when_ask_is_not_configured(
    client: TestClient, repo_id: int, fake_redis: fakeredis.FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "gemini_api_key", None)
    assert _ask(client, repo_id).status_code == 503
    assert fake_redis.keys("repograph:ask:*") == []


def test_endpoint_does_not_count_usage_for_invalid_requests(
    client: TestClient, repo_id: int, llm: list[str], fake_redis: fakeredis.FakeRedis
) -> None:
    assert client.post(f"/api/repositories/{repo_id}/ask", json={"question": ""}).status_code == 422
    assert client.post("/api/repositories/999/ask", json={"question": "What is this?"}).status_code == 404
    assert fake_redis.keys("repograph:ask:*") == []


def test_endpoint_fails_closed_when_redis_is_down(
    client: TestClient, repo_id: int, llm: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.api.repositories as api_module
    from app.main import app

    monkeypatch.setitem(
        app.dependency_overrides,
        api_module.get_ask_limiter,
        lambda: AskLimiter(_down_redis(), get_settings()),
    )
    resp = _ask(client, repo_id)
    assert resp.status_code == 503
    assert "can't reach Redis" in resp.json()["detail"]
    assert llm == []


def test_endpoint_releases_the_slot_after_a_provider_error(
    client: TestClient, repo_id: int, fake_redis: fakeredis.FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "gemini_api_key", SecretStr("test-key"))

    def failing(*args):
        raise LLMError(503, "Gemini is rate limiting requests.")

    monkeypatch.setattr(ask_module.llm_client, "complete_json", failing)
    assert _ask(client, repo_id).status_code == 503
    assert fake_redis.zcard("repograph:ask:inflight") == 0


def test_endpoint_caps_simultaneous_llm_requests(
    client: TestClient, repo_id: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two requests hold the LLM; two more arriving meanwhile get 503 'busy' without reaching the LLM."""
    settings = get_settings()
    monkeypatch.setattr(settings, "gemini_api_key", SecretStr("test-key"))
    monkeypatch.setattr(settings, "ask_max_concurrent", 2)
    in_flight = threading.Semaphore(0)
    release = threading.Event()
    calls: list[int] = []

    def slow(*args):
        calls.append(1)
        in_flight.release()
        assert release.wait(timeout=10), "test timed out"
        return REPLY

    monkeypatch.setattr(ask_module.llm_client, "complete_json", slow)
    results: dict[str, list[int]] = {"first": [], "late": []}

    def run(bucket: str) -> None:
        results[bucket].append(_ask(client, repo_id).status_code)

    first = [threading.Thread(target=run, args=("first",)) for _ in range(2)]
    for t in first:
        t.start()
    for _ in range(2):
        assert in_flight.acquire(timeout=10), "LLM calls didn't start"

    late = [threading.Thread(target=run, args=("late",)) for _ in range(2)]
    for t in late:
        t.start()
    for t in late:
        t.join(timeout=10)
    assert results["late"] == [503, 503]

    release.set()
    for t in first:
        t.join(timeout=10)
    assert results["first"] == [200, 200]
    assert len(calls) == 2
    assert _ask(client, repo_id).status_code == 200  # slots are free again


def test_endpoint_fails_closed_when_redis_url_is_not_redis(
    client: TestClient, repo_id: int, llm: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: REDIS_URL=memory:// (the Redis-less smoke mode) made the limiter dependency raise
    ValueError -> bare 500. It must be a clear 503, and the LLM must not be called."""
    import app.api.repositories as api_module
    from app.main import app

    monkeypatch.delitem(app.dependency_overrides, api_module.get_ask_limiter)  # use the real dependency
    monkeypatch.setattr(get_settings(), "redis_url", "memory://")
    resp = _ask(client, repo_id)
    assert resp.status_code == 503
    assert "REDIS_URL" in resp.json()["detail"]
    assert llm == []
