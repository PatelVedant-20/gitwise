"""ON DELETE CASCADE, exercised with SQL DELETE so the ORM plays no part."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.seed import seed
from app.models import ChatMessage, ChatSession, MessageRole, Repository, User

REPOSITORY_TABLES = [
    "ingestion_jobs",
    "file_nodes",
    "dependency_edges",
    "code_chunks",
    "repo_summaries",
    "analyses",
    "chat_sessions",
    "chat_messages",
]


async def count(session: AsyncSession, table: str) -> int:
    return (await session.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()


async def add_chat(session: AsyncSession, user_id: int, repo_id: int) -> None:
    chat = ChatSession(user_id=user_id, repo_id=repo_id)
    session.add(chat)
    await session.flush()
    session.add(ChatMessage(session_id=chat.id, role=MessageRole.USER, content="hi"))
    await session.flush()


async def test_deleting_a_repository_removes_everything_in_it(db_session: AsyncSession) -> None:
    await seed(db_session)
    ids = (await db_session.execute(text("SELECT user_id, id FROM repositories"))).one()
    await add_chat(db_session, ids.user_id, ids.id)
    for table in REPOSITORY_TABLES:
        assert await count(db_session, table) > 0, table

    await db_session.execute(text("DELETE FROM repositories WHERE id = :id"), {"id": ids.id})

    for table in REPOSITORY_TABLES:
        assert await count(db_session, table) == 0, table


async def test_deleting_a_user_removes_their_chat_sessions(
    db_session: AsyncSession, repo: Repository
) -> None:
    other = User(github_id=2, login="other")
    db_session.add(other)
    await db_session.flush()
    await add_chat(db_session, other.id, repo.id)

    await db_session.execute(text("DELETE FROM users WHERE id = :id"), {"id": other.id})

    assert await count(db_session, "chat_sessions") == 0
    assert await count(db_session, "chat_messages") == 0
    assert await count(db_session, "repositories") == 1
