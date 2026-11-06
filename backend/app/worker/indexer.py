"""Turn an extracted source tree into files, nodes, and edges rows."""

import logging
from collections.abc import Iterable
from pathlib import Path, PurePosixPath

from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import Edge, File, Node, Repository
from app.parser.files import collect_source_files
from app.parser.imports import ModuleIndex
from app.parser.python import ImportRef, parse_python

logger = logging.getLogger(__name__)

PROGRESS_EVERY = 10


class RepositoryRejected(Exception):
    """The repository can't be parsed for a reason the user should see (too big, no Python files)."""


def _edge(repo_id: int, source: int, target: int, kind: str) -> Edge:
    return Edge(
        repository_id=repo_id, source_node_id=source, target_node_id=target, kind=kind, confidence="exact"
    )


def index_source_tree(db: Session, repo: Repository, root: Path, settings: Settings) -> None:
    files = collect_source_files(root, settings.max_file_bytes)
    if not files:
        raise RepositoryRejected("No Python files found in this repository.")
    if len(files) > settings.max_parsable_files:
        raise RepositoryRejected(
            f"Repository has {len(files):,} parsable files; the limit is {settings.max_parsable_files:,}."
        )
    repo.files_total = len(files)
    repo.files_parsed = 0
    db.commit()

    file_node_ids: dict[str, int] = {}
    imports_by_path: dict[str, list[ImportRef]] = {}

    for i, source in enumerate(files, start=1):
        raw = source.abs_path.read_bytes()
        # Postgres text columns can't hold NUL bytes.
        content = raw.decode("utf-8", errors="replace").replace("\x00", "")

        file_row = File(
            repository_id=repo.id,
            path=source.path,
            language=source.language,
            size_bytes=source.size_bytes,
            content=content,
        )
        db.add(file_row)
        db.flush()

        file_node = Node(
            repository_id=repo.id,
            file_id=file_row.id,
            kind="file",
            name=PurePosixPath(source.path).name,
            qualified_name=source.path,
            start_line=1,
            end_line=content.count("\n") + 1,
            unresolved_calls=[],
        )
        db.add(file_node)
        db.flush()
        file_node_ids[source.path] = file_node.id

        try:
            parsed = parse_python(raw)
        except Exception:
            # One bad file is logged and skipped, never fatal.
            logger.exception("Failed to parse %s in repository %s", source.path, repo.id)
            parsed = None

        if parsed is not None:
            if parsed.has_syntax_errors:
                logger.info("Syntax errors in %s; keeping definitions that parsed.", source.path)
            file_node.docstring = parsed.docstring
            imports_by_path[source.path] = parsed.imports
            _write_symbols(db, repo.id, file_row.id, file_node, source.path, parsed.symbols)

        repo.files_parsed = i
        if i % PROGRESS_EVERY == 0 or i == len(files):
            db.commit()

    _write_import_edges(db, repo.id, file_node_ids, imports_by_path.items())
    db.commit()


def _write_symbols(db: Session, repo_id: int, file_id: int, file_node: Node, path: str, symbols) -> None:
    # Pass 1: top-level classes and functions. Pass 2: methods (need their class's id).
    by_qualified: dict[str, Node] = {}
    for depth in (0, 1):
        batch = [s for s in symbols if (s.parent is not None) == bool(depth)]
        for sym in batch:
            parent = by_qualified.get(sym.parent) if sym.parent else file_node
            if parent is None:
                continue
            node = Node(
                repository_id=repo_id,
                file_id=file_id,
                parent_id=parent.id,
                kind=sym.kind,
                name=sym.name,
                qualified_name=f"{path}::{sym.qualified}",
                start_line=sym.start_line,
                end_line=sym.end_line,
                docstring=sym.docstring,
                unresolved_calls=[],
            )
            db.add(node)
            by_qualified[sym.qualified] = node
        db.flush()
        for sym in batch:
            node = by_qualified.get(sym.qualified)
            if node is None:
                continue
            parent = by_qualified[sym.parent] if sym.parent else file_node
            # file -> class: contains; file -> top-level function: defines; class -> method: contains.
            kind = "defines" if parent is file_node and sym.kind == "function" else "contains"
            db.add(_edge(repo_id, parent.id, node.id, kind))


def _write_import_edges(
    db: Session,
    repo_id: int,
    file_node_ids: dict[str, int],
    imports_by_path: Iterable[tuple[str, list[ImportRef]]],
) -> None:
    index = ModuleIndex(file_node_ids)
    for importer, refs in imports_by_path:
        targets: set[str] = set()
        for ref in refs:
            targets |= index.resolve(importer, ref)
        for target in sorted(targets):
            db.add(_edge(repo_id, file_node_ids[importer], file_node_ids[target], "imports"))
