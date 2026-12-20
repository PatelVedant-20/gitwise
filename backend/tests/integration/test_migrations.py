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


def test_user_repos_migration_backfills_existing_owners() -> None:
    name = f"gitwise_scratch_{uuid.uuid4().hex[:8]}"
    url = make_url(TEST_DATABASE_URL).set(database=name).render_as_string(hide_password=False)
    run_sync(admin_execute(f'CREATE DATABASE "{name}"'))
    try:
        migrate(url, command.upgrade, "2d4dd1fc5227")
        run_sync(
            execute_sql(
                url,
                "INSERT INTO users (github_id, login) VALUES (1, 'a'), (2, 'b');"
                "INSERT INTO repositories (user_id, owner, name, default_branch, commit_sha) "
                "SELECT id, 'o', 'n' || id, 'main', repeat('a', 40) FROM users WHERE github_id = 1;"
                "INSERT INTO repositories (user_id, owner, name, default_branch, commit_sha) "
                "VALUES (NULL, 'o', 'orphan', 'main', repeat('b', 40));",
            )
        )
        migrate(url, command.upgrade, "head")
        links = run_sync(fetch_scalar(url, "SELECT count(*) FROM user_repos"))
        assert links == 1  # The ownerless repo gets no link.

        migrate(url, command.downgrade, "2d4dd1fc5227")
        assert run_sync(fetch_scalar(url, "SELECT count(*) FROM repositories")) == 2
    finally:
        run_sync(admin_execute(f'DROP DATABASE "{name}" WITH (FORCE)'))


def test_tsv_migration_backfills_existing_chunks_and_reverses() -> None:
    before, after = "g7c9e1f25478", "h8d0f2a36589"
    name = f"gitwise_scratch_{uuid.uuid4().hex[:8]}"
    url = make_url(TEST_DATABASE_URL).set(database=name).render_as_string(hide_password=False)
    run_sync(admin_execute(f'CREATE DATABASE "{name}"'))
    parts = "SELECT count(*) FROM code_chunks WHERE tsv @@ plainto_tsquery('simple', '{}')"
    try:
        migrate(url, command.upgrade, before)
        run_sync(
            execute_sql(
                url,
                "INSERT INTO repositories (owner, name, default_branch, commit_sha) "
                "VALUES ('o', 'n', 'main', repeat('a', 40));"
                "INSERT INTO file_nodes (repo_id, path, language, loc) "
                "SELECT id, 'src/auth.py', 'python', 1 FROM repositories;"
                "INSERT INTO code_chunks (repo_id, file_id, path, start_line, end_line, kind, "
                "content) SELECT repo_id, id, path, 1, 1, 'window', 'return bcrypt.hash(pw)' "
                "FROM file_nodes",
            )
        )
        assert run_sync(fetch_scalar(url, parts.format("bcrypt"))) == 0  # The old behaviour

        migrate(url, command.upgrade, after)
        for word in ("bcrypt", "hash", "auth", "bcrypt.hash"):
            assert run_sync(fetch_scalar(url, parts.format(word))) == 1, word  # Backfilled
        indexes = "SELECT count(*) FROM pg_indexes WHERE indexname = 'ix_code_chunks_tsv'"
        assert run_sync(fetch_scalar(url, indexes)) == 1

        migrate(url, command.downgrade, before)
        assert run_sync(fetch_scalar(url, parts.format("bcrypt"))) == 0
        assert run_sync(fetch_scalar(url, parts.format("bcrypt.hash"))) == 1
        assert run_sync(fetch_scalar(url, indexes)) == 1
    finally:
        run_sync(admin_execute(f'DROP DATABASE "{name}" WITH (FORCE)'))


async def execute_sql(url: str, statements: str) -> None:
    engine = create_async_engine(url, poolclass=NullPool)
    async with engine.begin() as connection:
        for statement in filter(None, (part.strip() for part in statements.split(";"))):
            await connection.execute(text(statement))
    await engine.dispose()


async def fetch_scalar(url: str, query: str) -> int:
    engine = create_async_engine(url, poolclass=NullPool)
    async with engine.connect() as connection:
        value = (await connection.execute(text(query))).scalar_one()
    await engine.dispose()
    return int(value)
