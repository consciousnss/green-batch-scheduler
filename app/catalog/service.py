"""Общий сервис каталога: список с поиском/сортировкой/пагинацией и CRUD по `EntitySpec`."""

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import ValidationError
from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import service as auth_service
from app.auth.models import Role, User
from app.catalog.query import PAGE_SIZE, Page, TableParams
from app.catalog.registry import EntitySpec, Filter
from app.core.errors import Conflict, Forbidden, NotFound, ValidationFailed

_TRUE = {"on", "true", "1", "yes"}

_ERROR_TEXT = {
    "missing": "обязательное поле",
    "int_parsing": "должно быть целым числом",
    "float_parsing": "должно быть числом",
    "int_type": "должно быть целым числом",
    "datetime_parsing": "неверная дата или время",
    "datetime_from_date_parsing": "неверная дата или время",
    "string_too_short": "слишком короткое значение",
    "string_too_long": "слишком длинное значение",
    "string_pattern_mismatch": "неверный формат",
    "literal_error": "недопустимое значение",
    "greater_than_equal": "значение слишком мало",
    "greater_than": "значение должно быть больше нуля",
}


def _explain(spec: EntitySpec, exc: ValidationError) -> str:
    labels = {f.name: f.label for f in spec.fields}
    err = exc.errors()[0]
    if err["type"] == "value_error":
        return str(err["msg"]).removeprefix("Value error, ")
    name = str(err["loc"][0]) if err["loc"] else ""
    text = _ERROR_TEXT.get(err["type"], str(err["msg"]))
    return f"Поле «{labels.get(name, name)}»: {text}."


def _scoped(spec: EntitySpec, user: User) -> bool:
    return spec.owner_scoped and user.role == Role.OWNER


def _filter_clause(spec: EntitySpec, flt: Filter, raw: str) -> ColumnElement[bool]:
    column = getattr(spec.model, flt.column)
    try:
        if flt.kind == "text":
            return column.ilike(f"%{raw}%")  # type: ignore[no-any-return]
        if flt.kind == "number":
            value = float(raw.replace(",", ".")) * flt.factor
            if flt.op == "eq":
                return column == value  # type: ignore[no-any-return]
            return column >= value if flt.op == "ge" else column <= value  # type: ignore[no-any-return]
        day = datetime.fromisoformat(raw).replace(tzinfo=UTC)
    except ValueError:
        raise ValidationFailed(f"Фильтр «{flt.label}»: неверное значение «{raw}».") from None
    if flt.op == "ge":
        return column >= day  # type: ignore[no-any-return]
    return column < day + timedelta(days=1)  # type: ignore[no-any-return]


async def list_page(
    session: AsyncSession, spec: EntitySpec, user: User, params: TableParams
) -> Page:
    model: Any = spec.model
    conditions: list[ColumnElement[bool]] = []
    if _scoped(spec, user):
        conditions.append(model.owner_id == user.id)
    if params.q:
        like = f"%{params.q}%"
        conditions.append(or_(*(getattr(model, c).ilike(like) for c in spec.search)))
    for flt in spec.filters:
        if flt.name in params.filters:
            conditions.append(_filter_clause(spec, flt, params.filters[flt.name]))

    column = spec.column(params.sort) if params.sort else None
    sort_key = column.key if column and column.sortable else spec.default_sort
    order = getattr(model, sort_key)
    order = order.desc() if params.direction == "desc" else order.asc()

    total = await session.scalar(select(func.count()).select_from(model).where(*conditions)) or 0
    rows = list(
        await session.scalars(
            select(model)
            .where(*conditions)
            .order_by(order, model.id)
            .limit(PAGE_SIZE)
            .offset((params.page - 1) * PAGE_SIZE)
        )
    )
    if hasattr(model, "owner_id"):
        logins = await auth_service.get_logins(session, {r.owner_id for r in rows if r.owner_id})
        for row in rows:
            row.owner_login = logins.get(row.owner_id, "")
    return Page(rows=rows, total=total, params=params)


async def get_item(
    session: AsyncSession, spec: EntitySpec, user: User, item_id: int, *, write: bool = False
) -> Any:
    allowed = spec.can_edit(user.role) if write else spec.can_view(user.role)
    if not allowed:
        raise Forbidden()
    obj: Any = await session.get(spec.model, item_id)
    if obj is None:
        raise NotFound(f"Запись ({spec.title_one}) не найдена.")
    if _scoped(spec, user) and obj.owner_id != user.id:
        raise Forbidden("Эта запись принадлежит другому пользователю.")
    return obj


def validate_form(spec: EntitySpec, user: User, form: Mapping[str, Any]) -> dict[str, Any]:
    if spec.schema is None:
        raise Forbidden("Для этого объекта нет общей формы редактирования.")
    data: dict[str, Any] = {}
    for f in spec.fields:
        if f.staff_only and user.role == Role.OWNER:
            continue
        if f.kind == "bool":
            data[f.name] = str(form.get(f.name, "")).lower() in _TRUE
        elif f.name in form:
            value = str(form[f.name]).strip()
            data[f.name] = value or None
    try:
        parsed = spec.schema.model_validate(data)
    except ValidationError as exc:
        raise ValidationFailed(_explain(spec, exc)) from None
    return parsed.model_dump(exclude_unset=False)


async def _flush(session: AsyncSession) -> None:
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        raise Conflict("Запись с таким названием или путём уже существует.") from None


async def create_item(
    session: AsyncSession, spec: EntitySpec, user: User, form: Mapping[str, Any]
) -> Any:
    if not spec.can_edit(user.role):
        raise Forbidden()
    data = validate_form(spec, user, form)
    if _scoped(spec, user):
        data["owner_id"] = user.id
    obj = spec.model(**data)
    session.add(obj)
    await _flush(session)
    return obj


async def update_item(
    session: AsyncSession, spec: EntitySpec, user: User, item_id: int, form: Mapping[str, Any]
) -> Any:
    obj = await get_item(session, spec, user, item_id, write=True)
    data = validate_form(spec, user, form)
    if _scoped(spec, user):
        data.pop("owner_id", None)  # владелец не может передать запись другому
    for key, value in data.items():
        setattr(obj, key, value)
    await _flush(session)
    return obj


async def delete_item(session: AsyncSession, spec: EntitySpec, user: User, item_id: int) -> Any:
    obj = await get_item(session, spec, user, item_id, write=True)
    if not spec.deletable:
        raise Forbidden("Этот объект нельзя удалить.")
    await session.delete(obj)
    await _flush(session)
    return obj


def form_values(spec: EntitySpec, obj: Any) -> dict[str, str]:
    """Значения полей для формы редактирования."""
    if spec.to_form:
        return spec.to_form(obj)
    values: dict[str, str] = {}
    for f in spec.fields:
        raw = getattr(obj, f.name, None)
        if isinstance(raw, datetime):
            values[f.name] = raw.strftime("%Y-%m-%dT%H:%M")
        elif isinstance(raw, bool):
            values[f.name] = "true" if raw else ""
        else:
            values[f.name] = "" if raw is None else str(raw)
    return values
