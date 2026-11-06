from typing import Literal

from pydantic import BaseModel


class GraphSymbol(BaseModel):
    id: int
    kind: Literal["class", "function"]
    # Top-level names as-is; methods as "Class.method".
    name: str
    start_line: int
    end_line: int


class GraphNode(BaseModel):
    id: int
    kind: Literal["file"]
    name: str
    path: str
    symbols: list[GraphSymbol]


class GraphEdge(BaseModel):
    id: int
    source: int
    target: int
    kind: Literal["imports"]
    confidence: Literal["exact"]


class GraphOut(BaseModel):
    nodes: list[GraphNode]
    edges: list[GraphEdge]
