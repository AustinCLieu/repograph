"""Which files in an extracted repo get parsed."""

import os
from dataclasses import dataclass
from pathlib import Path

# Alpha parses Python only. JS/TS (.js, .jsx, .ts, .tsx) comes after alpha.
PARSABLE_EXTENSIONS = {".py": "python"}
SKIP_DIRS = {"node_modules", "dist", "build", "vendor", ".venv", "__pycache__", ".git"}


@dataclass(frozen=True)
class SourceFile:
    path: str  # POSIX path relative to the repo root, e.g. "src/pkg/core.py"
    abs_path: Path
    language: str
    size_bytes: int


def _is_minified(name: str) -> bool:
    return ".min." in name


def collect_source_files(root: Path, max_file_bytes: int) -> list[SourceFile]:
    """Walk `root` (never following symlinks) and return parsable files, sorted by path."""
    found: list[SourceFile] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for filename in filenames:
            language = PARSABLE_EXTENSIONS.get(os.path.splitext(filename)[1])
            if language is None or _is_minified(filename):
                continue
            abs_path = Path(dirpath) / filename
            if abs_path.is_symlink() or not abs_path.is_file():
                continue
            size = abs_path.stat().st_size
            if size > max_file_bytes:
                continue
            rel = abs_path.relative_to(root).as_posix()
            found.append(SourceFile(path=rel, abs_path=abs_path, language=language, size_bytes=size))
    found.sort(key=lambda f: f.path)
    return found
