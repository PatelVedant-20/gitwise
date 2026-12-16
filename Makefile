.PHONY: dev api web lint test migrate seed

dev:
	docker compose up -d --wait
	$(MAKE) -j2 api web

api:
	cd backend && uv run uvicorn app.main:create_app --factory --reload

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
