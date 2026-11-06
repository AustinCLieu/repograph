"""GitHub REST calls: latest commit lookup and tarball download."""

import logging
from pathlib import Path

import httpx

from app.config import get_settings
from app.github.urls import RepoRef

logger = logging.getLogger(__name__)

API = "https://api.github.com"
TIMEOUT = httpx.Timeout(15.0, read=60.0)


class GitHubError(Exception):
    """A GitHub failure with a user-facing message and the HTTP status our API should return."""

    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "repograph",
    }
    token = get_settings().github_token
    if token:
        headers["Authorization"] = f"Bearer {token}"
    else:
        logger.warning("GITHUB_TOKEN is not set; GitHub allows only 60 unauthenticated requests/hour.")
    return headers


def _raise_for_status(resp: httpx.Response, repo: RepoRef) -> None:
    if resp.is_success:
        return
    if resp.status_code == 404:
        raise GitHubError(404, f"Repository {repo.owner}/{repo.name} was not found, or it is private.")
    if resp.status_code == 409:
        raise GitHubError(400, f"Repository {repo.owner}/{repo.name} is empty.")
    if resp.status_code in (403, 429) and (
        resp.headers.get("x-ratelimit-remaining") == "0" or resp.status_code == 429
    ):
        raise GitHubError(503, "GitHub API rate limit reached. Try again later.")
    if resp.status_code == 401:
        raise GitHubError(502, "GitHub rejected our credentials. Check GITHUB_TOKEN.")
    raise GitHubError(502, f"GitHub request failed ({resp.status_code}).")


def get_latest_commit(repo: RepoRef) -> str:
    """Return the HEAD commit sha of the default branch."""
    try:
        resp = httpx.get(
            f"{API}/repos/{repo.owner}/{repo.name}/commits/HEAD", headers=_headers(), timeout=TIMEOUT
        )
    except httpx.HTTPError as exc:
        raise GitHubError(502, "Could not reach GitHub.") from exc
    _raise_for_status(resp, repo)
    sha = resp.json().get("sha")
    if not isinstance(sha, str) or len(sha) != 40:
        raise GitHubError(502, "Unexpected response from GitHub commit lookup.")
    return sha


def download_tarball(repo: RepoRef, sha: str, dest: Path, max_bytes: int) -> None:
    """Stream the repo tarball at `sha` to `dest` (one API request; follows the codeload redirect)."""
    url = f"{API}/repos/{repo.owner}/{repo.name}/tarball/{sha}"
    try:
        with httpx.stream("GET", url, headers=_headers(), timeout=TIMEOUT, follow_redirects=True) as resp:
            if not resp.is_success:
                resp.read()
                _raise_for_status(resp, repo)
            written = 0
            with dest.open("wb") as fh:
                for chunk in resp.iter_bytes(chunk_size=1 << 16):
                    written += len(chunk)
                    if written > max_bytes:
                        raise GitHubError(
                            400, f"Repository archive is larger than {max_bytes // (1024 * 1024)} MB."
                        )
                    fh.write(chunk)
    except httpx.HTTPError as exc:
        raise GitHubError(502, "Downloading the repository from GitHub failed.") from exc
