from dataclasses import dataclass

from app.auth.models import Role
from app.catalog.registry import (
    DATASETS,
    JOBS,
    METRICS,
    NODE_PROFILES,
    SOURCES,
    STORAGE_PROFILES,
    TARIFFS,
    TRACES,
)


@dataclass(frozen=True)
class MenuItem:
    label: str
    href: str
    roles: frozenset[Role] | None = None  # None — всем вошедшим

    def active(self, path: str) -> bool:
        return path == self.href or (self.href != "/" and path.startswith(self.href + "/"))


MENU: tuple[MenuItem, ...] = (
    MenuItem("Главная", "/"),
    MenuItem(DATASETS.title, f"/catalog/{DATASETS.key}", DATASETS.view_roles | {Role.OWNER}),
    MenuItem(JOBS.title, f"/catalog/{JOBS.key}", JOBS.view_roles | {Role.OWNER}),
    MenuItem(SOURCES.title, f"/catalog/{SOURCES.key}", SOURCES.view_roles),
    MenuItem(TRACES.title, f"/catalog/{TRACES.key}", TRACES.view_roles),
    MenuItem(NODE_PROFILES.title, f"/catalog/{NODE_PROFILES.key}", NODE_PROFILES.view_roles),
    MenuItem(TARIFFS.title, f"/catalog/{TARIFFS.key}", TARIFFS.view_roles),
    MenuItem(
        STORAGE_PROFILES.title, f"/catalog/{STORAGE_PROFILES.key}", STORAGE_PROFILES.view_roles
    ),
    MenuItem(METRICS.title, f"/catalog/{METRICS.key}", METRICS.view_roles),
    MenuItem("Избыточность", "/redundancy", frozenset({Role.PLANNER, Role.ADMIN, Role.AUDITOR})),
    MenuItem("Стоимость хранения", "/costs", frozenset({Role.PLANNER, Role.ADMIN, Role.AUDITOR})),
    MenuItem("Эксперименты", "/experiments", frozenset({Role.PLANNER, Role.ADMIN, Role.AUDITOR})),
    MenuItem("Пользователи", "/admin/users", frozenset({Role.ADMIN})),
    MenuItem("Журналы", "/audit", frozenset({Role.ADMIN, Role.AUDITOR})),
    MenuItem("Жизненный цикл", "/lifecycle"),
    MenuItem("Резервные копии", "/backups", frozenset({Role.ADMIN})),
    MenuItem("Отчёты", "/reports", frozenset({Role.ADMIN, Role.AUDITOR})),
    MenuItem("Об авторе", "/about"),
)


def menu_for(role: Role | None) -> list[MenuItem]:
    if role is None:
        return []
    return [i for i in MENU if i.roles is None or role in i.roles]
