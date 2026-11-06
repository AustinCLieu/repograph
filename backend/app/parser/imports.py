"""Resolve Python import statements to files inside the repository.

Only creates a link when the imported module maps to a file that exists in the repo. External packages
(stdlib, PyPI) resolve to nothing and are dropped. Ambiguous absolute imports (the same module name found
under two different source roots) are dropped too, rather than guessed.
"""

from collections.abc import Iterable
from posixpath import dirname, join

from app.parser.python import ImportRef


def _join(base_dir: str, rel: str) -> str:
    return join(base_dir, rel) if base_dir else rel


class ModuleIndex:
    def __init__(self, paths: Iterable[str]):
        self.files: set[str] = {p for p in paths if p.endswith(".py")}
        self.roots: list[str] = self._source_roots()

    def _source_roots(self) -> list[str]:
        """Directories that act as sys.path entries: the repo root, `src/`, and the parent of every
        top-level package (a directory with `__init__.py` whose parent has none)."""
        roots = {""}
        if any(p.startswith("src/") for p in self.files):
            roots.add("src")
        for path in self.files:
            if path == "__init__.py" or not path.endswith("/__init__.py"):
                continue
            parent = dirname(dirname(path))
            if _join(parent, "__init__.py") not in self.files:
                roots.add(parent)
        return sorted(roots)

    def _file_for(self, base_dir: str, dotted: str) -> str | None:
        """Map `a.b` under `base_dir` to `base_dir/a/b/__init__.py` or `base_dir/a/b.py`."""
        stem = _join(base_dir, dotted.replace(".", "/"))
        for candidate in (f"{stem}/__init__.py", f"{stem}.py"):
            if candidate in self.files:
                return candidate
        return None

    def _absolute(self, dotted: str) -> tuple[str, str, str] | None:
        """Longest prefix of `dotted` that exists under exactly one source root -> (root, module, file)."""
        parts = dotted.split(".")
        for end in range(len(parts), 0, -1):
            prefix = ".".join(parts[:end])
            hits = {(root, prefix, f) for root in self.roots if (f := self._file_for(root, prefix))}
            if len(hits) == 1:
                return hits.pop()
            if len(hits) > 1:
                return None  # ambiguous: no edge without evidence
        return None

    def _with_names(self, module_dir: str, base_file: str | None, names: tuple[str, ...]) -> set[str]:
        """`from M import a, b`: each name is a submodule file (M/a.py) if one exists, else defined in M."""
        if not names:
            return {base_file} if base_file else set()
        targets: set[str] = set()
        for name in names:
            sub = self._file_for(module_dir, name) if name != "*" else None
            if sub or base_file:
                targets.add(sub or base_file)  # type: ignore[arg-type]
        return targets

    def resolve(self, importer: str, ref: ImportRef) -> set[str]:
        """Files in the repo that `importer` imports via `ref`."""
        if ref.level == 0:
            found = self._absolute(ref.module)
            if found is None:
                return set()
            root, module, base_file = found
            if module != ref.module:
                # Only a prefix exists in the repo (e.g. `import pkg.missing`): link to what does exist.
                targets = {base_file}
            else:
                targets = self._with_names(_join(root, module.replace(".", "/")), base_file, ref.names)
        else:
            # Relative import: level 1 = importer's own package directory, each extra dot goes up one.
            base_dir = dirname(importer)
            for _ in range(ref.level - 1):
                if not base_dir:
                    return set()  # beyond the repo root
                base_dir = dirname(base_dir)
            if ref.module:
                base_file = self._file_for(base_dir, ref.module)
                if base_file is None:
                    return set()
                module_dir = _join(base_dir, ref.module.replace(".", "/"))
            else:
                init = _join(base_dir, "__init__.py")
                base_file = init if init in self.files else None
                module_dir = base_dir
            targets = self._with_names(module_dir, base_file, ref.names)

        targets.discard(importer)
        return targets
