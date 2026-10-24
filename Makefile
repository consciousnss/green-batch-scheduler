.PHONY: up down test lint fmt migrate revision seed data

COMPOSE ?= docker compose

up:
	$(COMPOSE) up -d --build
	$(COMPOSE) run --rm web alembic upgrade head

down:
	$(COMPOSE) down

test:
	uv run pytest

lint:
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy app tests

fmt:
	uv run ruff format .
	uv run ruff check --fix .

migrate:
	uv run alembic upgrade head

revision:
	uv run alembic revision --autogenerate -m "$(m)"

seed:
	uv run python -m app.auth.seed

data:
	@echo "TODO(M2): генератор демо-датасетов и загрузка SWF-трассы" && exit 1
