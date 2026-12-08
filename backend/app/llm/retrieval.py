"""Retrieve source excerpts relevant to a question about one repository.

Keyword retrieval, no embeddings: extract identifier-like terms from the question, score file/class/function
nodes by where the terms appear (name, Class.method, path, docstring, source body), then pack the best
nodes into numbered excerpts with real line numbers under a character budget. Repositories are capped at
2,000 files, so this runs on stored data in well under a second.

Everything here reads stored text only. Repository code is never executed.
"""

import re
from collections import defaultdict
from dataclasses import dataclass, field

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.db.models import File, Node

MAX_TERMS = 12
MAX_CANDIDATE_FILES = 10
MAX_EXCERPTS = 12
MAX_EXCERPT_LINES = 150
FILE_HEADER_LINES = 60  # how much of a long file to show when the file itself (not a symbol) matches
LONG_CLASS_LINES = 75  # longer classes show only their header; their methods are separate units
CLASS_HEADER_LINES = 30
TEST_PENALTY = 0.6  # tests rank below library code unless the question is about tests
MAX_CONTEXT_CHARS = 48_000  # roughly 12k tokens of source
MAX_OUTLINE_PATHS = 300
FALLBACK_FILES = 5

# Question words, English filler, and words that describe code in general rather than naming anything.
STOPWORDS = frozenset(
    """
    a about above after again all also am an and any are as at be because been before being below
    between both but by can could did do does doing done down during each either else every few for from
    further get gets got had has have having he her here hers him his how i if in into is it its itself
    just let lets me more most my no nor not now of off on once only or other our ours out over own
    please same she should show so some such tell than that the their them then there these they this
    those through to too under until up us very was we were what when where which while who whom why
    will with would you your yours explain describe find work works working happen happens happening
    mean means used uses using use code codebase repo repository project file files function functions
    method methods class classes module modules package packages python def implement implemented
    implementation call called calls handle handled handles thing things way part parts make makes made
    defined define defines
    """.split()  # noqa: SIM905 - a word list reads better as text
)

_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")
_CAMEL_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|[0-9]+")


@dataclass(frozen=True)
class Excerpt:
    id: str  # "S1", "S2", ...
    node_id: int
    file_node_id: int
    kind: str  # file | class | function
    name: str  # file name, or "Class.method"
    path: str
    start_line: int
    end_line: int
    text: str  # exactly lines start_line..end_line of the stored file


@dataclass
class RetrievalResult:
    terms: list[str]
    excerpts: list[Excerpt]
    outline: list[str]  # file paths, for orientation only (not citable)
    outline_truncated: bool = False
    total_files: int = 0


@dataclass
class _Unit:
    node_id: int
    file_id: int
    kind: str
    name: str
    qualified: str  # "Class.method" for symbols, path for files
    start_line: int
    end_line: int
    docstring: str
    score: float = 0.0
    terms_hit: set[str] = field(default_factory=set)


def _stem(word: str) -> str:
    if len(word) > 6 and word.endswith("ing"):
        return word[:-3]
    if len(word) > 4 and word.endswith("es") and word[-3] in "sxz":
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def extract_terms(question: str) -> list[str]:
    """Lowercase search terms: whole identifiers (incl. dotted `Class.method`) plus their parts.

    Words in backticks are always kept, so `thing` matches a function named `thing` even though "thing" is
    a stopword in plain prose.
    """
    terms: list[str] = []

    def add(term: str, force: bool = False) -> None:
        term = term.lower().strip("._")
        if term and term not in terms and (force or (len(term) >= 3 and term not in STOPWORDS)):
            terms.append(term)

    for quoted in re.findall(r"`([^`\n]{1,100})`", question):
        for token in _TOKEN_RE.findall(quoted):
            add(token, force=True)

    for token in _TOKEN_RE.findall(question):
        if token.lower() in STOPWORDS:
            continue
        is_identifier = "_" in token or "." in token or any(c.isupper() for c in token[1:])
        if is_identifier:
            add(token)  # e.g. "signer.sign", "load_payload", "urlsafeserializer"
        for part in re.split(r"[._]", token):
            for sub in _CAMEL_RE.findall(part) or [part]:
                add(_stem(sub.lower()))
        if not is_identifier:
            add(_stem(token.lower()))
    return terms[:MAX_TERMS]


def is_test_path(path: str) -> bool:
    parts = path.lower().split("/")
    name = parts[-1]
    return (
        any(p in ("test", "tests", "testing") for p in parts[:-1])
        or name.startswith("test_")
        or name.endswith("_test.py")
        or name == "conftest.py"
    )


def _is_auxiliary(path: str) -> bool:
    return path.lower().split("/")[0] in ("docs", "doc", "examples", "example", "scripts", "benchmarks")


def _like(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _score_metadata(unit: _Unit, path: str, terms: list[str]) -> None:
    name = unit.name.lower()
    qualified = unit.qualified.lower()
    path_l = path.lower()
    doc = unit.docstring.lower()
    for term in terms:
        points = 0.0
        if "." in term:
            if qualified == term or qualified.endswith("." + term) or qualified.endswith(term):
                points = 12
        elif name == term or name.strip("_") == term:
            points = 8
        elif term in name:
            points = 4
        if not points and unit.kind != "file" and term in qualified:
            points = 3  # the enclosing class name matches, e.g. "signer" for Signer.unsign
        if unit.kind == "file" and (term in path_l or ("." in term and term.replace(".", "/") in path_l)):
            points = max(points, 6 if "." in term else 3)  # "pkg.module" names a file
        if term in doc:
            points += 2
        if points:
            unit.score += points
            unit.terms_hit.add(term)


def retrieve(db: Session, repository_id: int, question: str) -> RetrievalResult:
    terms = extract_terms(question)

    files = {
        r.id: r.path
        for r in db.execute(
            select(File.id, File.path).where(File.repository_id == repository_id).order_by(File.path)
        )
    }
    outline = list(files.values())
    result = RetrievalResult(
        terms=terms,
        excerpts=[],
        outline=outline[:MAX_OUTLINE_PATHS],
        outline_truncated=len(outline) > MAX_OUTLINE_PATHS,
        total_files=len(outline),
    )
    if not files:
        return result

    rows = db.execute(
        select(
            Node.id, Node.file_id, Node.kind, Node.name, Node.qualified_name,
            Node.start_line, Node.end_line, Node.docstring,
        ).where(Node.repository_id == repository_id, Node.kind.in_(("file", "class", "function")))
    ).all()  # fmt: skip
    units: list[_Unit] = []
    file_node_ids: dict[int, int] = {}
    for r in rows:
        if r.file_id is None or r.file_id not in files:
            continue
        unit = _Unit(
            node_id=r.id,
            file_id=r.file_id,
            kind=r.kind,
            name=r.name,
            qualified=r.qualified_name.split("::", 1)[-1],
            start_line=r.start_line or 1,
            end_line=r.end_line or (r.start_line or 1),
            docstring=r.docstring or "",
        )
        if r.kind == "file":
            file_node_ids[r.file_id] = r.id
        _score_metadata(unit, files[r.file_id], terms)
        units.append(unit)

    # Which files mention each term anywhere in their source (one scan, done by the database).
    content_hits: dict[int, set[str]] = defaultdict(set)
    if terms:
        lowered = func.lower(File.content)
        columns = [case((lowered.like(_like(t), escape="\\"), 1), else_=0) for t in terms]
        for row in db.execute(select(File.id, *columns).where(File.repository_id == repository_id)):
            content_hits[row[0]] = {t for t, hit in zip(terms, row[1:], strict=True) if hit}

    # Rank files by their best metadata match plus how many terms their source contains.
    file_scores: dict[int, float] = defaultdict(float)
    for unit in units:
        file_scores[unit.file_id] = max(file_scores[unit.file_id], unit.score)
    for file_id, hit in content_hits.items():
        file_scores[file_id] += 2 * len(hit)
    candidates = [
        fid for fid, s in sorted(file_scores.items(), key=lambda kv: (-kv[1], files[kv[0]])) if s > 0
    ]
    candidates = candidates[:MAX_CANDIDATE_FILES]

    if not candidates:
        # Nothing matched (e.g. "what does this project do?"): show package entry points and module
        # docstrings so the model can still give an overview, or say it can't.
        result.excerpts = _fallback_excerpts(db, files, units, file_node_ids)
        return result

    contents = {
        r.id: r.content.split("\n")
        for r in db.execute(select(File.id, File.content).where(File.id.in_(candidates)))
    }
    penalize_tests = not any(t.startswith("test") for t in terms)
    ranked: list[_Unit] = []
    for unit in units:
        if unit.file_id not in contents:
            continue
        lines = contents[unit.file_id]
        if unit.kind == "file":
            body_hits = content_hits.get(unit.file_id, set())
            unit.score += 1.0 * len(body_hits - unit.terms_hit)
        else:
            body = "\n".join(lines[unit.start_line - 1 : unit.end_line]).lower()
            body_hits = {t for t in terms if t in body}
            unit.score += 1.5 * len(body_hits - unit.terms_hit)
        unit.terms_hit |= body_hits
        if unit.score > 0:
            # Covering more distinct terms beats repeating one; small units are cheaper to show.
            unit.score += 2 * len(unit.terms_hit)
            if penalize_tests and is_test_path(files[unit.file_id]):
                unit.score *= TEST_PENALTY
            ranked.append(unit)

    ranked.sort(key=lambda u: (-u.score, u.end_line - u.start_line, files[u.file_id], u.start_line))
    result.excerpts = _pack(ranked, files, contents, file_node_ids)
    return result


def _excerpt_range(unit: _Unit, line_count: int) -> tuple[int, int]:
    start = max(1, unit.start_line)
    end = min(unit.end_line, line_count)
    if unit.kind == "file":
        end = line_count if line_count <= MAX_EXCERPT_LINES else min(line_count, FILE_HEADER_LINES)
    elif unit.kind == "class" and end - start + 1 > LONG_CLASS_LINES:
        end = start + CLASS_HEADER_LINES - 1  # signature, docstring, start of the body
    return start, min(end, start + MAX_EXCERPT_LINES - 1)


def _pack(
    ranked: list[_Unit],
    files: dict[int, str],
    contents: dict[int, list[str]],
    file_node_ids: dict[int, int],
) -> list[Excerpt]:
    excerpts: list[Excerpt] = []
    taken: dict[int, list[tuple[int, int]]] = defaultdict(list)
    used = 0
    for unit in ranked:
        if len(excerpts) >= MAX_EXCERPTS:
            break
        lines = contents[unit.file_id]
        start, end = _excerpt_range(unit, len(lines))
        if end < start:
            continue
        # Skip ranges already shown inside an earlier excerpt (e.g. a method after its class).
        if any(s <= start and end <= e for s, e in taken[unit.file_id]):
            continue
        text = "\n".join(line.rstrip("\r") for line in lines[start - 1 : end])
        if used + len(text) > MAX_CONTEXT_CHARS:
            continue  # try smaller units further down the ranking
        used += len(text)
        taken[unit.file_id].append((start, end))
        excerpts.append(
            Excerpt(
                id=f"S{len(excerpts) + 1}",
                node_id=unit.node_id,
                file_node_id=file_node_ids.get(unit.file_id, unit.node_id),
                kind=unit.kind,
                name=unit.name if unit.kind == "file" else unit.qualified,
                path=files[unit.file_id],
                start_line=start,
                end_line=end,
                text=text,
            )
        )
    return excerpts


def _fallback_excerpts(
    db: Session, files: dict[int, str], units: list[_Unit], file_node_ids: dict[int, int]
) -> list[Excerpt]:
    file_units = [u for u in units if u.kind == "file"]

    def priority(u: _Unit) -> tuple:
        path = files[u.file_id]
        return (
            is_test_path(path),
            _is_auxiliary(path),
            not path.endswith("__init__.py") and not u.docstring,
            path.count("/"),
            path,
        )

    chosen = sorted(file_units, key=priority)[:FALLBACK_FILES]
    if not chosen:
        return []
    contents = {
        r.id: r.content.split("\n")
        for r in db.execute(select(File.id, File.content).where(File.id.in_([u.file_id for u in chosen])))
    }
    return _pack(chosen, files, contents, file_node_ids)
