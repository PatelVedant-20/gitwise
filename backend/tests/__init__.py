"""Test package. The environment is fixed here, before any app module reads settings."""

import os

from cryptography.fernet import Fernet

# Assigned, not setdefault: a developer's .env or shell must never leak into tests.
# DATABASE_URL points at the test database so the app's global engine can never
# touch development data, even if a test forgets to override get_db.
os.environ["ENV"] = "test"
os.environ["DATABASE_URL"] = os.getenv(
    "TEST_DATABASE_URL", "postgresql+asyncpg://gitwise:gitwise@localhost:5433/gitwise_test"
)
os.environ["REDIS_URL"] = os.getenv("TEST_REDIS_URL", "redis://localhost:6379/15")
os.environ["AUTH_SECRET"] = "test-secret-" + "0123456789abcdef" * 4
os.environ["FERNET_KEY"] = Fernet.generate_key().decode()
os.environ["GITHUB_TOKEN"] = ""
os.environ["CORS_ORIGINS"] = "http://localhost:3000"
# No test may reach a model provider, whatever keys the developer has in .env.
for name in (
    "GEMINI_API_KEY",
    "GROQ_API_KEY",
    "LLM_MODEL",
    "LLM_FALLBACK",
    "EMBED_MODEL",
    "RERANK_MODEL",
    "LANGFUSE_PUBLIC_KEY",
    "LANGFUSE_SECRET_KEY",
):
    os.environ[name] = ""
os.environ["RERANK_ENABLED"] = "false"
