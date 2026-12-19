"""Short model-written explanations: of one file, and of the findings of the analysis.

Both are cached in `ai_notes`, so each is asked for at most once per snapshot.

* A file explanation is written on request from the file's stored chunks and its measured
  numbers. A repeat request is answered from the cache and never reaches the model.
* A finding note explains the numbers of a complexity, hotspot, outdated dependency or missing
  tests finding. The model gets only those numbers (never code) and one JSON reply covers
  every finding that has no fresh note. Secret findings are never sent: the report keeps
  their path, line and type, and nothing here reads them.

A model problem never breaks a read or an analysis run: a note that could not be written is
simply absent, and the next run tries again.
"""

import hashlib
import json
import logging
import re
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.analysis.file_text import InvalidPath, validate_repo_path
from app.core.config import Settings
from app.core.errors import AppError
from app.models import AiNote, Analysis, AnalysisKind, CodeChunk, FileNode, Repository, User
from app.schemas.analysis import ComplexityReport, HotspotReport, RiskReport
from app.schemas.explain import ExplainOut
from app.services import repos as repos_service
from app.services.files import read_file_text
from app.services.llm import Completion, LLMClient
from app.services.prompts import FileFacts, RepoRef, build_explain_prompt, build_notes_prompt

logger = logging.getLogger("app.explain")

FILE = "file"
FINDING = "finding"
SYMBOLS_SHOWN = 12
MAX_EXPLANATION_CHARS = 1500
MIN_TEXT_CHARS = 10
MAX_NOTE_CHARS = 300
# Findings sent to the model per kind in one run, so the prompt and the quota stay small.
PER_KIND = 5


def clean_text(text: str, limit: int) -> str:
    """Model output as stored prose: no code blocks or markdown marks, one paragraph."""
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"(?m)^\s*#+\s*", "", text)
    text = re.sub(r"[*`]+", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        cut = text[:limit]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        text = cut[: end + 1] if end > limit // 2 else cut.rstrip() + "…"
    return text if len(text) >= MIN_TEXT_CHARS else ""


async def _store(
    session: AsyncSession,
    repo_id: int,
    kind: str,
    key: str,
    text: str,
    completion: Completion,
    fingerprint: str | None = None,
) -> None:
    statement = insert(AiNote).values(
        repo_id=repo_id,
        kind=kind,
        key=key,
        text=text,
        fingerprint=fingerprint,
        model=completion.model,
        tokens_in=completion.usage.tokens_in,
        tokens_out=completion.usage.tokens_out,
    )
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[AiNote.repo_id, AiNote.kind, AiNote.key],
            set_={
                "text": statement.excluded.text,
                "fingerprint": statement.excluded.fingerprint,
                "model": statement.excluded.model,
                "tokens_in": statement.excluded.tokens_in,
                "tokens_out": statement.excluded.tokens_out,
                "created_at": func.now(),
            },
        )
    )


# ---- one file -----------------------------------------------------------------------------------


async def explain_file(
    session: AsyncSession,
    llm: LLMClient,
    settings: Settings,
    user: User,
    repo_id: int,
    path: str,
) -> ExplainOut:
    """The explanation of one file, from the cache or, once, from the model.

    Needs the repository in the caller's own list (it costs a model call), like an analysis
    re-run. Model failures are raised as AppErrors and nothing is cached for them.
    """
    repo = await repos_service.get_linked_repo(session, user, repo_id)
    try:
        path = validate_repo_path(path)
    except InvalidPath as exc:
        raise AppError("invalid_path", str(exc), 422) from None
    node = await session.scalar(
        select(FileNode).where(FileNode.repo_id == repo.id, FileNode.path == path)
    )
    if node is None:
        raise AppError("not_found", "File not found.", 404)

    cached = await session.scalar(
        select(AiNote).where(AiNote.repo_id == repo.id, AiNote.kind == FILE, AiNote.key == path)
    )
    if cached is not None:
        return ExplainOut(
            path=path,
            explanation=cached.text,
            model=cached.model,
            cached=True,
            generated_at=cached.created_at,
        )

    content, truncated = await read_file_text(session, node, settings.explain_file_chars)
    if not content.strip():
        raise AppError("nothing_to_explain", "This file has no indexed text to explain.", 422)
    symbols = list(
        dict.fromkeys(
            await session.scalars(
                select(CodeChunk.symbol)
                .where(CodeChunk.file_id == node.id, CodeChunk.symbol.is_not(None))
                .order_by(CodeChunk.start_line)
            )
        )
    )[:SYMBOLS_SHOWN]
    facts = FileFacts(
        path=path,
        language=node.language,
        loc=node.loc,
        max_ccn=node.complexity,
        churn=node.churn,
        symbols=[s for s in symbols if s],
        truncated=truncated,
    )
    messages = build_explain_prompt(
        repo=RepoRef(repo.owner, repo.name, repo.commit_sha), facts=facts, content=content
    )
    completion = await llm.complete(messages)
    text = clean_text(completion.text, MAX_EXPLANATION_CHARS)
    if not text:
        logger.warning("file explanation came back unusable", extra={"repo_id": repo.id})
        raise AppError(
            "llm_unavailable", "The explanation could not be written. Please try again.", 503
        )
    await _store(session, repo.id, FILE, path, text, completion)
    await session.commit()
    stored = await session.scalar(
        select(AiNote.created_at).where(
            AiNote.repo_id == repo.id, AiNote.kind == FILE, AiNote.key == path
        )
    )
    return ExplainOut(
        path=path, explanation=text, model=completion.model, cached=False, generated_at=stored
    )


# ---- findings -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class FindingItem:
    key: str  # Stable across runs, for example "complexity:app/main.py"
    data: dict[str, object]  # The numbers sent to the model; never code, never a secret

    @property
    def fingerprint(self) -> str:
        raw = json.dumps(self.data, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode()).hexdigest()


async def collect_findings(session: AsyncSession, repo_id: int) -> list[FindingItem]:
    """The findings worth a note, read from the stored analysis, a few per kind.

    The risk report's `secrets` are deliberately not read.
    """
    result = await session.execute(
        select(Analysis.kind, Analysis.findings).where(Analysis.repo_id == repo_id)
    )
    rows: dict[AnalysisKind, Any] = {kind: findings for kind, findings in result.all()}

    def load[T: BaseModel](kind: AnalysisKind, model: type[T]) -> T | None:
        raw = rows.get(kind)
        if raw is None:
            return None
        try:
            return model.model_validate(raw)
        except ValidationError:
            return None

    items: list[FindingItem] = []
    complexity = load(AnalysisKind.COMPLEXITY, ComplexityReport)
    if complexity is not None:
        for f in complexity.flagged[:PER_KIND]:
            items.append(
                FindingItem(
                    f"complexity:{f.path}",
                    {
                        "type": "complexity",
                        "path": f.path,
                        "lines": f.loc,
                        "highest_function_complexity": f.max_ccn,
                        "flagged_for": list(f.reasons),
                        "function_limit": complexity.thresholds.function_ccn,
                        "file_line_limit": complexity.thresholds.file_lines,
                    },
                )
            )
    hotspots = load(AnalysisKind.HOTSPOTS, HotspotReport)
    if hotspots is not None:
        for h in hotspots.hotspots[:PER_KIND]:
            items.append(
                FindingItem(
                    f"hotspot:{h.path}",
                    {
                        "type": "hotspot",
                        "path": h.path,
                        "commits_in_window": h.churn,
                        "window_days": hotspots.churn_window_days,
                        "highest_function_complexity": h.max_ccn,
                        "score_0_to_1": round(h.score, 2),
                    },
                )
            )
    risk = load(AnalysisKind.RISK, RiskReport)
    if risk is not None:
        outdated = [d for d in risk.dependencies if d.status == "outdated"]
        for d in outdated[:PER_KIND]:
            items.append(
                FindingItem(
                    f"dependency:{d.manifest}:{d.name}",
                    {
                        "type": "outdated_dependency",
                        "name": d.name,
                        "ecosystem": d.ecosystem,
                        "declared": d.declared,
                        "latest": d.latest,
                        "major_versions_behind": d.majors_behind,
                    },
                )
            )
        for u in risk.untested_folders[:PER_KIND]:
            items.append(
                FindingItem(
                    f"untested:{u.folder}",
                    {
                        "type": "missing_tests",
                        "folder": u.folder,
                        "source_files": u.source_files,
                        "lines": u.loc,
                    },
                )
            )
    return items


def parse_notes(text: str, ids: list[str]) -> dict[str, str]:
    """`{id: note}` from the model's JSON reply. Unknown ids and unusable notes are dropped;
    anything that is not the expected JSON gives an empty result."""
    try:
        data = json.loads(text)
        entries = data["notes"]
    except (ValueError, KeyError, TypeError):
        return {}
    if not isinstance(entries, list):
        return {}
    found: dict[str, str] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        ident, note = entry.get("id"), entry.get("note")
        if ident in ids and ident not in found and isinstance(note, str):
            cleaned = clean_text(note, MAX_NOTE_CHARS)
            if cleaned:
                found[ident] = cleaned
    return found


async def generate_finding_notes(
    session: AsyncSession, repo_id: int, repo: RepoRef, llm: LLMClient
) -> int:
    """Write notes for findings that have none (or whose numbers changed), with one model
    call. Returns how many were written. Never raises for a model problem."""
    items = await collect_findings(session, repo_id)
    if not items:
        return 0
    existing = dict(
        (
            await session.execute(
                select(AiNote.key, AiNote.fingerprint).where(
                    AiNote.repo_id == repo_id, AiNote.kind == FINDING
                )
            )
        ).all()
    )
    todo = [i for i in items if existing.get(i.key) != i.fingerprint]
    if not todo:
        return 0
    ids = {f"n{index}": item for index, item in enumerate(todo, start=1)}
    payload = json.dumps(
        [{"id": ident, **item.data} for ident, item in ids.items()], separators=(",", ":")
    )
    try:
        completion = await llm.complete(
            build_notes_prompt(repo=repo, findings_json=payload), json_mode=True
        )
    except Exception as exc:
        logger.warning(
            "finding notes not written", extra={"repo_id": repo_id, "error": type(exc).__name__}
        )
        return 0
    notes = parse_notes(completion.text, list(ids))
    if not notes:
        logger.warning("finding notes reply unusable", extra={"repo_id": repo_id})
    for ident, note in notes.items():
        item = ids[ident]
        await _store(session, repo_id, FINDING, item.key, note, completion, item.fingerprint)
    await session.commit()
    return len(notes)


async def load_finding_notes(session: AsyncSession, repo: Repository) -> dict[str, str]:
    """`{finding key: note}` for the analysis response."""
    rows = await session.execute(
        select(AiNote.key, AiNote.text).where(AiNote.repo_id == repo.id, AiNote.kind == FINDING)
    )
    return {key: text for key, text in rows.all()}
