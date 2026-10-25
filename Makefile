.PHONY: up down test lint fmt migrate revision seed data trace import-traces backup-demo results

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

data: trace
	uv run python -m app.inventory.demo_data --force

# Реальная трасса KTH-SP2 (Parallel Workloads Archive); при ошибке загрузки или
# несовпадении контрольной суммы файл удаляется. Нужен доступ к www.cse/www.cs.huji.ac.il.
TRACE_URL ?= https://www.cse.huji.ac.il/labs/parallel/workload/l_kth_sp2/KTH-SP2-1996-2.1-cln.swf.gz
TRACE_FILE ?= data/traces/KTH-SP2-1996-2.1-cln.swf.gz
TRACE_SHA256 ?= 3e152f201fd2e96808a735bced6ea6eb0bb07fdc447689cafb0750d87b264c0b

trace:
	@mkdir -p data/traces
	@if [ ! -f $(TRACE_FILE) ]; then \
		curl -fsSL -A "Mozilla/5.0" -o $(TRACE_FILE) $(TRACE_URL) || { rm -f $(TRACE_FILE); echo "Не удалось скачать трассу"; exit 1; }; \
	fi
	@echo "$(TRACE_SHA256)  $(TRACE_FILE)" | sha256sum -c - || { rm -f $(TRACE_FILE); echo "Контрольная сумма трассы не совпала, файл удалён"; exit 1; }

# Загрузить трассы из data/traces в каталог (доступны в UI: «Каталог → Трассы»)
import-traces:
	uv run python -m app.inventory.import_traces

# Сценарий резервного копирования для защиты: full -> изменения -> incremental -> авария -> restore
backup-demo:
	uv run python -m app.backup.demo

# Таблицы, графики и раздел docs/results.md по завершённому эксперименту: make results ID=3
results:
	uv run python -m app.experiments.results $(ID)
