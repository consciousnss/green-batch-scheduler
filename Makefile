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
	@echo "TODO(M1): тестовые пользователи 4 ролей и демо-данные" && exit 1

data:
	@echo "TODO(M2): генератор демо-датасетов и загрузка SWF-трассы" && exit 1
