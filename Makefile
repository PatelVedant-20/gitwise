.PHONY: dev api worker web lint test migrate seed

# Windows has no prefork pool: run `make worker WORKER_POOL=solo` there.
WORKER_POOL ?= prefork

dev:
	docker compose up -d --wait
	$(MAKE) -j2 api web

api:
	cd backend && uv run uvicorn app.main:create_app --factory --reload

worker:
	cd backend && uv run celery -A app.workers.celery_app worker -Q ingest,analysis -l info --pool=$(WORKER_POOL)

web:
	cd frontend && pnpm dev

lint:
	cd backend && uv run ruff check . && uv run mypy app
	cd frontend && pnpm lint && pnpm typecheck

test:
	cd backend && uv run pytest

migrate:
	cd backend && uv run alembic upgrade head

seed:
	cd backend && uv run python -m app.db.seed
