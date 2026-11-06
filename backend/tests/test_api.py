"""End-to-end API tests: SQLite DB, Celery in eager mode, GitHub mocked with a tarball of the fixture repo."""

import tarfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.api.repositories as api_module
import app.worker.tasks as tasks_module
from app.db.models import Base
from app.db.session import engine
from app.github.client import GitHubError
from app.main import app

SHA = "a" * 40


@pytest.fixture
def client() -> Iterator[TestClient]:
    Base.metadata.drop_all(engine)
    with TestClient(app) as c:
        yield c


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch, sample_repo: Path) -> dict[str, int]:
    calls = {"commit": 0, "tarball": 0}

    def fake_commit(ref):
        calls["commit"] += 1
        if ref.name == "missing":
            raise GitHubError(404, f"Repository {ref.owner}/{ref.name} was not found, or it is private.")
        return SHA

    def fake_tarball(ref, sha, dest: Path, max_bytes: int) -> None:
        calls["tarball"] += 1
        with tarfile.open(dest, "w:gz") as tar:
            tar.add(sample_repo, arcname=f"{ref.owner}-{ref.name}-{sha[:7]}")

    monkeypatch.setattr(api_module, "get_latest_commit", fake_commit)
    monkeypatch.setattr(tasks_module, "download_tarball", fake_tarball)
    return calls


def test_import_parse_and_graph(client: TestClient, github: dict[str, int]) -> None:
    resp = client.post("/api/repositories", json={"github_url": "https://github.com/Acme/Sample.git"})
    assert resp.status_code == 200, resp.text
    repo_id = resp.json()["id"]

    repo = client.get(f"/api/repositories/{repo_id}").json()
    assert repo == {
        "id": repo_id,
        "github_url": "https://github.com/acme/sample",
        "owner": "acme",
        "name": "sample",
        "commit_hash": SHA,
        "status": "ready",
        "files_parsed": 8,
        "files_total": 8,
        "error": None,
    }

    graph = client.get(f"/api/repositories/{repo_id}/graph").json()
    by_id = {n["id"]: n for n in graph["nodes"]}
    paths = {n["path"]: n for n in graph["nodes"]}
    assert len(graph["nodes"]) == 8
    assert all(n["kind"] == "file" for n in graph["nodes"])

    core = paths["src/sample/core.py"]
    assert core["name"] == "core.py"
    assert [(s["kind"], s["name"]) for s in core["symbols"]] == [
        ("function", "decorator"),
        ("class", "Engine"),
        ("function", "Engine.__init__"),
        ("function", "Engine.run"),
        ("function", "Engine.version"),
        ("function", "make_engine"),
        ("function", "pick"),
    ]

    edges = {(by_id[e["source"]]["path"], by_id[e["target"]]["path"]) for e in graph["edges"]}
    assert ("src/sample/core.py", "src/sample/utils.py") in edges
    assert ("tests/test_sample.py", "src/sample/sub/helpers.py") in edges
    assert len(edges) == len(graph["edges"]) == 11
    assert all(e["kind"] == "imports" and e["confidence"] == "exact" for e in graph["edges"])


def test_same_commit_is_not_parsed_twice(client: TestClient, github: dict[str, int]) -> None:
    first = client.post("/api/repositories", json={"github_url": "https://github.com/acme/sample"}).json()
    second = client.post("/api/repositories", json={"github_url": "github.com/ACME/sample/"}).json()
    assert first["id"] == second["id"]
    assert second["status"] == "ready"
    assert github["tarball"] == 1


def test_failed_repository_can_be_retried(
    client: TestClient, github: dict[str, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_tarball(*args, **kwargs):
        raise GitHubError(502, "Downloading the repository from GitHub failed.")

    monkeypatch.setattr(tasks_module, "download_tarball", broken_tarball)
    repo_id = client.post("/api/repositories", json={"github_url": "https://github.com/acme/sample"}).json()[
        "id"
    ]
    repo = client.get(f"/api/repositories/{repo_id}").json()
    assert repo["status"] == "failed"
    assert repo["error"] == "Downloading the repository from GitHub failed."
    assert client.get(f"/api/repositories/{repo_id}/graph").status_code == 409

    monkeypatch.undo()  # restore the working fakes from the `github` fixture
    monkeypatch.setattr(api_module, "get_latest_commit", lambda ref: SHA)
    monkeypatch.setattr(tasks_module, "download_tarball", _fixture_tarball)
    retry = client.post("/api/repositories", json={"github_url": "https://github.com/acme/sample"}).json()
    assert retry == {"id": repo_id, "status": "ready"}


def _fixture_tarball(ref, sha, dest: Path, max_bytes: int) -> None:
    sample = Path(__file__).parent / "fixtures" / "sample_repo"
    with tarfile.open(dest, "w:gz") as tar:
        tar.add(sample, arcname=f"{ref.owner}-{ref.name}-{sha[:7]}")


def test_too_many_files_fails_with_clear_message(
    client: TestClient, github: dict[str, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "max_parsable_files", 3)
    repo_id = client.post("/api/repositories", json={"github_url": "https://github.com/acme/sample"}).json()[
        "id"
    ]
    repo = client.get(f"/api/repositories/{repo_id}").json()
    assert repo["status"] == "failed"
    assert repo["error"] == "Repository has 8 parsable files; the limit is 3."


def test_invalid_url_returns_400(client: TestClient, github: dict[str, int]) -> None:
    resp = client.post("/api/repositories", json={"github_url": "https://gitlab.com/acme/sample"})
    assert resp.status_code == 400
    assert "GitHub repository URL" in resp.json()["detail"]
    assert github["commit"] == 0


def test_missing_repo_returns_404_with_message(client: TestClient, github: dict[str, int]) -> None:
    resp = client.post("/api/repositories", json={"github_url": "https://github.com/acme/missing"})
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Repository acme/missing was not found, or it is private."


def test_unknown_repository_id_returns_404(client: TestClient) -> None:
    assert client.get("/api/repositories/999").status_code == 404
    assert client.get("/api/repositories/999/graph").status_code == 404


def test_cors_allows_frontend_origin(client: TestClient) -> None:
    resp = client.options(
        "/api/repositories",
        headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST"},
    )
    assert resp.headers.get("access-control-allow-origin") == "http://localhost:3000"
