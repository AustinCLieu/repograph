import pytest

from app.github.urls import InvalidRepositoryUrl, RepoRef, normalize_github_url


@pytest.mark.parametrize(
    "raw",
    [
        "https://github.com/pallets/itsdangerous",
        "https://github.com/Pallets/ItsDangerous",
        "https://github.com/pallets/itsdangerous/",
        "https://github.com/pallets/itsdangerous.git",
        "https://github.com/pallets/itsdangerous.git/",
        "http://www.github.com/pallets/itsdangerous",
        "github.com/pallets/itsdangerous",
        "  https://github.com/pallets/itsdangerous  ",
        "https://github.com/pallets/itsdangerous?tab=readme",
        "https://GitHub.com/pallets/itsdangerous#readme",
    ],
)
def test_normalizes_variants(raw: str) -> None:
    assert normalize_github_url(raw) == RepoRef(owner="pallets", name="itsdangerous")


def test_keeps_dots_and_dashes_in_name() -> None:
    assert normalize_github_url("https://github.com/my-org/my.repo-name") == RepoRef("my-org", "my.repo-name")


def test_url_property() -> None:
    assert RepoRef("pallets", "itsdangerous").url == "https://github.com/pallets/itsdangerous"


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "pallets/itsdangerous",
        "https://gitlab.com/pallets/itsdangerous",
        "https://github.com.evil.com/pallets/itsdangerous",
        "https://github.com/pallets",
        "https://github.com/pallets/itsdangerous/tree/main",
        "https://github.com/pallets/itsdangerous/blob/main/README.md",
        "https://github.com/-bad/repo",
        "https://github.com/pallets/..",
        "https://github.com/pallets/its dangerous",
    ],
)
def test_rejects_invalid(raw: str) -> None:
    with pytest.raises(InvalidRepositoryUrl):
        normalize_github_url(raw)
