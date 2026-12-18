"""Keeps one indexed snapshot per repository, so the 1 GB database cap is not exceeded.

See ADR-0010 for what happens to users' links and to anything attached to a snapshot.
"""

import logging

from sqlalchemy import Integer, delete, func, literal, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Repository, RepoStatus, UserRepo

logger = logging.getLogger("app.retention")

# Only snapshots nothing is working on. A queued or indexing row has a worker attached.
PRUNABLE = (RepoStatus.READY, RepoStatus.FAILED)


async def prune_older_snapshots(session: AsyncSession, current: Repository) -> int:
    """Delete the other snapshots of `current`'s repository. Returns how many went.

    Every user linked to a deleted snapshot is linked to `current` first, so nobody loses
    the repo from their list. Cascades remove the old files, chunks, edges and analyses.
    """
    older_ids = list(
        await session.scalars(
            select(Repository.id).where(
                func.lower(Repository.owner) == current.owner.lower(),
                func.lower(Repository.name) == current.name.lower(),
                Repository.id != current.id,
                Repository.status.in_(PRUNABLE),
            )
        )
    )
    if not older_ids:
        return 0

    # Re-point first, in one statement, then delete. If this fails nothing was removed.
    await session.execute(
        insert(UserRepo)
        .from_select(
            ["user_id", "repo_id", "created_at"],
            select(UserRepo.user_id, literal(current.id, Integer), func.min(UserRepo.created_at))
            .where(UserRepo.repo_id.in_(older_ids))
            .group_by(UserRepo.user_id),
        )
        .on_conflict_do_nothing()
    )
    await session.execute(delete(Repository).where(Repository.id.in_(older_ids)))
    await session.commit()
    logger.info("pruned older snapshots", extra={"repo_id": current.id, "pruned": len(older_ids)})
    return len(older_ids)
