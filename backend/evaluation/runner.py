"""Runs the questions of one evaluation repository through the app's own retrieval and prompt.

What is reused as it is: the file filters, the chunker, the embedding policy and the embedding
stage that fills the index; hybrid search; the reranker; the prompt builder; the model client
with its throttle. What is replaced: the database (a scratch one named `*_eval`), Redis (its own
database, never the app's), and the two provider objects, which are wrapped so every real
result is cached and counted (evaluation/providers.py).

Left out on purpose: the repository summary, the architecture groups and the risk report. They
cost model requests and are not part of what the questions measure; a chat in the product sees
a summary in its prompt and the evaluation does not. The report says so.
"""

import asyncio
import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from alembic.config import Config
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from alembic import command
from app.core.config import Settings
from app.core.errors import AppError
from app.models import CodeChunk, Repository, RepoStatus
from app.services.chat import ChatStart, prepare
from app.services.download import repo_snapshot
from app.services.embed_policy import apply_embedding_policy
from app.services.embedding_stage import embed_pending, embedding_text
from app.services.embeddings import EmbeddingProvider
from app.services.filters import FilterStats, SourceText, iter_source_files
from app.services.job_events import SessionMaker
from app.services.languages import grammar_for_path, language_for_path
from app.services.llm import LLMClient
from app.services.parser import Chunk, chunk_file, parse_text
from app.services.prompts import RepoRef
from app.services.rerank import Scorer, load_scorer
from app.services.store import IndexWriter, clear_index
from app.services.throttle import Throttle, ThrottleError
from evaluation.budget import BudgetExceeded, EvalSettings, Ledger, Plan, RunMeter, RunPaused
from evaluation.cache import JsonCache, digest
from evaluation.checkout import read_tree
from evaluation.providers import QUERY_TASK, CachedCompleter, CachedEmbedder
from evaluation.questions import Question, QuestionSet
from evaluation.repos import EvalRepo
from evaluation.scoring import OFF, ON, Answer

logger = logging.getLogger("evaluation.runner")

RERANK_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"  # The model ADR-0013 chose
EVAL_DATABASE_SUFFIX = "_eval"
EVAL_REDIS_DB = 13
# 0 is the app and its workers (and the paused jobs); 14 is the timing scripts; 15 is the tests.
FORBIDDEN_REDIS_DBS = frozenset({0, 14, 15})
DEFAULT_DATABASE_URL = "postgresql+asyncpg://gitwise:gitwise@localhost:5433/gitwise_eval"
DEFAULT_REDIS_URL = f"redis://localhost:6379/{EVAL_REDIS_DB}"
ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"
# A model call may wait this long for a free slot, which rides out a per-minute limit. A
# daily limit is longer than this, so it pauses the run instead.
GENERATION_WAIT_SECONDS = 75.0
# The cross-encoder is slow on a CPU; a timeout would silently keep the search order and the
# "reranker on" figures would describe the wrong thing.
RERANK_TIMEOUT_SECONDS = 120.0

QUOTA_WARNING = (
    "The provider quota is account-wide. The evaluation counts what it sends itself, but it\n"
    "cannot see what your dev app or paused import jobs send with the same key. If any of\n"
    "them wake up while this runs, together they can pass the free limit and the run will\n"
    "pause. Cancel or finish those jobs first."
)


def check_scratch(database_url: str, redis_url: str) -> None:
    """Refuse a database or Redis that belongs to the app, the tests or the timing scripts."""
    database = make_url(database_url).database or ""
    if not database.endswith(EVAL_DATABASE_SUFFIX):
        raise SystemExit(
            f"The evaluation writes to its own database, whose name ends in "
            f"{EVAL_DATABASE_SUFFIX!r}; refusing {database!r}."
        )
    path = urlparse(redis_url).path.lstrip("/")
    db = int(path) if path.isdigit() else 0
    if db in FORBIDDEN_REDIS_DBS:
        raise SystemExit(
            f"Refusing Redis database {db}: 0 is the app, its workers and their paused jobs, "
            f"14 and 15 are the timing scripts and the tests. Use database {EVAL_REDIS_DB}."
        )


def prepare_database(database_url: str) -> None:
    """Create the scratch database if it is missing and bring it up to the current schema.
    Not for use inside an event loop (the migration starts its own)."""

    async def create() -> None:
        url = make_url(database_url)
        admin = create_async_engine(
            url.set(database="postgres"), poolclass=NullPool, isolation_level="AUTOCOMMIT"
        )
        async with admin.connect() as connection:
            found = await connection.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": url.database}
            )
            if found.scalar() is None:
                await connection.execute(text(f'CREATE DATABASE "{url.database}"'))
        await admin.dispose()

    def migrate() -> None:
        config = Config(str(ALEMBIC_INI), attributes={"configure_logger": False})
        config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
        command.upgrade(config, "head")

    with ThreadPoolExecutor(max_workers=1) as executor:
        executor.submit(asyncio.run, create()).result()
        executor.submit(migrate).result()


def settings_for(base: Settings, setting: str) -> Settings:
    """The app settings for one setting. One model only: a fallback would mix two models into
    one set of answers, so a limit pauses the run instead."""
    update: dict[str, Any] = {"llm_fallback": "", "rerank_enabled": False, "rerank_model": ""}
    if setting == ON:
        update.update(
            rerank_enabled=True,
            rerank_model=RERANK_MODEL,
            rerank_timeout_seconds=RERANK_TIMEOUT_SECONDS,
        )
    return base.model_copy(update=update)


def build_maker(database_url: str) -> SessionMaker:
    engine = create_async_engine(database_url)
    return async_sessionmaker(engine, expire_on_commit=False)


@dataclass
class Collected:
    answers: int = 0  # Stored by this run
    reused: int = 0  # Already stored by an earlier run
    failed: list[str] = field(default_factory=list)


def tree_key(repo: EvalRepo) -> str:
    return digest({"repo": repo.name, "sha": repo.sha})


def answer_key(repo: EvalRepo, settings: Settings, question: Question, setting: str) -> str:
    """What decides a stored answer: the repository commit, the question, the setting and the
    models and retrieval sizes that were in force."""
    return digest(
        {
            "v": 1,
            "repo": repo.name,
            "sha": repo.sha,
            "setting": setting,
            "question": question.question,
            "llm": settings.llm_model,
            "embed": settings.embed_model,
            "rerank": RERANK_MODEL if setting == ON else "",
            "top_n": settings.rerank_top_n,
            "candidates": settings.rerank_candidates,
        }
    )


def stored_answers(
    cache: JsonCache, repo: EvalRepo, questions: QuestionSet, settings: Settings, setting: str
) -> dict[str, Answer]:
    found: dict[str, Answer] = {}
    for question in questions.questions:
        stored = cache.get(answer_key(repo, settings, question, setting))
        if stored is not None:
            found[question.id] = Answer.from_json(stored)
    return found


def stored_tree(cache: JsonCache, repo: EvalRepo) -> dict[str, int] | None:
    stored = cache.get(tree_key(repo))
    return {str(k): int(v) for k, v in stored.items()} if isinstance(stored, dict) else None


def _chunks_of(source: SourceText) -> list[Chunk]:
    try:
        grammar = grammar_for_path(source.path)
        tree = parse_text(grammar, source.text) if grammar is not None else None
        return chunk_file(source.path, source.text, tree)
    except Exception:  # One bad file never stops the run; the app falls back the same way
        return chunk_file("fallback.txt", source.text)


Snapshot = Callable[..., AbstractAsyncContextManager[Path]]
ScorerLoader = Callable[[Settings], Scorer | None]


class Runner:
    def __init__(
        self,
        repo: EvalRepo,
        questions: QuestionSet,
        settings: Settings,
        ev: EvalSettings,
        maker: SessionMaker,
        *,
        inner_embedder: EmbeddingProvider | None,
        inner_completer: Any | None,
        throttle: Throttle | None = None,
        snapshot: Snapshot = repo_snapshot,
        scorer_loader: ScorerLoader | None = None,
    ) -> None:
        self.repo = repo
        self.questions = questions
        self.settings = settings
        self.ev = ev
        self.maker = maker
        self._snapshot = snapshot
        self._scorer_loader = scorer_loader or (lambda cfg: load_scorer(cfg, wait=True))
        self.meter = RunMeter(ev)
        self.ledger = Ledger(ev.cache_dir)
        self.answers = JsonCache(ev.cache_dir, "answers")
        self.trees = JsonCache(ev.cache_dir, "trees")
        self.embedder = CachedEmbedder(
            inner_embedder,
            JsonCache(ev.cache_dir, "embeddings"),
            settings.embed_model,
            self.meter,
            self.ledger,
        )
        self.completer = CachedCompleter(
            inner_completer, JsonCache(ev.cache_dir, "generations"), self.meter, self.ledger
        )
        self.llm = LLMClient(
            settings=settings_for(settings, OFF), throttle=throttle, completer=self.completer
        )
        self.repo_id: int | None = None

    # ---- keys -----------------------------------------------------------------------

    def tree_key(self) -> str:
        return tree_key(self.repo)

    def answer_key(self, question: Question, setting: str) -> str:
        return answer_key(self.repo, self.settings, question, setting)

    def stored_answers(self, setting: str) -> dict[str, Answer]:
        return stored_answers(self.answers, self.repo, self.questions, self.settings, setting)

    def stored_tree(self) -> dict[str, int] | None:
        return stored_tree(self.trees, self.repo)

    # ---- the index --------------------------------------------------------------------

    async def ensure_indexed(self) -> int:
        """Download, chunk and store the repository once. Later calls find it already there."""
        async with self.maker() as session:
            row = await session.scalar(
                select(Repository).where(
                    Repository.owner == self.repo.owner,
                    Repository.name == self.repo.short,
                    Repository.commit_sha == self.repo.sha,
                )
            )
            ready = row is not None and row.status == RepoStatus.READY
            if ready and self.stored_tree() is not None:
                assert row is not None
                self.repo_id = row.id
                return row.id
            if row is None:
                row = Repository(
                    owner=self.repo.owner,
                    name=self.repo.short,
                    default_branch="HEAD",
                    commit_sha=self.repo.sha,
                    status=RepoStatus.INDEXING,
                )
                session.add(row)
                await session.flush()
            elif not ready:
                await clear_index(session, row.id)
            async with self._snapshot(
                self.repo.owner, self.repo.short, self.repo.sha, self.settings
            ) as root:
                self.trees.put(self.tree_key(), read_tree(root))
                if not ready:
                    writer = IndexWriter(session, row.id)
                    for source in iter_source_files(root, FilterStats()):
                        await writer.add(
                            source, language_for_path(source.path), _chunks_of(source), []
                        )
                    await writer.flush()
            if not ready:
                await apply_embedding_policy(session, row.id, self.settings)
                row.status = RepoStatus.READY
                row.file_count = len(self.stored_tree() or {})
            await session.commit()
            self.repo_id = row.id
            return row.id

    async def pending_texts(self) -> list[str]:
        """The texts the embedding stage would still send, as it would send them."""
        assert self.repo_id is not None
        async with self.maker() as session:
            rows = await session.execute(
                select(CodeChunk.path, CodeChunk.symbol, CodeChunk.content).where(
                    CodeChunk.repo_id == self.repo_id,
                    CodeChunk.embedding.is_(None),
                    CodeChunk.keyword_only.is_(False),
                )
            )
            return [embedding_text(r.path, r.symbol, r.content) for r in rows]

    async def embed_documents(self) -> None:
        assert self.repo_id is not None
        async with self.maker() as session:
            await embed_pending(
                session,
                self.repo_id,
                self.embedder,
                batch_size=self.settings.embed_batch_size,
                model=self.settings.embed_model,
            )

    # ---- the plan -----------------------------------------------------------------------

    async def plan(self, settings_to_run: list[str]) -> Plan:
        """What a real run would send, with everything already cached taken out."""
        await self.ensure_indexed()
        texts = list(dict.fromkeys(await self.pending_texts()))
        queries = [q.question for q in self.questions.questions]
        send = self.embedder.uncached(texts) + self.embedder.uncached(queries, QUERY_TASK)
        cached = self.embedder.cached(texts) + self.embedder.cached(queries, QUERY_TASK)
        todo = stored = 0
        for setting in settings_to_run:
            have = self.stored_answers(setting)
            stored += len(have)
            todo += len(self.questions.questions) - len(have)
        return Plan(
            embed_texts=send,
            cached_embed_texts=cached,
            gen_requests=todo,
            cached_gen_requests=stored,
        )

    # ---- the questions --------------------------------------------------------------------

    async def _generate(self, messages: Any) -> tuple[str, str, int, int]:
        try:
            stream = self.llm.complete_stream(messages, wait=GENERATION_WAIT_SECONDS)
            text_ = "".join([piece async for piece in stream])
        except AppError as error:
            cause = error.__cause__
            if isinstance(cause, RunPaused | BudgetExceeded):
                raise cause from error
            if error.code == "llm_rate_limited":
                reason = "model limit reached"
                if isinstance(cause, ThrottleError) and cause.bucket:
                    reason += f" ({cause.bucket})"
                raise RunPaused(reason, float(error.headers.get("Retry-After", "60"))) from error
            raise
        return text_, stream.model or "", stream.usage.tokens_in, stream.usage.tokens_out

    async def ask(self, question: Question, setting: str, scorer: Scorer | None) -> Answer:
        """One question under one setting. A stored answer is returned without any call."""
        key = self.answer_key(question, setting)
        stored = self.answers.get(key)
        if stored is not None:
            return Answer.from_json(stored)
        assert self.repo_id is not None
        config = settings_for(self.settings, setting)
        # Embedded here, not inside `prepare`, which would answer from words alone on a
        # quota stop and quietly score a different pipeline.
        await self.embedder.embed_query(question.question)
        start = ChatStart(
            repo=RepoRef(self.repo.owner, self.repo.short, self.repo.sha),
            repo_id=self.repo_id,
            session_id=0,
            question=question.question,
            history=[],
            summary=None,
        )
        retrieved = await prepare(start, self.maker, self.embedder, config, scorer)
        answer_text, model, tokens_in, tokens_out = await self._generate(retrieved.prompt.messages)
        answer = Answer(
            question_id=question.id,
            setting=setting,
            answer=answer_text,
            model=model,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            selected_files=[c.hit.hit.path for c in retrieved.ranked.chunks],
            candidate_files=[f.hit.path for f in retrieved.fused],
            prompt_files=[i.path for i in retrieved.prompt.included],
            reranked=retrieved.ranked.reranked,
        )
        self.answers.put(key, answer.to_json())
        return answer

    async def collect(
        self, settings_to_run: list[str], progress: Callable[[str], None] | None = None
    ) -> Collected:
        """Answer every question under every setting, one question at a time under both, so a
        pause leaves pairs that can be compared. Raises RunPaused or BudgetExceeded when a
        limit is reached; everything finished by then is stored."""
        # The reranker is checked first: a missing model must stop the run before any quota is
        # spent, not after the embeddings are bought.
        scorers: dict[str, Scorer | None] = {OFF: None}
        if ON in settings_to_run:
            loaded = await asyncio.to_thread(self._scorer_loader, settings_for(self.settings, ON))
            if loaded is None:
                raise SystemExit(
                    "The reranker could not be loaded, so 'rerank-on' cannot run. "
                    "Install it with `uv sync --extra rerank` (the model is a 90 MB download)."
                )
            scorers[ON] = loaded
        await self.ensure_indexed()
        await self.embed_documents()
        result = Collected()
        for question in self.questions.questions:
            for setting in settings_to_run:
                already = self.answers.has(self.answer_key(question, setting))
                try:
                    await self.ask(question, setting, scorers[setting])
                except (RunPaused, BudgetExceeded):
                    raise
                except Exception as error:
                    result.failed.append(
                        f"{question.id} {setting}: {type(error).__name__}: {error}"
                    )
                    logger.warning("question failed", exc_info=True)
                    continue
                if already:
                    result.reused += 1
                else:
                    result.answers += 1
                if progress is not None:
                    progress(
                        f"{question.id} {setting}: {'stored earlier' if already else 'answered'}"
                    )
        return result
