"""Журнал изменений через события SQLAlchemy: после flush пишем diff для сущностей-`Audited`."""

import enum
from datetime import date, datetime
from typing import Any, cast

from sqlalchemy import Table, event, insert, inspect
from sqlalchemy.orm import InstanceState, Session

from app.audit.context import current_actor_id
from app.audit.models import ChangeLog
from app.core.clock import Clock, SystemClock
from app.core.db import Audited

MASK = "***"

clock: Clock = SystemClock()
_installed = False


def _json(value: Any) -> Any:
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, datetime | date):
        return value.isoformat()
    return str(value)


def _state(obj: Audited) -> InstanceState[Any]:
    return cast("InstanceState[Any]", inspect(obj))


def _entity(obj: Audited) -> str:
    table = cast("Table", _state(obj).mapper.local_table)
    return f"{table.schema}.{table.name}" if table.schema else str(table.name)


def _entity_id(obj: Audited) -> str:
    # identity у новых объектов в after_flush ещё не заполнена — берём PK из атрибутов
    return "|".join(str(p) for p in _state(obj).mapper.primary_key_from_instance(obj))


def _mask(obj: Audited, key: str, value: Any) -> Any:
    return MASK if key in obj.__audit_mask__ else _json(value)


def _diff(obj: Audited, action: str) -> dict[str, list[Any]]:
    state = _state(obj)
    diff: dict[str, list[Any]] = {}
    for attr in state.mapper.column_attrs:
        key = attr.key
        if action == "insert":
            diff[key] = [None, _mask(obj, key, state.dict.get(key))]
        elif action == "delete":
            diff[key] = [_mask(obj, key, state.dict.get(key)), None]
        else:
            hist = state.attrs[key].history
            if hist.has_changes():
                old = hist.deleted[0] if hist.deleted else None
                new = hist.added[0] if hist.added else None
                diff[key] = [_mask(obj, key, old), _mask(obj, key, new)]
    return diff


def _after_flush(session: Session, flush_context: Any) -> None:
    entries: list[dict[str, Any]] = []
    ts = clock.now()
    actor = current_actor_id.get()

    def add(obj: Audited, action: str) -> None:
        diff = _diff(obj, action)
        if diff:
            entries.append(
                {
                    "ts": ts,
                    "user_id": actor,
                    "entity": _entity(obj),
                    "entity_id": _entity_id(obj),
                    "action": action,
                    "diff": diff,
                }
            )

    for obj in session.new:
        if isinstance(obj, Audited):
            add(obj, "insert")
    for obj in session.dirty:
        if isinstance(obj, Audited):
            add(obj, "update")
    for obj in session.deleted:
        if isinstance(obj, Audited):
            add(obj, "delete")
    if entries:
        session.connection().execute(insert(ChangeLog), entries)


def install() -> None:
    global _installed
    if not _installed:
        event.listen(Session, "after_flush", _after_flush)
        _installed = True
