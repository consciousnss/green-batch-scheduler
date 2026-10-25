"""Сущности каталога: столбцы, поля форм, фильтры и права — единый источник для UI и сервиса."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel

from app.auth.models import Role
from app.catalog import models, schemas
from app.core.db import Base
from app.costs.models import StorageProfile
from app.toxicity.models import MetricDefRow

STAFF = frozenset({Role.PLANNER})


@dataclass(frozen=True)
class Column:
    key: str
    label: str
    fmt: Literal["text", "bytes", "datetime", "bool", "number", "hash"] = "text"
    sortable: bool = True


@dataclass(frozen=True)
class Filter:
    name: str
    label: str
    kind: Literal["text", "number", "date"]
    column: str
    op: Literal["ilike", "eq", "ge", "le"]
    factor: float = 1.0  # множитель: введённое значение * factor → значение в БД (МБ → байты)


@dataclass(frozen=True)
class FormField:
    name: str
    label: str
    kind: Literal["text", "number", "datetime", "select", "textarea", "bool"] = "text"
    required: bool = False
    help: str = ""
    choices: tuple[tuple[str, str], ...] = ()
    staff_only: bool = False  # скрыто для роли owner (значение проставляется автоматически)


@dataclass(frozen=True)
class EntitySpec:
    key: str
    title: str
    title_one: str
    model: type[Base]
    columns: tuple[Column, ...]
    default_sort: str = "id"
    view_roles: frozenset[Role] = frozenset(Role)
    edit_roles: frozenset[Role] = STAFF
    owner_scoped: bool = False  # роль owner видит и правит только свои записи
    schema: type[BaseModel] | None = None  # None — создание/правка не через общую форму
    fields: tuple[FormField, ...] = ()
    search: tuple[str, ...] = ()
    filters: tuple[Filter, ...] = ()
    to_form: Callable[[Any], dict[str, str]] | None = None
    deletable: bool = True
    custom_forms: bool = False  # создание/правка — отдельные маршруты (источники)

    def can_view(self, role: Role) -> bool:
        return role in self.view_roles or (self.owner_scoped and role == Role.OWNER)

    def can_edit(self, role: Role) -> bool:
        return role in self.edit_roles or (self.owner_scoped and role == Role.OWNER)

    @property
    def creatable(self) -> bool:
        return self.schema is not None or self.custom_forms

    def column(self, key: str) -> Column | None:
        return next((c for c in self.columns if c.key == key), None)


def _tariff_form(obj: Any) -> dict[str, str]:
    return {
        "name": obj.name,
        "zones": schemas.format_zones(obj.zones),
        "co2_kg_per_kwh": str(obj.co2_kg_per_kwh),
        "source": obj.source,
    }


_ALL = frozenset(Role)
_CATALOG_READERS = frozenset({Role.PLANNER, Role.ADMIN, Role.AUDITOR})
_PLANNING_READERS = frozenset({Role.PLANNER, Role.AUDITOR})

DATASETS = EntitySpec(
    key="datasets",
    title="Датасеты",
    title_one="датасет",
    model=models.Dataset,
    columns=(
        Column("name", "Имя"),
        Column("type", "Тип"),
        Column("category", "Категория"),
        Column("size_bytes", "Объём", "bytes"),
        Column("owner_login", "Владелец", sortable=False),
        Column("modified_at", "Изменён", "datetime"),
        Column("accessed_at", "Обращение", "datetime"),
        Column("sha256", "SHA-256", "hash"),
        Column("status", "Статус"),
    ),
    default_sort="name",
    view_roles=_ALL,
    owner_scoped=True,
    schema=schemas.DatasetIn,
    fields=(
        FormField("name", "Имя", required=True),
        FormField("path", "Путь", required=True),
        FormField("type", "Тип (расширение)"),
        FormField("category", "Категория"),
        FormField("size_bytes", "Объём, байт", "number", required=True),
        FormField("owner_id", "ID владельца", "number", staff_only=True),
        FormField("created_at", "Создан", "datetime"),
        FormField("modified_at", "Изменён", "datetime"),
        FormField("accessed_at", "Последнее обращение", "datetime"),
        FormField("sha256", "SHA-256", help="64 шестнадцатеричных символа"),
        FormField(
            "status",
            "Статус",
            "select",
            choices=(("active", "активен"), ("archived", "в архиве"), ("missing", "не найден")),
        ),
    ),
    search=("name", "path", "category", "owner_label"),
    filters=(
        Filter("type", "Тип", "text", "type", "ilike"),
        Filter("size_min", "Объём от, МБ", "number", "size_bytes", "ge", 1024**2),
        Filter("size_max", "Объём до, МБ", "number", "size_bytes", "le", 1024**2),
        Filter("accessed_after", "Обращение после", "date", "accessed_at", "ge"),
        Filter("accessed_before", "Обращение до", "date", "accessed_at", "le"),
    ),
)

JOBS = EntitySpec(
    key="jobs",
    title="Задания",
    title_one="задание",
    model=models.Job,
    columns=(
        Column("external_id", "№ в трассе", "number"),
        Column("trace_id", "Трасса", "number"),
        Column("owner_login", "Владелец", sortable=False),
        Column("submit_ts", "Поступление, с", "number"),
        Column("runtime_s", "Время, с", "number"),
        Column("procs", "Ядер", "number"),
        Column("requested_time_s", "Запрошено, с", "number"),
        Column("deadline_ts", "Дедлайн, с", "number"),
        Column("deferrable", "Откладываемое", "bool"),
    ),
    default_sort="submit_ts",
    view_roles=_ALL,
    owner_scoped=True,
    schema=schemas.JobIn,
    fields=(
        FormField("external_id", "№ в трассе", "number"),
        FormField("owner_id", "ID владельца", "number", staff_only=True),
        FormField("submit_ts", "Поступление, с", "number", required=True),
        FormField("runtime_s", "Время выполнения, с", "number", required=True),
        FormField("procs", "Число ядер", "number", required=True),
        FormField("requested_time_s", "Запрошенное время, с", "number", required=True),
        FormField("deadline_ts", "Дедлайн, с", "number"),
        FormField("deferrable", "Можно откладывать", "bool"),
        FormField("command_hash", "Хеш команды"),
    ),
    search=("command_hash",),
    filters=(
        Filter("trace", "Трасса (ID)", "number", "trace_id", "eq"),
        Filter("procs_min", "Ядер от", "number", "procs", "ge"),
        Filter("procs_max", "Ядер до", "number", "procs", "le"),
    ),
)

NODE_PROFILES = EntitySpec(
    key="node-profiles",
    title="Профили узлов",
    title_one="профиль узла",
    model=models.NodeProfile,
    columns=(
        Column("name", "Название"),
        Column("cores", "Ядер", "number"),
        Column("p_idle_w", "P простоя, Вт", "number"),
        Column("p_max_w", "P макс, Вт", "number"),
        Column("p_off_w", "P выкл, Вт", "number"),
        Column("boot_s", "Загрузка, с", "number"),
        Column("source", "Источник значений", sortable=False),
    ),
    default_sort="name",
    view_roles=_PLANNING_READERS,
    schema=schemas.NodeProfileIn,
    fields=(
        FormField("name", "Название", required=True),
        FormField("cores", "Ядер", "number", required=True),
        FormField("p_idle_w", "P простоя, Вт", "number", required=True),
        FormField("p_max_w", "P максимум, Вт", "number", required=True),
        FormField("p_off_w", "P выключен, Вт", "number", required=True),
        FormField("p_boot_w", "P загрузки/выключения, Вт", "number", required=True),
        FormField("boot_s", "Время загрузки, с", "number", required=True),
        FormField("shutdown_s", "Время выключения, с", "number", required=True),
        FormField(
            "source",
            "Источник значений",
            "textarea",
            required=True,
            help="SPECpower, паспорт сервера и т.п. Значения без источника не принимаются.",
        ),
    ),
    search=("name", "source"),
)

TARIFFS = EntitySpec(
    key="tariffs",
    title="Тарифы",
    title_one="тариф",
    model=models.Tariff,
    columns=(
        Column("name", "Название"),
        Column("co2_kg_per_kwh", "кг CO₂/кВт·ч", "number"),
        Column("source", "Источник значений", sortable=False),
    ),
    default_sort="name",
    view_roles=_PLANNING_READERS,
    schema=schemas.TariffIn,
    fields=(
        FormField("name", "Название", required=True),
        FormField(
            "zones",
            "Зоны суток",
            "textarea",
            required=True,
            help="По строке на зону: «название; с_часа; по_час; руб/кВт·ч». "
            "Зоны покрывают 0–24 подряд. Пример: ночь; 0; 7; 3.5",
        ),
        FormField("co2_kg_per_kwh", "Выбросы сети, кг CO₂/кВт·ч", "number", required=True),
        FormField("source", "Источник значений", "textarea", required=True),
    ),
    search=("name", "source"),
    to_form=_tariff_form,
)

TRACES = EntitySpec(
    key="traces",
    title="Трассы заданий",
    title_one="трассу",
    model=models.Trace,
    columns=(
        Column("name", "Название"),
        Column("format", "Формат"),
        Column("jobs_count", "Заданий", "number"),
        Column("sha256", "SHA-256", "hash"),
        Column("imported_at", "Импортирована", "datetime"),
    ),
    default_sort="imported_at",
    view_roles=_CATALOG_READERS,
    search=("name",),
)

SOURCES = EntitySpec(
    key="sources",
    title="Источники данных",
    title_one="источник",
    model=models.Source,
    columns=(
        Column("name", "Название"),
        Column("kind", "Тип"),
        Column("last_scan_at", "Последнее сканирование", "datetime"),
        Column("last_scan_status", "Результат"),
        Column("last_scan_message", "Сообщение", sortable=False),
    ),
    default_sort="name",
    view_roles=_CATALOG_READERS,
    edit_roles=frozenset({Role.PLANNER, Role.ADMIN}),
    search=("name",),
    custom_forms=True,
)

METRICS = EntitySpec(
    key="metrics",
    title="Метрики",
    title_one="метрику",
    model=MetricDefRow,
    columns=(
        Column("code", "Код"),
        Column("group", "Группа"),
        Column("title", "Название"),
        Column("x_good", "«Хорошо» (d=0.8)", "number"),
        Column("x_bad", "«Плохо» (d=0.2)", "number"),
        Column("weight", "Вес", "number"),
        Column("relative_to_baseline", "От S0", "bool"),
        Column("weight_source", "Источник", sortable=False),
    ),
    default_sort="code",
    view_roles=_PLANNING_READERS,
    schema=schemas.MetricDefIn,
    fields=(
        FormField("code", "Код", required=True, help="Латиница, например c_energy"),
        FormField(
            "group",
            "Группа",
            "select",
            choices=(("A", "A — вычисления"), ("B", "B — данные")),
        ),
        FormField("title", "Название", required=True),
        FormField("unit", "Единица"),
        FormField("x_good", "Значение «хорошо» (желательность 0.8)", "number", required=True),
        FormField("x_bad", "Значение «плохо» (желательность 0.2)", "number", required=True),
        FormField("weight", "Вес", "number", required=True, help="Веса нормируются на сумму 1"),
        FormField("relative_to_baseline", "Значения — отношение к базовой стратегии S0", "bool"),
        FormField(
            "weight_source",
            "Источник весов и опорных значений",
            "textarea",
            required=True,
            help="Опрос экспертов, литература и т.п.",
        ),
    ),
    search=("code", "title"),
)

STORAGE_PROFILES = EntitySpec(
    key="storage-profiles",
    title="Параметры хранения",
    title_one="профиль хранения",
    model=StorageProfile,
    columns=(
        Column("name", "Название"),
        Column("rub_per_gb_month", "руб/ГБ·мес", "number"),
        Column("w_per_tb", "Вт/ТБ", "number"),
        Column("pue", "PUE", "number"),
        Column("source", "Источник значений", sortable=False),
    ),
    default_sort="id",
    view_roles=_PLANNING_READERS,
    schema=schemas.StorageProfileIn,
    fields=(
        FormField("name", "Название", required=True),
        FormField("rub_per_gb_month", "Стоимость хранения, руб/ГБ·мес", "number", required=True),
        FormField("w_per_tb", "Мощность хранения, Вт/ТБ", "number", required=True),
        FormField("pue", "PUE", "number", required=True),
        FormField(
            "source",
            "Источник значений",
            "textarea",
            required=True,
            help="Прайс провайдера, паспорт СХД и т.п. Используется первый профиль в списке.",
        ),
    ),
    search=("name", "source"),
)

SPECS: dict[str, EntitySpec] = {
    s.key: s
    for s in (DATASETS, JOBS, SOURCES, TRACES, NODE_PROFILES, TARIFFS, METRICS, STORAGE_PROFILES)
}

__all__ = ["SPECS", "Column", "EntitySpec", "Filter", "FormField"]
