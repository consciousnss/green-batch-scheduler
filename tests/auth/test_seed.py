from sqlalchemy import select

from app.auth import seed
from app.auth.models import Role, User
from tests.conftest import run, with_session


@with_session
async def _roles(s):  # type: ignore[no-untyped-def]
    return {u.login: u.role for u in await s.scalars(select(User))}


def test_seed_creates_one_user_per_role_and_is_idempotent() -> None:
    assert run(seed.seed_users("seed-password")) == ["owner", "planner", "admin", "auditor"]
    assert run(seed.seed_users("seed-password")) == []
    assert set(_roles().values()) == set(Role)
