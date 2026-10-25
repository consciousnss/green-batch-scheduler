# Архитектура

Модульный монолит: одна кодовая база и один Docker-образ, три процесса (web, worker,
beat) и хранилища. Микросервисы не нужны: одна команда, один домен, объём курсовой (ADR-0001).

## Компоненты

```
Браузер ──HTTP──▶ web (FastAPI + Jinja2/HTMX)
                    │            │
                    ▼            ▼
                  Redis ◀──── worker (Celery) ────▶ PostgreSQL
                    ▲            │      ▲
                  beat           │      └── web тоже пишет в PostgreSQL
                                 ▼
          источники данных (каталог/S3 датасетов, SWF-трассы, опц. Prometheus)
          хранилище копий (локальный каталог или SeaweedFS S3)
```

| Контейнер | Образ | Назначение |
|---|---|---|
| `web` | app | HTTP: HTML-страницы и REST API (`/api/v1`), сессии, RBAC |
| `worker` | app | Celery: прогоны симуляций, сканирование источников, расчёт метрик, бэкап/восстановление, retention |
| `beat` | app | Расписание: ночной бэкап, ежедневный снимок метрик, проверка retention |
| `postgres` | postgres:17 | Основная БД (`summarize_wal=on` для инкрементального бэкапа) |
| `redis` | redis:7 | Брокер и результаты Celery, прогресс прогонов, кэш дашборда, rate-limit логина |
| `s3` (опц.) | chrislusf/seaweedfs (`weed mini`) | S3-бакеты `datasets` и `backups` |

Почему симуляции в воркере: прогон трассы на десятки тысяч заданий занимает от секунд до
минут и не должен блокировать HTTP. Прогресс пишется в Redis, UI опрашивает его через HTMX.

## Модули (`app/`)

| Модуль | Ответственность | Ключевые сущности/классы |
|---|---|---|
| `core` | Конфиг (pydantic-settings), сессии БД, ошибки, шифрование, часы | `Settings`, `AppError`, `Crypto`, `Clock` |
| `auth` | Пользователи, роли, argon2id, сессии, RBAC-зависимости, CSRF | `User`, `Role`, `require_role()` |
| `audit` | Журнал изменений (события SQLAlchemy) и журнал доступа | `ChangeLog`, `AccessLog` |
| `catalog` | CRUD: датасеты, задания, узлы, профили мощности, тарифы; поиск/сортировка | `Dataset`, `Job`, `NodeProfile`, `Tariff` |
| `inventory` | Подключение источников, сбор метаданных, SHA-256 | `SourceConnector` (интерфейс), `FsSource`, `S3Source`, `SwfTraceSource`, `PrometheusSource` |
| `redundancy` | Дубликаты, версии, тёмные данные, избыточные вычисления | `RedundancyReport` |
| `simulator` | Дискретно-событийная модель кластера (SimPy), без БД | `Cluster`, `Node`, `PowerModel`, `TariffModel`, `SimResult` |
| `scheduling` | Стратегии планирования | `Scheduler` (интерфейс), `FifoScheduler`, `EasyBackfill`, `PowerOff`, `Consolidating`, `TimeShift` |
| `experiments` | Наборы прогонов, сравнение стратегий, сохранение результатов | `Experiment`, `Run` |
| `toxicity` | Метрики, нормировка Харрингтона, веса, индекс, рекомендации | `MetricDef`, `IndexCalculator`, `Recommendation` |
| `costs` | Стоимость и энергия хранения и вычислений по удельным показателям | `StorageCostModel` |
| `lifecycle` | Правила retention, архивирование, заявки на удаление | `RetentionRule`, `DeletionRequest` |
| `backup` | Полное/инкрементальное копирование, манифесты, проверка, восстановление | `BackupTarget` (интерфейс), `LocalTarget`, `S3Target`, `Manifest` |
| `reports` | Дашборд, статистика, снимки метрик, выгрузка CSV/PDF | `MetricSnapshot` |
| `web` | Роутеры страниц, шаблоны, меню, «Об авторе», страницы ошибок | — |

Правило зависимостей: `simulator`, `scheduling`, `toxicity` (расчётное ядро) не импортируют
FastAPI, SQLAlchemy и Celery. Их вызывает `experiments.service`/`tasks`.

### Ключевые интерфейсы

```python
class SourceConnector(Protocol):
    kind: str
    def test_connection(self) -> None: ...              # бросает SourceUnavailable
    def count(self) -> int | None: ...                   # для прогресса; None — неизвестно (S3)
    def scan(self) -> Iterator[ObjectMeta]: ...          # path, name, type, size, owner, ctime, mtime, atime, sha256, category

# SwfTraceSource не реализует SourceConnector: он выдаёт задания (parse() → ParsedTrace), а не объекты.
# FsSource принимает только каталоги внутри DATASETS_DIR (защита от сканирования произвольных путей).

class Scheduler(Protocol):
    name: str
    def on_event(self, state: ClusterState, event: SimEvent) -> list[Action]: ...
    # Action: Start(job, nodes) | PowerOff(node) | PowerOn(node) | Hold(job, until)

class BackupTarget(Protocol):
    def put(self, key: str, src: Path) -> None: ...
    def get(self, key: str, dst: Path) -> None: ...
    def list(self, prefix: str) -> list[str]: ...
```

## Модель данных (PostgreSQL, схемы)

| Схема | Таблицы |
|---|---|
| `auth` | `users` (login, password_hash, role, is_active, created_at), `roles` |
| `catalog` | `sources` (kind, params_encrypted), `datasets` (name, type, category, size_bytes, owner_id, created_at, modified_at, accessed_at, sha256, path, version_of_id, status), `jobs` (external_id, owner_id, submit_ts, runtime_s, procs, requested_time_s, deadline_ts, deferrable, input_dataset_ids, command_hash), `node_profiles` (cores, p_idle_w, p_max_w, p_off_w, boot_s, shutdown_s, source), `tariffs` (zones JSON, rub_per_kwh, co2_kg_per_kwh, source), `traces` (name, format, jobs_count, sha256) |
| `sim` | `experiments` (trace_id, cluster config, seed, strategies[], created_by), `runs` (experiment_id, strategy, status, started_at, finished_at), `run_metrics` (run_id, metric, value), `power_series` (run_id, ts, power_w — агрегировано, например поминутно) |
| `eco` | `metric_defs` (code, group, unit, x_good, x_bad, weight, weight_source), `snapshots` (ts, metric, value, tox), `recommendations` (run_id/scope, text, effect_kwh_year, effect_rub_year, effect_gb) |
| `ops` | `retention_rules` (category, keep_days, action), `deletion_requests` (object, requested_by, approved_by, status, ts), `backups` (kind full/incr, parent_id, started_at, finished_at, size, status, verified_at), `backup_files` (backup_id, path, size, sha256, state added/changed/deleted) |
| `audit` | `change_log` (ts, user_id, entity, entity_id, action, diff JSON), `access_log` (ts, user_id, route, status) |

Redis (нереляционное хранилище, ADR-0002): брокер и результаты Celery; `run:{id}:progress`
(hash); кэш дашборда (`dash:*`, TTL); rate-limit логина (`rl:login:{ip}`).

## Роли и доступ

| Функция | owner | planner | admin | auditor |
|---|---|---|---|---|
| Свои датасеты/задания: CRUD | ✔ | ✔ (все) | — | — |
| Каталог, источники, инвентаризация | — | ✔ | ✔ | чтение |
| Профили узлов, тарифы, веса метрик | — | ✔ | — | чтение |
| Эксперименты: запуск | — | ✔ | — | — |
| Результаты, индекс, рекомендации | свои | ✔ | ✔ | ✔ |
| Подтверждение дубликатов, правила retention | — | ✔ | — | — |
| Заявка на удаление/архив | ✔ | ✔ | — | — |
| Исполнение подтверждённого удаления | — | — | ✔ | — |
| Бэкап и восстановление | — | — | ✔ | — |
| Пользователи и роли | — | — | ✔ | — |
| Журналы, отчёты, выгрузка | — | — | ✔ | ✔ |

Реализация: зависимость `require_role(*roles)` на каждом маршруте и проверка владельца
в сервисах для `owner`. Меню рендерится по роли, но защита — на сервере.

## Безопасность

- Пароли: argon2id (argon2-cffi), соль встроена в хеш. Блокировка и rate-limit входа.
- Сессии: подписанная cookie (HttpOnly, SameSite=Lax), CSRF-токен в формах и HTMX-заголовке.
- SQLi: только ORM/параметризованные запросы. XSS: автоэкранирование Jinja2, без `|safe` для пользовательских данных.
- Шифрование хранимых данных: параметры подключения к источникам (токены, ключи S3) — Fernet;
  архивы бэкапов — AES-256-GCM. Ключи — только из окружения.
- Журнал доступа ко всем маршрутам; журнал изменений для всех сущностей каталога и ops.

## Обработка ошибок

Доменные исключения (`ValidationFailed`, `NotFound`, `Forbidden`, `SourceUnavailable`,
`Conflict`, `BackupIntegrityError`) → глобальные обработчики → для HTMX-запроса toast,
для обычного страница ошибки с понятным текстом и рекомендацией. Необработанное
исключение → страница 500 и запись в лог, процесс не падает. Celery-задачи ловят
исключения и пишут статус `failed` с сообщением, которое видно в UI.

## Резервное копирование

Объекты: БД PostgreSQL и датасеты (каталог или бакет). Цели: `LocalTarget` или `S3Target`.

| Уровень | БД | Датасеты |
|---|---|---|
| Полное | `pg_basebackup` (tar) | Все файлы + манифест (path, size, mtime, sha256) |
| Инкрементальное | `pg_basebackup --incremental=<manifest предыдущего>`; восстановление через `pg_combinebackup` | Сравнение с манифестом предыдущей копии: копируются новые/изменённые, удалённые отмечаются в манифесте |
| Проверка | Пересчёт SHA-256 всех файлов копии, сверка с манифестом; `pg_verifybackup` | То же |
| Восстановление | В отдельный экземпляр/БД `restore_check`, сверка числа строк и хешей ключевых таблиц | В отдельный каталог, сверка хешей с исходным манифестом |

Архивы шифруются перед отправкой в цель. Хранится N последних цепочек «полное + инкременты»
(retention копий). Резервный вариант, если `pg_basebackup --incremental` окажется неудобен
в контейнерной среде: полный `pg_dump -Fc` + инкремент по WAL-архиву — решение фиксируется в ADR-0004.

## Конфигурация (.env.example)

`DATABASE_URL`, `REDIS_URL`, `SECRET_KEY`, `FERNET_KEY`, `BACKUP_KEY`,
`BACKUP_TARGET=local|s3`, `BACKUP_DIR`, `S3_ENDPOINT`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`,
`DATASETS_DIR`, `AUTHOR_*` (для страницы «Об авторе»).

## Развёртывание

Основное: `docker compose` (dev и демо на защите). Опционально (M9): Helm-чарт или Flux,
адаптер `PrometheusSource` для метрик Kepler.
