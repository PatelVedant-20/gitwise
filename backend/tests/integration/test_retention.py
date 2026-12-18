import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Analysis,
    AnalysisKind,
    CodeChunk,
    FileNode,
    Repository,
    RepoStatus,
    User,
    UserRepo,
)
from app.services.retention import prune_older_snapshots


async def make_user(session: AsyncSession, github_id: int) -> User:
    user = User(github_id=github_id, login=f"u{github_id}")
    session.add(user)
    await session.flush()
    return user


async def make_snapshot(
    session: AsyncSession,
    sha: str,
    status: RepoStatus,
    users: list[User],
    owner: str = "pallets",
    name: str = "flask",
) -> Repository:
    repo = Repository(
        owner=owner, name=name, default_branch="main", commit_sha=sha * 40, status=status
    )
    session.add(repo)
    await session.flush()
    for user in users:
        session.add(UserRepo(user_id=user.id, repo_id=repo.id))
    node = FileNode(repo_id=repo.id, path="a.py", language="python", loc=1)
    session.add(node)
    await session.flush()
    session.add(
        CodeChunk(
            repo_id=repo.id,
            file_id=node.id,
            path="a.py",
            start_line=1,
            end_line=1,
            kind="module",
            content="x = 1",
        )
    )
    session.add(Analysis(repo_id=repo.id, kind=AnalysisKind.RISK, findings={}))
    await session.flush()
    return repo


async def count(session: AsyncSession, model: type, **where: object) -> int:
    query = select(func.count()).select_from(model)
    for column, value in where.items():
        query = query.where(getattr(model, column) == value)
    return await session.scalar(query) or 0


async def links(session: AsyncSession, repo_id: int) -> set[int]:
    rows = await session.scalars(select(UserRepo.user_id).where(UserRepo.repo_id == repo_id))
    return set(rows)


async def test_old_snapshot_is_deleted_and_every_link_moves(db_session: AsyncSession) -> None:
    a, b, c = [await make_user(db_session, i) for i in (1, 2, 3)]
    old = await make_snapshot(db_session, "a", RepoStatus.READY, [a, b])
    new = await make_snapshot(db_session, "b", RepoStatus.READY, [c])
    old_id = old.id

    assert await prune_older_snapshots(db_session, new) == 1

    assert await db_session.get(Repository, old_id) is None
    assert await links(db_session, new.id) == {a.id, b.id, c.id}
    # The old snapshot's files, chunks and analyses went with it.
    assert await count(db_session, FileNode, repo_id=old_id) == 0
    assert await count(db_session, CodeChunk, repo_id=old_id) == 0
    assert await count(db_session, Analysis, repo_id=old_id) == 0
    # The new snapshot is intact.
    assert await count(db_session, FileNode, repo_id=new.id) == 1
    assert await count(db_session, CodeChunk, repo_id=new.id) == 1


async def test_a_user_linked_to_both_keeps_one_link(db_session: AsyncSession) -> None:
    a = await make_user(db_session, 1)
    old = await make_snapshot(db_session, "a", RepoStatus.READY, [a])
    new = await make_snapshot(db_session, "b", RepoStatus.READY, [a])
    await prune_older_snapshots(db_session, new)
    assert await count(db_session, UserRepo, repo_id=new.id) == 1
    assert await db_session.get(Repository, old.id) is None


async def test_earliest_link_time_is_kept(db_session: AsyncSession) -> None:
    a = await make_user(db_session, 1)
    old = await make_snapshot(db_session, "a", RepoStatus.READY, [a])
    new = await make_snapshot(db_session, "b", RepoStatus.READY, [])
    original = await db_session.scalar(
        select(UserRepo.created_at).where(UserRepo.repo_id == old.id)
    )
    await prune_older_snapshots(db_session, new)
    moved = await db_session.scalar(select(UserRepo.created_at).where(UserRepo.repo_id == new.id))
    assert moved == original


@pytest.mark.parametrize("status", [RepoStatus.QUEUED, RepoStatus.INDEXING])
async def test_snapshots_a_worker_is_using_are_never_pruned(
    db_session: AsyncSession, status: RepoStatus
) -> None:
    a = await make_user(db_session, 1)
    busy = await make_snapshot(db_session, "a", status, [a])
    new = await make_snapshot(db_session, "b", RepoStatus.READY, [])
    assert await prune_older_snapshots(db_session, new) == 0
    assert await db_session.get(Repository, busy.id) is not None
    assert await links(db_session, new.id) == set()


async def test_failed_snapshots_are_pruned_too(db_session: AsyncSession) -> None:
    a = await make_user(db_session, 1)
    failed = await make_snapshot(db_session, "a", RepoStatus.FAILED, [a])
    new = await make_snapshot(db_session, "b", RepoStatus.READY, [])
    assert await prune_older_snapshots(db_session, new) == 1
    assert await db_session.get(Repository, failed.id) is None
    assert await links(db_session, new.id) == {a.id}


async def test_other_repositories_are_untouched(db_session: AsyncSession) -> None:
    a = await make_user(db_session, 1)
    other_name = await make_snapshot(db_session, "a", RepoStatus.READY, [a], name="django")
    other_owner = await make_snapshot(db_session, "a", RepoStatus.READY, [a], owner="someone")
    new = await make_snapshot(db_session, "b", RepoStatus.READY, [])
    assert await prune_older_snapshots(db_session, new) == 0
    assert await db_session.get(Repository, other_name.id) is not None
    assert await db_session.get(Repository, other_owner.id) is not None


async def test_matching_ignores_case(db_session: AsyncSession) -> None:
    a = await make_user(db_session, 1)
    old = await make_snapshot(db_session, "a", RepoStatus.READY, [a], owner="Pallets", name="Flask")
    new = await make_snapshot(db_session, "b", RepoStatus.READY, [])
    assert await prune_older_snapshots(db_session, new) == 1
    assert await db_session.get(Repository, old.id) is None


async def test_nothing_to_prune_is_a_no_op(db_session: AsyncSession) -> None:
    only = await make_snapshot(db_session, "a", RepoStatus.READY, [])
    assert await prune_older_snapshots(db_session, only) == 0
    assert await db_session.get(Repository, only.id) is not None


async def test_pruning_twice_is_safe(db_session: AsyncSession) -> None:
    a = await make_user(db_session, 1)
    await make_snapshot(db_session, "a", RepoStatus.READY, [a])
    new = await make_snapshot(db_session, "b", RepoStatus.READY, [])
    assert await prune_older_snapshots(db_session, new) == 1
    assert await prune_older_snapshots(db_session, new) == 0
    assert await links(db_session, new.id) == {a.id}
