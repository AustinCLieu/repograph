import re
from dataclasses import dataclass

_OWNER_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,38})$")
_NAME_RE = re.compile(r"^[a-z0-9._-]{1,100}$")
_PREFIX_RE = re.compile(r"^(?:https?://)?(?:www\.)?github\.com/", re.IGNORECASE)


class InvalidRepositoryUrl(ValueError):
    pass


@dataclass(frozen=True)
class RepoRef:
    owner: str
    name: str

    @property
    def url(self) -> str:
        return f"https://github.com/{self.owner}/{self.name}"


def normalize_github_url(raw: str) -> RepoRef:
    """Parse a GitHub repo URL into a lowercase (owner, name).

    Accepts `https://github.com/Owner/Repo`, with or without scheme/`www.`, a trailing `/`, or `.git`.
    Anything else (other hosts, deeper paths like `/tree/main`) is rejected.
    """
    url = raw.strip()
    match = _PREFIX_RE.match(url)
    if not match:
        raise InvalidRepositoryUrl("Enter a GitHub repository URL like https://github.com/owner/name.")

    path = url[match.end() :].split("?", 1)[0].split("#", 1)[0].rstrip("/")
    if path.lower().endswith(".git"):
        path = path[:-4]
    parts = path.split("/")
    if len(parts) != 2:
        raise InvalidRepositoryUrl(
            "Enter the repository root URL (https://github.com/owner/name), not a file, branch, or org page."
        )

    owner, name = (p.lower() for p in parts)
    if not _OWNER_RE.match(owner) or not _NAME_RE.match(name) or name in {".", ".."}:
        raise InvalidRepositoryUrl("That doesn't look like a valid GitHub owner/repository name.")
    return RepoRef(owner=owner, name=name)
