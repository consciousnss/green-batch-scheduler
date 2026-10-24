from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from app.audit import listeners
from app.audit.context import current_actor_id
from app.audit.models import ChangeLog
from app.auth import service
from app.auth.models import Role
from app.core.clock import FakeClock
from tests.conftest import with_session


@pytest.fixture(autouse=True)
def _audit() -> None:
    listeners.install()
    listeners.clock = FakeClock(datetime(2026, 1, 1, 12, tzinfo=UTC))


@with_session
async def _flow(s):  # type: ignore[no-untyped-def]
    admin = await service.create_user(s, "boss", "password-1", Role.ADMIN)
    token = current_actor_id.set(admin.id)
    try:
        user = await service.create_user(s, "bob", "password-2", Role.OWNER)
        await s.commit()
        await service.change_role(s, admin.id, user.id, Role.PLANNER)
        await s.commit()
    finally:
        current_actor_id.reset(token)
    rows = list(await s.scalars(select(ChangeLog).order_by(ChangeLog.id)))
    return (
        admin.id,
        user.id,
        [(r.user_id, r.entity, r.entity_id, r.action, r.diff, r.ts) for r in rows],
    )


def test_changes_are_logged_with_actor_and_old_new() -> None:
    admin_id, user_id, rows = _flow()
    assert [r[3] for r in rows] == ["insert", "insert", "update"]
    assert rows[0][0] is None  # самосоздание без актора
    assert rows[1][0] == admin_id and rows[1][1] == "auth.users"
    assert rows[1][2] == str(user_id)
    update = rows[2]
    assert update[4] == {"role": ["owner", "planner"]}
    assert update[5] == datetime(2026, 1, 1, 12, tzinfo=UTC)


def test_password_hash_is_masked() -> None:
    _, _, rows = _flow()
    for r in rows:
        if r[3] == "insert":
            assert r[4]["password_hash"] == [None, "***"]
            assert "argon2" not in str(r[4])
