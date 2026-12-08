from typing import Literal

from pydantic import BaseModel


class SearchResult(BaseModel):
    id: int  # the matching node (file, class, or function)
    kind: Literal["file", "class", "function"]
    # Files: file name. Symbols: "name" for top-level, "Class.method" for methods.
    name: str
    path: str  # path of the file the node lives in
    file_node_id: int  # id of that file's graph node, so the UI can select it
    start_line: int
    end_line: int


class SearchOut(BaseModel):
    query: str
    results: list[SearchResult]
    truncated: bool  # more matches exist than were returned
