import io
import tarfile
from pathlib import Path

import pytest

from app.github.archive import UnsafeArchiveError, safe_extract


def _make_tar(path: Path, entries: list[tuple[str, bytes | None, bytes]]) -> Path:
    """entries: (name, type, data); type None = regular file."""
    with tarfile.open(path, "w:gz") as tar:
        for name, kind, data in entries:
            info = tarfile.TarInfo(name)
            if kind == tarfile.SYMTYPE:
                info.type = tarfile.SYMTYPE
                info.linkname = data.decode()
                tar.addfile(info)
            elif kind == tarfile.DIRTYPE:
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            else:
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
    return path


def test_extracts_and_strips_top_level_dir(tmp_path: Path) -> None:
    tar = _make_tar(
        tmp_path / "a.tar.gz",
        [
            ("owner-repo-abc/", tarfile.DIRTYPE, b""),
            ("owner-repo-abc/pkg/", tarfile.DIRTYPE, b""),
            ("owner-repo-abc/pkg/mod.py", None, b"x = 1\n"),
        ],
    )
    dest = tmp_path / "out"
    dest.mkdir()
    safe_extract(tar, dest, max_total_bytes=1024)
    assert (dest / "pkg" / "mod.py").read_text() == "x = 1\n"


@pytest.mark.parametrize(
    "name", ["owner-repo-abc/../../evil.py", "/etc/evil.py", "owner-repo-abc/a/../../x.py"]
)
def test_rejects_path_traversal(tmp_path: Path, name: str) -> None:
    tar = _make_tar(tmp_path / "bad.tar.gz", [(name, None, b"bad")])
    dest = tmp_path / "out"
    dest.mkdir()
    with pytest.raises(UnsafeArchiveError):
        safe_extract(tar, dest, max_total_bytes=1024)
    assert not (tmp_path / "evil.py").exists()


def test_skips_symlinks(tmp_path: Path) -> None:
    tar = _make_tar(
        tmp_path / "link.tar.gz",
        [
            ("owner-repo-abc/link.py", tarfile.SYMTYPE, b"/etc/passwd"),
            ("owner-repo-abc/real.py", None, b"y = 2\n"),
        ],
    )
    dest = tmp_path / "out"
    dest.mkdir()
    safe_extract(tar, dest, max_total_bytes=1024)
    assert not (dest / "link.py").exists()
    assert (dest / "real.py").exists()


def test_caps_total_extracted_size(tmp_path: Path) -> None:
    tar = _make_tar(
        tmp_path / "big.tar.gz",
        [("owner-repo-abc/a.py", None, b"a" * 600), ("owner-repo-abc/b.py", None, b"b" * 600)],
    )
    dest = tmp_path / "out"
    dest.mkdir()
    with pytest.raises(UnsafeArchiveError, match="larger than"):
        safe_extract(tar, dest, max_total_bytes=1000)
