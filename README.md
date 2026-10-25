# green-batch-scheduler

Курсовая работа по дисциплине «Экология данных»: «Система энергоориентированного планирования
пакетной обработки данных вычислительного кластера».

Веб-система: инвентаризация данных кластера, симуляция исполнения пакетных заданий при разных
стратегиях планирования (S0–S4), расчёт токсичности вычислений и данных (шкалы Харрингтона,
интегральный индекс), поиск избыточности, жизненный цикл данных и резервное копирование.

## Стек

Python 3.13, uv, FastAPI, SQLAlchemy 2 (async) + Alembic, PostgreSQL 17, Redis 7, Celery (+ beat),
Jinja2 + HTMX + Alpine.js + Tailwind (daisyUI), ECharts, SimPy, boto3 (S3 API), argon2-cffi,
cryptography. Запуск — Docker Compose (web, worker, beat, postgres, redis).

## Быстрый старт

```bash
cp .env.example .env        # задать SECRET_KEY, SEED_PASSWORD, при необходимости FERNET_KEY и BACKUP_KEY
make up                     # собрать и поднять стек, применить миграции
make seed                   # тестовые пользователи четырёх ролей, справочники, метрики
make data                   # (необязательно) демо-данные и трасса KTH-SP2
make import-traces          # загрузить трассы из data/traces в каталог
```

Приложение: http://localhost:8000 . Проверка состояния: `/health`.

Для локальной разработки без Docker: `uv sync`, затем `uv run ...` (нужны Postgres и Redis,
адреса — в `DATABASE_URL`, `REDIS_URL`).

## Роли и сценарий демонстрации

Пользователи `owner`, `planner`, `admin`, `auditor` (пароль — `SEED_PASSWORD`).

| Роль | Что делает |
|---|---|
| owner | владелец данных: свои объекты каталога, заявки |
| planner | эксперименты и симуляции, правила хранения, заявки на удаление |
| admin | резервные копии, исполнение удаления, пользователи, журнал |
| auditor | дашборд и отчёты (CSV, печатная версия), журнал аудита — только чтение |

Порядок для защиты: каталог данных → избыточность (`/redundancy`) → профиль узла и тариф
(`/costs`) → эксперимент S0–S4 (`/experiments`) с блоком чувствительности и выгрузками →
жизненный цикл (`/lifecycle`) → резервные копии (`/backups`, под admin) → дашборд (`/`) и отчёты
(`/reports`, под auditor).

## Команды

| Команда | Назначение |
|---|---|
| `make up` / `make down` | поднять / остановить стек |
| `make migrate` | `alembic upgrade head` (локально) |
| `make revision m="..."` | новая миграция |
| `make seed` | пользователи, справочники, метрики по умолчанию |
| `make data` | демо-данные каталога + загрузка трассы |
| `make trace` | скачать трассу KTH-SP2 (проверка SHA-256) |
| `make import-traces` | загрузить трассы из `data/traces` в каталог |
| `make backup-demo` | сценарий full → изменения → incremental → авария → restore |
| `make results ID=<id>` | CSV, SVG и раздел `docs/results.md` по завершённому эксперименту |
| `make test` | pytest (нужны Postgres и Redis) |
| `make lint` | ruff check, ruff format --check, mypy |
| `make fmt` | автоформатирование |

## Структура

`app/<модуль>/` — auth, audit, catalog, inventory, redundancy, simulator, scheduling, experiments,
toxicity, costs, lifecycle, backup, reports, web, core (внутри: `models`, `schemas`, `service`,
`router`, `tasks`, `templates`). Тесты зеркально в `tests/<модуль>/`. Доменная логика
(симулятор, стратегии, метрики, анализ чувствительности) — чистые функции без БД и HTTP.

Документация: `docs/requirements.md` (требования и охват), `docs/architecture.md`,
`docs/simulator.md`, `docs/metrics.md`, `docs/theory-notes.md`, `docs/roadmap.md`,
`docs/adr/` (решения), `docs/results.md` (результаты экспериментов), `docs/screenshots.md`
(чек-лист скриншотов для пояснительной записки).

## Переменные окружения

См. `.env.example`. Основные: `DATABASE_URL`, `REDIS_URL`, `SECRET_KEY`, `SEED_PASSWORD`,
`SESSION_HTTPS_ONLY` (включить за TLS), `LOGIN_RATE_LIMIT_ENABLED`, `FERNET_KEY` (шифрование
секретов подключений), `BACKUP_KEY` (AES-256-GCM для копий, 32 байта в base64), `BACKUP_TARGET`
(`local`/`s3`), `BACKUP_DIR`, `BACKUP_KEEP_CHAINS`, `DELETE_REQUIRES_BACKUP`, `DATASETS_DIR`,
`DARK_DATA_DAYS`. Секреты в git не попадают.

## Тесты

`make test` — юнит и интеграционные тесты (отдельная БД `*_test`), `make lint` — стиль и типы
(mypy strict для `simulator`, `scheduling`, `toxicity`). Отдельно: эталонный расчёт симулятора
(`tests/simulator/test_reference_scenario.py`), полный сценарий резервного копирования
(`tests/backup/test_service.py`), обход всех маршрутов на защиту входом и CSRF
(`tests/web/test_security_sweep.py`).

## Известные ограничения

- Удельные показатели (мощности узла, тарифы, коэффициент CO₂, PUE) и опорные значения метрик —
  настраиваемые экспертные заглушки с пометкой TODO, не измерения; абсолютные кВт·ч, рубли и
  кг CO₂ нельзя переносить на реальный кластер, корректно сравнение стратегий между собой.
- Без `BACKUP_KEY` копии не создаются, а метрика `d_unbacked_share` равна 1,0 (копий нет).
- Резервное копирование — логическое (CSV по таблицам через `COPY`), инкременты на уровне таблиц
  и файлов (ADR-0013); восстановление — в отдельную БД и каталог.
- Метрики Kepler / Prometheus, k3s-стенд и Helm-чарт не входят в основной объём (M9, опционально).
