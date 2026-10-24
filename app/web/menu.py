from dataclasses import dataclass

from app.auth.models import Role


@dataclass(frozen=True)
class MenuItem:
    label: str
    href: str
    roles: frozenset[Role] | None = None  # None — всем вошедшим


MENU: tuple[MenuItem, ...] = (
    MenuItem("Главная", "/"),
    MenuItem("Пользователи", "/admin/users", frozenset({Role.ADMIN})),
    MenuItem("Журналы", "/audit", frozenset({Role.ADMIN, Role.AUDITOR})),
    MenuItem("Об авторе", "/about"),
)


def menu_for(role: Role | None) -> list[MenuItem]:
    if role is None:
        return []
    return [i for i in MENU if i.roles is None or role in i.roles]
