"""Read the alpha graph: every file node, its symbols, and resolved file->file import edges."""

from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Edge, File, Node
from app.schemas.graph import GraphEdge, GraphNode, GraphOut, GraphSymbol


def load_graph(db: Session, repository_id: int) -> GraphOut:
    file_rows = db.execute(
        select(Node.id, Node.name, Node.file_id, File.path)
        .join(File, Node.file_id == File.id)
        .where(Node.repository_id == repository_id, Node.kind == "file")
        .order_by(File.path)
    ).all()

    symbols_by_file: dict[int, list[GraphSymbol]] = defaultdict(list)
    symbol_rows = db.execute(
        select(Node.id, Node.kind, Node.file_id, Node.qualified_name, Node.start_line, Node.end_line)
        .where(Node.repository_id == repository_id, Node.kind.in_(("class", "function")))
        .order_by(Node.file_id, Node.start_line)
    ).all()
    for row in symbol_rows:
        if row.file_id is None:
            continue
        symbols_by_file[row.file_id].append(
            GraphSymbol(
                id=row.id,
                kind=row.kind,
                # "path::Class.method" -> "Class.method"
                name=row.qualified_name.split("::", 1)[-1],
                start_line=row.start_line or 0,
                end_line=row.end_line or 0,
            )
        )

    nodes = [
        GraphNode(id=r.id, kind="file", name=r.name, path=r.path, symbols=symbols_by_file.get(r.file_id, []))
        for r in file_rows
    ]

    edge_rows = db.execute(
        select(Edge.id, Edge.source_node_id, Edge.target_node_id)
        .where(Edge.repository_id == repository_id, Edge.kind == "imports")
        .order_by(Edge.id)
    ).all()
    edges = [
        GraphEdge(
            id=e.id, source=e.source_node_id, target=e.target_node_id, kind="imports", confidence="exact"
        )
        for e in edge_rows
    ]
    return GraphOut(nodes=nodes, edges=edges)
