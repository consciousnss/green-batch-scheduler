import base64
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from app.auth import service as auth_service
from app.auth.models import Role, User
from app.backup import service as backup_service
from app.backup.targets import LocalTarget
from app.catalog.models import Dataset, Source
from app.core.clock import FakeClock
from app.core.config import get_settings
from app.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from app.inventory import service as inventory
from app.inventory.scan import scan_source
from app.lifecycle import service
from app.lifecycle.models import DeletionRequest
from tests.conftest import DATASETS_ROOT, with_session
from tests.inventory.test_scan import FakeProgress, _make_source, _tree
from tests.web.helpers import PASSWORD

NOW = datetime(2026, 10, 25, 12, 0, tzinfo=UTC)
CLOCK = FakeClock(NOW)
OLD = NOW - timedelta(days=100)


async def user(s: Any, login: str, role: Role) -> User:
    return await auth_service.create_user(s, login, PASSWORD, role)


@with_session
async def _prepare(s: Any) -> dict[str, int]:
    root = _tree("lc")
    (root / "logs").mkdir()
    for name, text in (("logs/old.log", "old"), ("logs/new.log", "new"), ("raw/x.csv", "x")):
        (root / name).write_text(text)
    old = OLD.timestamp()
    os.utime(root / "logs" / "old.log", (old, old))
    source = await _make_source(s, "lc", "lc")
    await scan_source(s, source, inventory.build_connector(source), FakeProgress(), CLOCK)
    rows = {d.path: d for d in await s.scalars(select(Dataset))}
    for path, category in (
        ("logs/old.log", "logs"),
        ("logs/new.log", "logs"),
        ("raw/x.csv", "raw"),
    ):
        rows[path].category = category
    owner = await user(s, "owner1", Role.OWNER)
    await user(s, "other", Role.OWNER)
    rows["raw/x.csv"].owner_id = owner.id
    await user(s, "planner1", Role.PLANNER)
    await user(s, "planner2", Role.PLANNER)
    await user(s, "admin1", Role.ADMIN)
    await s.commit()
    return {p: d.id for p, d in rows.items()}


@pytest.fixture
def ids() -> dict[str, int]:
    return _prepare()


async def get_user(s: Any, login: str) -> User:
    found: User | None = await s.scalar(select(User).where(User.login == login))
    assert found is not None
    return found


@with_session
async def _rule(s: Any, category: str, days: str, action: str) -> None:
    planner = await get_user(s, "planner1")
    await service.create_rule(
        s, {"category": category, "keep_days": days, "action": action}, planner
    )
    await s.commit()


@pytest.mark.parametrize(
    ("category", "days", "action", "error"),
    [
        ("", "30", "delete", ValidationFailed),
        ("logs", "abc", "delete", ValidationFailed),
        ("logs", "0", "delete", ValidationFailed),
        ("logs", "30", "burn", ValidationFailed),
    ],
)
def test_rule_validation(
    ids: dict[str, int], category: str, days: str, action: str, error: type
) -> None:
    with pytest.raises(error):
        _rule(category, days, action)


def test_duplicate_rule_is_a_conflict(ids: dict[str, int]) -> None:
    _rule("logs", "30", "delete")
    with pytest.raises(Conflict):
        _rule("logs", "10", "archive")


@with_session
async def _evaluate(s: Any) -> service.Evaluation:
    result = await service.evaluate_rules(s, CLOCK)
    await s.commit()
    return result


@with_session
async def _statuses(s: Any) -> dict[str, str]:
    return {d.path: d.status for d in await s.scalars(select(Dataset))}


@with_session
async def _requests(s: Any) -> list[DeletionRequest]:
    return list(await s.scalars(select(DeletionRequest).order_by(DeletionRequest.id)))


def test_delete_rule_creates_request_but_never_deletes(ids: dict[str, int]) -> None:
    _rule("logs", "30", "delete")
    assert _evaluate() == service.Evaluation(0, 1)
    assert _evaluate() == service.Evaluation(0, 0)  # повторный запуск не плодит заявки
    (request,) = _requests()
    assert (request.status, request.requested_by, request.dataset_id) == (
        "requested",
        None,
        ids["logs/old.log"],
    )
    assert "Срок хранения 30 дн." in (request.reason or "")
    assert (DATASETS_ROOT / "lc" / "logs" / "old.log").exists()
    assert set(_statuses().values()) == {"active"}


def test_archive_rule_archives_directly(ids: dict[str, int]) -> None:
    _rule("logs", "30", "archive")
    assert _evaluate() == service.Evaluation(1, 0)
    assert _statuses()["logs/old.log"] == "archived"
    assert _statuses()["logs/new.log"] == "active"
    assert _requests() == []


@with_session
async def _create(
    s: Any, login: str, path: str, ids: dict[str, int], action: str = "delete"
) -> int:
    request = await service.create_request(
        s, await get_user(s, login), ids[path], action, "нужно", CLOCK
    )
    await s.commit()
    return int(request.id)


def test_owner_can_request_only_for_own_dataset(ids: dict[str, int]) -> None:
    assert _create("owner1", "raw/x.csv", ids) > 0
    with pytest.raises(NotFound):
        _create("other", "raw/x.csv", ids)
    with pytest.raises(NotFound):
        _create("owner1", "logs/old.log", ids)  # без владельца


def test_duplicate_open_request_and_bad_action(ids: dict[str, int]) -> None:
    _create("planner1", "logs/old.log", ids)
    with pytest.raises(Conflict):
        _create("planner2", "logs/old.log", ids)
    with pytest.raises(ValidationFailed):
        _create("planner1", "logs/new.log", ids, action="burn")


@with_session
async def _decide(s: Any, login: str, request_id: int, approve: bool = True) -> str:
    request = await service.decide(s, await get_user(s, login), request_id, approve, CLOCK)
    await s.commit()
    return str(request.status)


def test_separation_of_duties(ids: dict[str, int]) -> None:
    request_id = _create("planner1", "logs/old.log", ids)
    with pytest.raises(Forbidden):
        _decide("planner1", request_id)  # автор
    with pytest.raises(Forbidden):
        _decide("owner1", request_id)
    assert _decide("planner2", request_id) == "approved"
    with pytest.raises(Conflict):
        _decide("admin1", request_id)  # решение уже принято


def test_rejected_request_cannot_be_executed(ids: dict[str, int]) -> None:
    request_id = _create("planner1", "logs/old.log", ids)
    assert _decide("planner2", request_id, approve=False) == "rejected"
    with pytest.raises(Conflict):
        _execute("admin1", request_id)


@with_session
async def _execute(s: Any, login: str, request_id: int, settings: Any = None) -> str:
    request = await service.execute(s, await get_user(s, login), request_id, CLOCK, settings)
    await s.commit()
    return str(request.status)


def approved(ids: dict[str, int], path: str = "logs/old.log") -> int:
    request_id = _create("planner1", path, ids)
    _decide("planner2", request_id)
    return request_id


def test_only_admin_executes_and_only_approved(ids: dict[str, int]) -> None:
    request_id = _create("planner1", "logs/old.log", ids)
    with pytest.raises(Conflict):
        _execute("admin1", request_id)  # ещё не подтверждена
    _decide("planner2", request_id)
    with pytest.raises(Forbidden):
        _execute("planner2", request_id)


def test_delete_requires_backup(ids: dict[str, int], tmp_path: Path) -> None:
    request_id = approved(ids)
    with pytest.raises(Conflict, match="резервной копии"):
        _execute("admin1", request_id)
    assert (DATASETS_ROOT / "lc" / "logs" / "old.log").exists()

    settings = get_settings().model_copy(
        update={
            "backup_key": base64.b64encode(os.urandom(32)).decode(),
            "backup_dir": tmp_path / "backups",
            "datasets_dir": DATASETS_ROOT,
        }
    )

    @with_session
    async def make_backup(s: Any) -> None:
        await backup_service.run_backup(
            s, "full", clock=CLOCK, target=LocalTarget(tmp_path / "backups"), settings=settings
        )

    make_backup()
    assert _execute("admin1", request_id) == "executed"
    assert not (DATASETS_ROOT / "lc" / "logs" / "old.log").exists()
    assert (DATASETS_ROOT / "lc" / "logs" / "new.log").exists()
    assert _statuses()["logs/old.log"] == "deleted"
    assert _requests()[0].executed_at == NOW


def test_file_changed_after_backup_is_not_deleted(ids: dict[str, int], tmp_path: Path) -> None:
    settings = get_settings().model_copy(
        update={
            "backup_key": base64.b64encode(os.urandom(32)).decode(),
            "backup_dir": tmp_path / "backups",
            "datasets_dir": DATASETS_ROOT,
        }
    )

    @with_session
    async def make_backup(s: Any) -> None:
        await backup_service.run_backup(
            s, "full", clock=CLOCK, target=LocalTarget(tmp_path / "backups"), settings=settings
        )

    make_backup()
    request_id = approved(ids)
    (DATASETS_ROOT / "lc" / "logs" / "old.log").write_text("changed after backup")
    with pytest.raises(Conflict):
        _execute("admin1", request_id)


def test_execution_without_backup_requirement_and_archive_action(
    ids: dict[str, int],
) -> None:
    settings = get_settings().model_copy(update={"delete_requires_backup": False})
    request_id = approved(ids)
    assert _execute("admin1", request_id, settings) == "executed"
    assert not (DATASETS_ROOT / "lc" / "logs" / "old.log").exists()

    archive_id = _create("planner1", "logs/new.log", ids, action="archive")
    _decide("planner2", archive_id)
    assert _execute("admin1", archive_id) == "executed"
    assert (DATASETS_ROOT / "lc" / "logs" / "new.log").exists()  # архивирование не трогает файл
    assert _statuses()["logs/new.log"] == "archived"


def test_dataset_path_cannot_escape_source_root(ids: dict[str, int]) -> None:
    @with_session
    async def poison(s: Any) -> None:
        dataset = await s.get(Dataset, ids["logs/new.log"])
        dataset.path = "../../outside.txt"
        await s.commit()

    poison()
    victim = DATASETS_ROOT.parent / "outside.txt"
    victim.write_text("keep me")
    request_id = approved(ids, "logs/new.log")
    settings = get_settings().model_copy(update={"delete_requires_backup": False})
    with pytest.raises(ValidationFailed):
        _execute("admin1", request_id, settings)
    assert victim.read_text() == "keep me"
    victim.unlink()


def test_s3_datasets_cannot_be_deleted(ids: dict[str, int]) -> None:
    @with_session
    async def to_s3(s: Any) -> None:
        source = await s.scalar(select(Source))
        source.kind = "s3"
        await s.commit()

    to_s3()
    request_id = approved(ids)
    settings = get_settings().model_copy(update={"delete_requires_backup": False})
    with pytest.raises(ValidationFailed, match="S3"):
        _execute("admin1", request_id, settings)
