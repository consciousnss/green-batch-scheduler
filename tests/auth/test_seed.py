from sqlalchemy import select

from app.auth import seed
from app.auth.models import Role, User
from app.core.config import get_settings
from tests.conftest import run, with_session


@with_session
async def _roles(s):  # type: ignore[no-untyped-def]
    return {u.login: u.role for u in await s.scalars(select(User))}


def test_seed_creates_one_user_per_role_and_is_idempotent() -> None:
    assert run(seed.seed_users("seed-password")) == ["owner", "planner", "admin", "auditor"]
    assert run(seed.seed_users("seed-password")) == []
    assert set(_roles().values()) == set(Role)


def test_seed_catalog_placeholders_are_marked_and_idempotent() -> None:
    from sqlalchemy import func

    from app.catalog.models import NodeProfile, Tariff
    from app.catalog.schemas import validate_zones

    assert len(run(seed.seed_catalog())) == 2
    assert run(seed.seed_catalog()) == []

    @with_session
    async def check(s):  # type: ignore[no-untyped-def]
        node = await s.scalar(select(NodeProfile))
        tariff = await s.scalar(select(Tariff))
        assert "ЗАГЛУШКА" in node.source and "ЗАГЛУШКА" in tariff.source
        validate_zones(tariff.zones)  # зоны покрывают сутки
        return await s.scalar(select(func.count()).select_from(NodeProfile))

    assert check() == 1


def test_seed_main_runs_in_a_fresh_process_loop(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Регресс: `make seed` падал с «attached to a different loop» из-за двух asyncio.run."""
    monkeypatch.setenv("SEED_PASSWORD", "seed-password")
    get_settings.cache_clear()
    assert seed.main() == 0
    assert seed.main() == 0  # повторный запуск идемпотентен
    assert set(_roles().values()) == set(Role)
