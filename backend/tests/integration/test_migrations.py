"""Migrations apply, reverse and apply again on an empty database."""

import uuid

from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from alembic import command
from tests.conftest import TEST_DATABASE_URL, admin_execute, migrate, run_sync


async def table_names(url: str) -> set[str]:
    engine = create_async_engine(url, poolclass=NullPool)
    async with engine.connect() as connection:
        result = await connection.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        )
        names = set(result.scalars())
    await engine.dispose()
    return names


def test_migrations_round_trip() -> None:
    name = f"gitwise_scratch_{uuid.uuid4().hex[:8]}"
    url = make_url(TEST_DATABASE_URL).set(database=name).render_as_string(hide_password=False)
    run_sync(admin_execute(f'CREATE DATABASE "{name}"'))
    try:
        migrate(url, command.upgrade, "head")
        tables = run_sync(table_names(url))
        assert "code_chunks" in tables

        migrate(url, command.downgrade, "base")
        assert run_sync(table_names(url)) == {"alembic_version"}

        migrate(url, command.upgrade, "head")
        assert run_sync(table_names(url)) == tables
    finally:
        run_sync(admin_execute(f'DROP DATABASE "{name}" WITH (FORCE)'))
