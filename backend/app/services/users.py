from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import SessionClaims
from app.models import User


async def get_or_create_user(session: AsyncSession, claims: SessionClaims) -> User:
    """Find the user by GitHub id, creating the row on first sight.

    The insert uses ON CONFLICT DO NOTHING so two first requests racing each other
    both end up with the same row. Login and avatar follow what GitHub reports.
    """
    user = await session.scalar(select(User).where(User.github_id == claims.github_id))
    if user is None:
        await session.execute(
            insert(User)
            .values(github_id=claims.github_id, login=claims.login, avatar_url=claims.avatar_url)
            .on_conflict_do_nothing(index_elements=[User.github_id])
        )
        user = await session.scalar(select(User).where(User.github_id == claims.github_id))
        assert user is not None
    elif user.login != claims.login or user.avatar_url != claims.avatar_url:
        user.login = claims.login
        user.avatar_url = claims.avatar_url
    await session.commit()
    return user
