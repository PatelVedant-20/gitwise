"""Each model can be written and read back."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Analysis,
    AnalysisKind,
    ChatMessage,
    ChatSession,
    CodeChunk,
    DependencyEdge,
    FileNode,
    IngestionJob,
    JobStage,
    MessageRole,
    Repository,
    RepoStatus,
    RepoSummary,
    User,
)


async def test_user_repository_and_job_round_trip(
    db_session: AsyncSession, user: User, repo: Repository
) -> None:
    job = IngestionJob(repo_id=repo.id)
    db_session.add(job)
    await db_session.commit()

    saved_user = await db_session.get_one(User, user.id, populate_existing=True)
    assert saved_user.login == "octocat"
    assert saved_user.created_at.tzinfo is not None

    saved_repo = await db_session.get_one(Repository, repo.id, populate_existing=True)
    assert saved_repo.status is RepoStatus.QUEUED
    assert (saved_repo.size_kb, saved_repo.file_count, saved_repo.indexed_at) == (0, 0, None)

    saved_job = await db_session.get_one(IngestionJob, job.id, populate_existing=True)
    assert saved_job.stage is JobStage.QUEUED
    assert saved_job.progress == 0


async def test_file_edge_and_chunk_round_trip(
    db_session: AsyncSession, repo: Repository, file_node: FileNode
) -> None:
    edge = DependencyEdge(source_id=file_node.id, external_pkg="fastapi")
    chunk = CodeChunk(
        repo_id=repo.id,
        file_id=file_node.id,
        path=file_node.path,
        start_line=1,
        end_line=3,
        kind="function",
        content="def main(): ...",
    )
    db_session.add_all([edge, chunk])
    await db_session.commit()

    saved_file = await db_session.get_one(FileNode, file_node.id, populate_existing=True)
    assert (saved_file.path, saved_file.loc) == ("app/main.py", 0)

    saved_edge = await db_session.get_one(DependencyEdge, edge.id, populate_existing=True)
    assert (saved_edge.external_pkg, saved_edge.kind) == ("fastapi", "import")

    saved_chunk = await db_session.get_one(CodeChunk, chunk.id, populate_existing=True)
    assert (saved_chunk.start_line, saved_chunk.end_line) == (1, 3)
    assert saved_chunk.embedding is None


async def test_chat_summary_and_analysis_round_trip(
    db_session: AsyncSession, user: User, repo: Repository
) -> None:
    chat = ChatSession(user_id=user.id, repo_id=repo.id)
    db_session.add(chat)
    await db_session.flush()
    citations = [{"path": "app/main.py", "start_line": 1, "end_line": 3}]
    message = ChatMessage(
        session_id=chat.id, role=MessageRole.ASSISTANT, content="here", citations=citations
    )
    summary = RepoSummary(repo_id=repo.id, summary="An app.", run_steps=["install", "run"])
    analysis = Analysis(repo_id=repo.id, kind=AnalysisKind.RISK, findings={"items": [1]})
    db_session.add_all([message, summary, analysis])
    await db_session.commit()

    saved_message = await db_session.get_one(ChatMessage, message.id, populate_existing=True)
    assert saved_message.role is MessageRole.ASSISTANT
    assert saved_message.citations == citations

    saved_summary = await db_session.get_one(RepoSummary, repo.id, populate_existing=True)
    assert saved_summary.run_steps == ["install", "run"]
    assert saved_summary.stack is None

    saved_analysis = await db_session.get_one(Analysis, analysis.id, populate_existing=True)
    assert saved_analysis.kind is AnalysisKind.RISK
    assert saved_analysis.findings == {"items": [1]}
