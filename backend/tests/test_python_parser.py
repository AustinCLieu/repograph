from pathlib import Path

from app.parser.files import collect_source_files
from app.parser.imports import ModuleIndex
from app.parser.python import ImportRef, parse_python


def _parse(repo: Path, path: str):
    return parse_python((repo / path).read_bytes())


def test_collects_python_files_and_skips_vendor_dirs(sample_repo: Path) -> None:
    paths = [f.path for f in collect_source_files(sample_repo, max_file_bytes=500 * 1024)]
    assert paths == [
        "scripts/run.py",
        "src/sample/__init__.py",
        "src/sample/broken.py",
        "src/sample/core.py",
        "src/sample/sub/__init__.py",
        "src/sample/sub/helpers.py",
        "src/sample/utils.py",
        "tests/test_sample.py",
    ]


def test_skips_files_over_size_limit(sample_repo: Path) -> None:
    paths = [f.path for f in collect_source_files(sample_repo, max_file_bytes=60)]
    assert "src/sample/core.py" not in paths
    assert "src/sample/sub/__init__.py" in paths


def test_extracts_classes_functions_and_methods(sample_repo: Path) -> None:
    parsed = _parse(sample_repo, "src/sample/core.py")
    assert parsed.docstring == "Core engine."
    by_name = {s.qualified: s for s in parsed.symbols}
    assert list(by_name) == [
        "decorator",
        "Engine",
        "Engine.__init__",
        "Engine.run",
        "Engine.version",
        "make_engine",
        "pick",
    ]

    engine = by_name["Engine"]
    assert (engine.kind, engine.start_line, engine.end_line, engine.docstring) == (
        "class",
        16,
        28,
        "Runs things.",
    )
    assert by_name["Engine.run"].parent == "Engine"
    assert by_name["Engine.run"].kind == "function"
    # Decorators are included in the line range.
    assert by_name["Engine.run"].start_line == 22
    assert by_name["make_engine"].start_line == 31
    assert by_name["make_engine"].docstring == "Build an Engine."
    # Only the true top-level `pick` counts; the ones nested under if/else are ignored.
    assert by_name["pick"].start_line == 45


def test_extracts_imports(sample_repo: Path) -> None:
    parsed = _parse(sample_repo, "src/sample/core.py")
    assert parsed.imports == [
        ImportRef(module="json", level=0, line=3),
        ImportRef(module="requests", level=0, line=5),
        ImportRef(module="", level=1, names=("utils",), line=7),
        ImportRef(module="sub", level=1, names=("helpers",), line=8),
        ImportRef(module="outside", level=2, names=("nothing",), line=9),
    ]


def test_aliased_and_function_level_imports() -> None:
    parsed = parse_python(b"import a.b as c, d\nfrom e import (f as g, h)\ndef x():\n    from .i import *\n")
    assert [(i.module, i.level, i.names) for i in parsed.imports] == [
        ("a.b", 0, ()),
        ("d", 0, ()),
        ("e", 0, ("f", "h")),
        ("i", 1, ("*",)),
    ]


def test_syntax_errors_are_tolerated(sample_repo: Path) -> None:
    parsed = _parse(sample_repo, "src/sample/broken.py")
    assert parsed.has_syntax_errors
    names = [s.qualified for s in parsed.symbols]
    assert "ok" in names
    assert "AfterBroken" in names


def test_non_utf8_source_does_not_crash() -> None:
    parsed = parse_python(b"def f():\n    return '\xff\xfe'\n")
    assert [s.name for s in parsed.symbols] == ["f"]


def _resolve_all(repo: Path) -> dict[str, set[str]]:
    files = collect_source_files(repo, max_file_bytes=500 * 1024)
    index = ModuleIndex(f.path for f in files)
    edges: dict[str, set[str]] = {}
    for f in files:
        targets: set[str] = set()
        for ref in parse_python(f.abs_path.read_bytes()).imports:
            targets |= index.resolve(f.path, ref)
        if targets:
            edges[f.path] = targets
    return edges


def test_resolves_imports_to_repo_files(sample_repo: Path) -> None:
    assert _resolve_all(sample_repo) == {
        # `from .core import Engine` and absolute `from sample.utils import helper` (src/ layout).
        "src/sample/__init__.py": {"src/sample/core.py", "src/sample/utils.py"},
        # `from . import utils` and `from .sub import helpers` are submodules; `json`, `requests`,
        # and `from ..outside import nothing` (no such file) are dropped.
        "src/sample/core.py": {"src/sample/utils.py", "src/sample/sub/helpers.py"},
        # Function-level `import sample.sub.helpers`.
        "src/sample/utils.py": {"src/sample/sub/helpers.py"},
        # `from .helpers import *`.
        "src/sample/sub/__init__.py": {"src/sample/sub/helpers.py"},
        "src/sample/sub/helpers.py": {"src/sample/utils.py", "src/sample/core.py"},
        # `import sample` -> package __init__; `from sample.sub.helpers import thing` -> helpers.py.
        "tests/test_sample.py": {"src/sample/__init__.py", "src/sample/sub/helpers.py"},
        # `from sample import core`: `core` is a submodule.
        "scripts/run.py": {"src/sample/core.py"},
    }


def test_source_roots(sample_repo: Path) -> None:
    files = collect_source_files(sample_repo, max_file_bytes=500 * 1024)
    assert ModuleIndex(f.path for f in files).roots == ["", "src"]


def test_from_package_import_name_links_to_package_init() -> None:
    index = ModuleIndex(["pkg/__init__.py", "pkg/a.py"])
    assert index.resolve("pkg/a.py", ImportRef(module="", level=1, names=("VERSION",))) == {"pkg/__init__.py"}
    assert index.resolve("main.py", ImportRef(module="pkg", level=0, names=("a", "VERSION"))) == {
        "pkg/a.py",
        "pkg/__init__.py",
    }


def test_missing_submodule_falls_back_to_existing_prefix() -> None:
    index = ModuleIndex(["pkg/__init__.py"])
    assert index.resolve("main.py", ImportRef(module="pkg.generated", level=0)) == {"pkg/__init__.py"}


def test_ambiguous_absolute_import_creates_no_edge() -> None:
    index = ModuleIndex(["utils.py", "src/utils.py", "main.py"])
    assert index.resolve("main.py", ImportRef(module="utils", level=0)) == set()


def test_relative_import_beyond_root_is_dropped() -> None:
    index = ModuleIndex(["a.py", "b.py"])
    assert index.resolve("a.py", ImportRef(module="b", level=2)) == set()


def test_self_import_is_dropped() -> None:
    index = ModuleIndex(["pkg/__init__.py", "pkg/a.py"])
    assert index.resolve("pkg/a.py", ImportRef(module="pkg.a", level=0)) == set()


def test_overload_stubs_are_replaced_by_the_implementation() -> None:
    source = b'''import typing as t
from typing import overload


class Signer:
    @t.overload
    def unsign(self, value: str, flag: t.Literal[False] = False) -> bytes: ...

    @t.overload
    def unsign(self, value: str, flag: t.Literal[True]) -> tuple: ...

    def unsign(self, value, flag=False):
        """Real implementation."""
        return value


@overload
def load(x: int) -> int: ...
@overload
def load(x: str) -> str: ...
def load(x):
    return x


@overload
def only_stub(x: int) -> int: ...
'''
    by_name = {s.qualified: s for s in parse_python(source).symbols}
    assert list(by_name) == ["Signer", "Signer.unsign", "load", "only_stub"]
    unsign = by_name["Signer.unsign"]
    assert (unsign.start_line, unsign.end_line, unsign.docstring) == (12, 14, "Real implementation.")
    assert (by_name["load"].start_line, by_name["load"].end_line) == (21, 22)
    # With no implementation, the stub is still listed.
    assert by_name["only_stub"].start_line == 25
