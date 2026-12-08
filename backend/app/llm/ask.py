"""Ask pipeline: retrieve excerpts -> build prompt -> call the LLM -> validate the answer and citations.

Citations are only kept if they name an excerpt we actually sent; anything else is removed from the answer.
References are built from our own excerpt records (path + line range), never from model output.
"""

import json
import logging
import re

from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import Repository
from app.llm import client as llm_client
from app.llm.prompt import RESPONSE_SCHEMA, SYSTEM_PROMPT, build_user_message
from app.llm.retrieval import Excerpt, retrieve
from app.schemas.ask import AskOut, SourceReference

logger = logging.getLogger(__name__)

MAX_ANSWER_CHARS = 6000
# "[S1]" or "[S1, S3]" (also tolerates "[S1][S2]" since each bracket is matched separately).
_CITATION_RE = re.compile(r"\[\s*(S\d+(?:\s*,\s*S\d+)*)\s*\]")


class _ModelOutput(BaseModel):
    answer: str
    cited_sources: list[str]
    answerable: bool


def _parse(text: str) -> _ModelOutput:
    try:
        return _ModelOutput.model_validate(json.loads(text))
    except (json.JSONDecodeError, ValidationError) as exc:
        logger.warning("LLM returned malformed output: %s", exc.__class__.__name__)
        raise llm_client.LLMError(502, "The model returned a malformed answer. Try again.") from exc


def _clean_citations(answer: str, valid: set[str]) -> tuple[str, list[str]]:
    """Drop citation markers that name unknown excerpts; return (answer, cited ids in order of use)."""
    order: list[str] = []

    def repl(match: re.Match[str]) -> str:
        ids = [i.strip() for i in match.group(1).split(",")]
        kept = [i for i in ids if i in valid]
        for i in kept:
            if i not in order:
                order.append(i)
        return f"[{', '.join(kept)}]" if kept else ""

    cleaned = _CITATION_RE.sub(repl, answer)
    cleaned = re.sub(r"[ \t]+([.,;:)])", r"\1", cleaned)  # tidy spaces left by removed markers
    return cleaned.strip(), order


def _url(repo: Repository, ex: Excerpt) -> str:
    return (
        f"https://github.com/{repo.owner}/{repo.name}/blob/{repo.commit_hash}/{ex.path}"
        f"#L{ex.start_line}-L{ex.end_line}"
    )


def answer_question(db: Session, repo: Repository, question: str, settings: Settings) -> AskOut:
    if not llm_client.is_configured(settings):
        raise llm_client.LLMNotConfiguredError(llm_client.not_configured_message(settings))

    retrieval = retrieve(db, repo.id, question)
    label = f"{repo.owner}/{repo.name} at commit {repo.commit_hash[:7]}"
    user_message = build_user_message(label, retrieval, question)
    logger.info(
        "Ask repo=%s terms=%s excerpts=%d context_chars=%d",
        repo.id, retrieval.terms, len(retrieval.excerpts), len(user_message),
    )  # fmt: skip

    raw = llm_client.complete_json(settings, SYSTEM_PROMPT, user_message, RESPONSE_SCHEMA)
    output = _parse(raw)

    valid = {ex.id for ex in retrieval.excerpts}
    answer, cited_in_text = _clean_citations(output.answer, valid)
    if not answer:
        raise llm_client.LLMError(502, "The model returned an empty answer.")
    if len(answer) > MAX_ANSWER_CHARS:
        answer = answer[:MAX_ANSWER_CHARS].rstrip() + " …"
    cited = set(cited_in_text) | {i for i in output.cited_sources if i in valid}

    sources = [
        SourceReference(
            id=ex.id,
            node_id=ex.node_id,
            file_node_id=ex.file_node_id,
            kind=ex.kind,  # type: ignore[arg-type]
            name=ex.name,
            path=ex.path,
            start_line=ex.start_line,
            end_line=ex.end_line,
            url=_url(repo, ex),
            cited=ex.id in cited,
        )
        for ex in retrieval.excerpts
    ]
    return AskOut(
        question=question,
        answer=answer,
        # With no excerpts at all, nothing can be grounded regardless of what the model claims.
        answerable=output.answerable and bool(retrieval.excerpts),
        sources=sources,
        model=llm_client.model_name(settings),
    )
