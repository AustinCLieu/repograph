"""Safe tarball extraction. Archive contents are untrusted: we only read files, never execute them."""

import tarfile
from pathlib import Path, PurePosixPath


class UnsafeArchiveError(Exception):
    pass


def _member_relpath(name: str) -> PurePosixPath | None:
    """Validate a member path and strip GitHub's `owner-repo-sha/` top-level directory.

    Returns None for the top-level directory itself.
    """
    if name.startswith(("/", "\\")) or (len(name) > 1 and name[1] == ":"):
        raise UnsafeArchiveError(f"Archive entry has an absolute path: {name!r}")
    parts = PurePosixPath(name.replace("\\", "/")).parts
    if ".." in parts:
        raise UnsafeArchiveError(f"Archive entry escapes the extraction directory: {name!r}")
    if len(parts) <= 1:
        return None
    return PurePosixPath(*parts[1:])


def safe_extract(tar_path: Path, dest: Path, max_total_bytes: int) -> None:
    """Extract regular files and directories only. Links and special files are skipped.

    Raises UnsafeArchiveError on absolute or `..` paths, or when the total size exceeds the cap.
    """
    dest = dest.resolve()
    total = 0
    with tarfile.open(tar_path, mode="r:*") as tar:
        for member in tar:
            rel = _member_relpath(member.name)
            if rel is None or not (member.isfile() or member.isdir()):
                continue
            target = (dest / rel).resolve()
            if not target.is_relative_to(dest):
                raise UnsafeArchiveError(f"Archive entry escapes the extraction directory: {member.name!r}")
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            total += member.size
            if total > max_total_bytes:
                raise UnsafeArchiveError(
                    f"Repository is larger than {max_total_bytes // (1024 * 1024)} MB when extracted."
                )
            target.parent.mkdir(parents=True, exist_ok=True)
            src = tar.extractfile(member)
            if src is None:
                continue
            with src, target.open("wb") as out:
                while chunk := src.read(1 << 16):
                    out.write(chunk)
