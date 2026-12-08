"""GET /api/repositories/{id}/search over the fixture repo (SQLite, eager Celery, mocked GitHub)."""

import pytest
from fastapi.testclient import TestClient

import app.worker.tasks as tasks_module
from app.github.client import GitHubError


@pytest.fixture
def repo_id(client: TestClient, github: dict[str, int]) -> int:
    resp = client.post("/api/repositories", json={"github_url": "https://github.com/acme/sample"})
    assert resp.json()["status"] == "ready"
    return resp.json()["id"]


def _search(client: TestClient, repo_id: int, q: str, **params) -> dict:
    resp = client.get(f"/api/repositories/{repo_id}/search", params={"q": q, **params})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _hits(body: dict) -> list[tuple[str, str, str]]:
    return [(r["kind"], r["name"], r["path"]) for r in body["results"]]


def test_finds_classes_and_functions_ranked_exact_first(client: TestClient, repo_id: int) -> None:
    body = _search(client, repo_id, "thing")
    # Case-insensitive exact matches first (class before function), then substring matches.
    assert _hits(body) == [
        ("class", "Thing", "src/sample/sub/helpers.py"),
        ("function", "thing", "src/sample/sub/helpers.py"),
        ("function", "test_thing", "tests/test_sample.py"),
    ]
    assert body["query"] == "thing"
    assert body["truncated"] is False


def test_result_points_at_its_file_node_in_the_graph(client: TestClient, repo_id: int) -> None:
    graph = client.get(f"/api/repositories/{repo_id}/graph").json()
    file_ids = {n["path"]: n["id"] for n in graph["nodes"]}
    symbol_ids = {s["name"]: s["id"] for n in graph["nodes"] for s in n["symbols"]}

    engine = _search(client, repo_id, "Engine")["results"][0]
    assert engine["kind"] == "class"
    assert engine["id"] == symbol_ids["Engine"]
    assert engine["file_node_id"] == file_ids["src/sample/core.py"]
    assert (engine["start_line"], engine["end_line"]) == (16, 28)


def test_finds_files_by_name_and_path(client: TestClient, repo_id: int) -> None:
    assert _hits(_search(client, repo_id, "helpers.py")) == [
        ("file", "helpers.py", "src/sample/sub/helpers.py")
    ]
    # A path query returns files, not every symbol defined inside them. Same rank: shorter names first.
    assert _hits(_search(client, repo_id, "sample/sub")) == [
        ("file", "helpers.py", "src/sample/sub/helpers.py"),
        ("file", "__init__.py", "src/sample/sub/__init__.py"),
    ]


def test_finds_methods_by_class_qualified_name(client: TestClient, repo_id: int) -> None:
    assert _hits(_search(client, repo_id, "Engine.ru")) == [("function", "Engine.run", "src/sample/core.py")]
    names = [r["name"] for r in _search(client, repo_id, "run")["results"]]
    assert names[0] == "Engine.run"  # exact name match beats the `run.py` file prefix match
    assert "run.py" in names


def test_like_wildcards_are_literal(client: TestClient, repo_id: int) -> None:
    # `_` must not act as a single-character wildcard, nor `%` as match-anything.
    assert [r["name"] for r in _search(client, repo_id, "_priv")["results"]] == ["_private"]
    assert _search(client, repo_id, "%")["results"] == []


def test_no_matches_and_blank_query_return_empty(client: TestClient, repo_id: int) -> None:
    assert _search(client, repo_id, "zzz-not-there")["results"] == []
    assert _search(client, repo_id, "   ") == {"query": "", "results": [], "truncated": False}


def test_limit_and_truncation(client: TestClient, repo_id: int) -> None:
    full = _search(client, repo_id, "e")
    assert len(full["results"]) > 3
    limited = _search(client, repo_id, "e", limit=3)
    assert limited["results"] == full["results"][:3]
    assert limited["truncated"] is True


def test_validation_and_errors(client: TestClient, repo_id: int, monkeypatch: pytest.MonkeyPatch) -> None:
    base = f"/api/repositories/{repo_id}/search"
    assert client.get(base).status_code == 422  # q is required
    assert client.get(base, params={"q": "x" * 201}).status_code == 422
    assert client.get(base, params={"q": "x", "limit": 0}).status_code == 422
    assert client.get("/api/repositories/999/search", params={"q": "x"}).status_code == 404

    def broken_tarball(*args, **kwargs):
        raise GitHubError(502, "Downloading the repository from GitHub failed.")

    monkeypatch.setattr(tasks_module, "download_tarball", broken_tarball)
    failed = client.post("/api/repositories", json={"github_url": "https://github.com/acme/other"}).json()
    resp = client.get(f"/api/repositories/{failed['id']}/search", params={"q": "x"})
    assert resp.status_code == 409
    assert "not ready" in resp.json()["detail"]


def test_search_is_scoped_to_one_repository(client: TestClient, repo_id: int) -> None:
    other = client.post("/api/repositories", json={"github_url": "https://github.com/acme/second"}).json()
    assert other["id"] != repo_id
    first = _search(client, repo_id, "Engine")["results"]
    second = _search(client, other["id"], "Engine")["results"]
    assert len(first) == len(second) >= 1
    assert {r["id"] for r in first}.isdisjoint({r["id"] for r in second})
