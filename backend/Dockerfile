FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 PYTHONUNBUFFERED=1 PATH="/app/.venv/bin:$PATH"

# Dependencies first, so code changes do not reinstall them.
# The local reranker (torch, about 0.9 GB more) is opt-in: --build-arg RERANK=true
ARG RERANK=false
COPY pyproject.toml uv.lock .python-version ./
RUN if [ "$RERANK" = "true" ]; then EXTRA="--extra rerank"; fi; \
    uv sync --frozen --no-dev --no-install-project $EXTRA

COPY . .

# One image for both processes; compose picks the command.
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
