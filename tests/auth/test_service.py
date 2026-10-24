import pytest

from app.auth import service
from app.auth.models import Role
from app.core.errors import Conflict, NotFound, ValidationFailed
from tests.conftest import with_session


@with_session
async def _scenario(s):  # type: ignore[no-untyped-def]
    admin = await service.create_user(s, "boss", "password-1", Role.ADMIN)
    other = await service.create_user(s, "bob", "password-2", Role.OWNER)
    assert await service.authenticate(s, "bob", "password-2") is not None
    assert await service.authenticate(s, "bob", "wrong-pass") is None
    assert await service.authenticate(s, "nobody", "password-2") is None
    await service.set_active(s, admin.id, other.id, False)
    assert await service.authenticate(s, "bob", "password-2") is None
    await service.change_role(s, admin.id, other.id, Role.PLANNER)
    changed = await service.get_user(s, other.id)
    assert changed is not None and changed.role == Role.PLANNER
    return admin.id


def test_user_lifecycle() -> None:
    _scenario()


@with_session
async def _validation(s, kind):  # type: ignore[no-untyped-def]
    admin = await service.create_user(s, "boss", "password-1", Role.ADMIN)
    if kind == "short":
        await service.create_user(s, "x", "short", Role.OWNER)
    elif kind == "dup":
        await service.create_user(s, "boss", "password-9", Role.OWNER)
    elif kind == "self-role":
        await service.change_role(s, admin.id, admin.id, Role.OWNER)
    elif kind == "self-off":
        await service.set_active(s, admin.id, admin.id, False)
    elif kind == "missing":
        await service.change_role(s, admin.id, 999, Role.OWNER)


@pytest.mark.parametrize(
    ("kind", "exc"),
    [
        ("short", ValidationFailed),
        ("dup", Conflict),
        ("self-role", Conflict),
        ("self-off", Conflict),
        ("missing", NotFound),
    ],
)
def test_errors(kind: str, exc: type[Exception]) -> None:
    with pytest.raises(exc):
        _validation(kind)
