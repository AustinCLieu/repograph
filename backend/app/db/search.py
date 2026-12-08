"""Name/path search over a repository's file, class, and function nodes.

Case-insensitive substring matching with LIKE, which behaves the same on Postgres and the SQLite test
database and is fast enough at our size cap (2,000 files). Postgres full-text search (tsvector + pg_trgm,
see CLAUDE.md) needs a schema migration and is planned for /ask retrieval.
"""

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session, aliased

from app.db.models import File, Node
from app.schemas.search import SearchOut, SearchResult

MAX_QUERY_LENGTH = 200
_KIND_ORDER = {"file": 0, "class": 1, "function": 2}


def _like_escape(text: str) -> str:
    """Escape LIKE wildcards so `_private` matches literally (`_` is common in Python names)."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def search_nodes(db: Session, repository_id: int, query: str, limit: int) -> SearchOut:
    q = query.strip()[:MAX_QUERY_LENGTH]
    if not q:
        return SearchOut(query=q, results=[], truncated=False)

    needle = _like_escape(q.lower())
    name = func.lower(Node.name)
    qualified = func.lower(Node.qualified_name)

    def like(column, pattern: str):
        return column.like(pattern, escape="\\")

    contains = f"%{needle}%"
    matches = or_(
        like(name, contains),
        # Files: match anywhere in the path (qualified_name is the path).
        and_(Node.kind == "file", like(qualified, contains)),
        # Symbols: match the "Class.method" part after "::", never the file path, so a path query
        # returns files rather than every symbol inside them.
        and_(Node.kind != "file", like(qualified, f"%::%{needle}%")),
    )
    rank = case(
        (name == q.lower(), 0),
        (like(name, f"{needle}%"), 1),
        (like(name, contains), 2),
        else_=3,
    )
    kind_order = case(_KIND_ORDER, value=Node.kind, else_=3)

    file_node = aliased(Node)
    rows = db.execute(
        select(
            Node.id,
            Node.kind,
            Node.name,
            Node.qualified_name,
            Node.start_line,
            Node.end_line,
            File.path,
            file_node.id.label("file_node_id"),
        )
        .join(File, Node.file_id == File.id)
        .join(file_node, and_(file_node.file_id == Node.file_id, file_node.kind == "file"))
        .where(
            Node.repository_id == repository_id,
            Node.kind.in_(tuple(_KIND_ORDER)),
            matches,
        )
        .order_by(rank, kind_order, func.length(Node.name), Node.qualified_name)
        .limit(limit + 1)
    ).all()

    results = [
        SearchResult(
            id=r.id,
            kind=r.kind,
            name=r.name if r.kind == "file" else r.qualified_name.split("::", 1)[-1],
            path=r.path,
            file_node_id=r.file_node_id,
            start_line=r.start_line or 0,
            end_line=r.end_line or 0,
        )
        for r in rows[:limit]
    ]
    return SearchOut(query=q, results=results, truncated=len(rows) > limit)
