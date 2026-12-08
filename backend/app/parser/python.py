"""Tree-sitter extraction of classes, functions, methods, and imports from Python source.

Syntax only: no types, no execution. Tree-sitter is error-tolerant, so files with syntax errors still yield
whatever definitions parse cleanly.
"""

from dataclasses import dataclass, field
from typing import Literal

import tree_sitter_python
from tree_sitter import Language, Node, Parser

_LANGUAGE = Language(tree_sitter_python.language())


@dataclass(frozen=True)
class Symbol:
    kind: Literal["class", "function"]
    name: str
    # Dotted path inside the file: "Cache" or "Cache.get". Unique per file.
    qualified: str
    start_line: int  # 1-based, inclusive; includes decorators
    end_line: int
    docstring: str | None
    parent: str | None  # qualified name of the enclosing class, for methods


@dataclass(frozen=True)
class ImportRef:
    """One import statement. `import a.b` -> module="a.b", level=0, names=().
    `from ..x import y, z` -> module="x", level=2, names=("y", "z"). `from . import y` -> module=""."""

    module: str
    level: int
    names: tuple[str, ...] = ()
    line: int = 0


@dataclass
class ParsedFile:
    docstring: str | None = None
    symbols: list[Symbol] = field(default_factory=list)
    imports: list[ImportRef] = field(default_factory=list)
    has_syntax_errors: bool = False


def _text(node: Node | None) -> str:
    return node.text.decode("utf-8", errors="replace") if node is not None and node.text else ""


def _docstring(body: Node | None) -> str | None:
    """First statement of a block/module, if it is a plain string literal."""
    if body is None:
        return None
    for child in body.named_children:
        if child.type == "comment":
            continue
        if child.type == "expression_statement" and child.named_child_count == 1:
            expr = child.named_children[0]
            if expr.type == "string":
                content = "".join(_text(c) for c in expr.named_children if c.type == "string_content")
                return content.strip() or None
        return None
    return None


def _unwrap(node: Node) -> tuple[Node, Node]:
    """Return (definition, outer) where outer includes decorators if present."""
    if node.type == "decorated_definition":
        inner = node.child_by_field_name("definition")
        if inner is not None:
            return inner, node
    return node, node


def _symbol(kind: Literal["class", "function"], defn: Node, outer: Node, parent: str | None) -> Symbol | None:
    name = _text(defn.child_by_field_name("name"))
    if not name:
        return None
    return Symbol(
        kind=kind,
        name=name,
        qualified=f"{parent}.{name}" if parent else name,
        start_line=outer.start_point[0] + 1,
        end_line=outer.end_point[0] + 1,
        docstring=_docstring(defn.child_by_field_name("body")),
        parent=parent,
    )


def _is_overload_stub(outer: Node) -> bool:
    """`@overload` / `@typing.overload` / `@t.overload` signatures, which precede the real implementation."""
    if outer.type != "decorated_definition":
        return False
    for child in outer.named_children:
        if child.type == "decorator":
            name = _text(child).lstrip("@").split("(", 1)[0].strip()
            if name.rsplit(".", 1)[-1] == "overload":
                return True
    return False


def _extract_symbols(root: Node) -> list[Symbol]:
    """Top-level classes and functions, plus methods directly inside top-level classes."""
    symbols: list[Symbol] = []
    index: dict[str, int] = {}
    overload_stubs: set[str] = set()

    def add(sym: Symbol | None, outer: Node) -> bool:
        if sym is None:
            return False
        stub = sym.kind == "function" and _is_overload_stub(outer)
        if sym.qualified in index:
            # Redefinitions (e.g. under if/else) keep the first occurrence so qualified names stay unique,
            # except that a real implementation replaces the @overload stubs declared before it.
            if sym.qualified in overload_stubs and not stub:
                symbols[index[sym.qualified]] = sym
                overload_stubs.discard(sym.qualified)
            return False
        index[sym.qualified] = len(symbols)
        symbols.append(sym)
        if stub:
            overload_stubs.add(sym.qualified)
        return True

    for top in root.named_children:
        defn, outer = _unwrap(top)
        if defn.type == "function_definition":
            add(_symbol("function", defn, outer, None), outer)
        elif defn.type == "class_definition":
            cls = _symbol("class", defn, outer, None)
            if not add(cls, outer) or cls is None:
                continue
            body = defn.child_by_field_name("body")
            for member in body.named_children if body is not None else []:
                mdefn, mouter = _unwrap(member)
                if mdefn.type == "function_definition":
                    add(_symbol("function", mdefn, mouter, cls.qualified), mouter)
    return symbols


def _dotted(node: Node) -> str:
    if node.type == "aliased_import":
        node = node.child_by_field_name("name") or node
    return _text(node)


def _extract_imports(root: Node) -> list[ImportRef]:
    """Every import statement anywhere in the file (including inside functions and try blocks)."""
    imports: list[ImportRef] = []
    stack = [root]
    while stack:
        node = stack.pop()
        line = node.start_point[0] + 1
        if node.type == "import_statement":
            for name_node in node.children_by_field_name("name"):
                if module := _dotted(name_node):
                    imports.append(ImportRef(module=module, level=0, line=line))
        elif node.type == "import_from_statement":
            module_node = node.child_by_field_name("module_name")
            if module_node is None:
                continue
            level = 0
            module = ""
            if module_node.type == "relative_import":
                for child in module_node.named_children:
                    if child.type == "import_prefix":
                        level = _text(child).count(".")
                    elif child.type == "dotted_name":
                        module = _text(child)
            else:
                module = _text(module_node)
            names = tuple(n for n in (_dotted(c) for c in node.children_by_field_name("name")) if n)
            if any(c.type == "wildcard_import" for c in node.named_children):
                names = ("*",)
            imports.append(ImportRef(module=module, level=level, names=names, line=line))
        else:
            stack.extend(reversed(node.named_children))
    imports.sort(key=lambda i: i.line)
    return imports


def parse_python(source: bytes) -> ParsedFile:
    tree = Parser(_LANGUAGE).parse(source)
    root = tree.root_node
    return ParsedFile(
        docstring=_docstring(root),
        symbols=_extract_symbols(root),
        imports=_extract_imports(root),
        has_syntax_errors=root.has_error,
    )
