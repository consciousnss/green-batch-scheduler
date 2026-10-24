"""Источники данных (создание, параметры, коннекторы) и импорт трасс."""

import hashlib
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import boto3
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.catalog.models import Job, Source, Trace
from app.core.config import get_settings
from app.core.crypto import Crypto, get_crypto
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.inventory.base import SourceConnector
from app.inventory.fs import FsSource
from app.inventory.s3 import S3Source
from app.inventory.swf import SwfTraceSource, assign_deadlines

JOB_CHUNK = 5000
MAX_UPLOAD_BYTES = 100 * 1024 * 1024


class FsParams(BaseModel):
    path: str = Field(min_length=1)


class S3Params(BaseModel):
    endpoint: str = ""
    bucket: str = Field(min_length=1)
    prefix: str = ""
    access_key: str = ""
    secret_key: str = ""

    @field_validator("endpoint")
    @classmethod
    def _scheme(cls, value: str) -> str:
        if value and urlparse(value).scheme not in ("http", "https"):
            raise ValueError("Адрес должен начинаться с http:// или https://")
        return value


def resolve_fs_path(raw: str) -> Path:
    """Каталог источника обязан лежать внутри DATASETS_DIR (иначе сканировался бы любой путь)."""
    root = get_settings().datasets_dir.resolve()
    candidate = (root / raw).resolve()  # абсолютный raw перекрывает root — проверяем ниже
    if candidate != root and not candidate.is_relative_to(root):
        raise ValidationFailed(f"Каталог должен находиться внутри «{root}».")
    return candidate


def validate_params(kind: str, raw: dict[str, str]) -> dict[str, Any]:
    try:
        if kind == "fs":
            params = FsParams.model_validate({"path": raw.get("fs_path", "").strip()})
            resolve_fs_path(params.path)
            return params.model_dump()
        if kind == "s3":
            return S3Params.model_validate(
                {
                    "endpoint": raw.get("s3_endpoint", "").strip(),
                    "bucket": raw.get("s3_bucket", "").strip(),
                    "prefix": raw.get("s3_prefix", "").strip(),
                    "access_key": raw.get("s3_access_key", "").strip(),
                    "secret_key": raw.get("s3_secret_key", "").strip(),
                }
            ).model_dump()
    except ValidationError as exc:
        err = exc.errors()[0]
        field = str(err["loc"][0]) if err["loc"] else ""
        if err["type"] == "value_error":
            raise ValidationFailed(str(err["msg"]).removeprefix("Value error, ")) from None
        raise ValidationFailed(f"Поле «{field}» источника заполнено неверно.") from None
    raise ValidationFailed("Неизвестный тип источника. Допустимы: fs, s3.")


def build_connector(source: Source, crypto: Crypto | None = None) -> SourceConnector:
    params = (crypto or get_crypto()).decrypt_json(source.params_encrypted)
    if source.kind == "fs":
        return FsSource(resolve_fs_path(params["path"]))
    if source.kind == "s3":
        client = boto3.client(
            "s3",
            endpoint_url=params["endpoint"] or None,
            aws_access_key_id=params["access_key"] or None,
            aws_secret_access_key=params["secret_key"] or None,
            region_name="us-east-1",
        )
        return S3Source(client, params["bucket"], params["prefix"])
    raise ValidationFailed("Неизвестный тип источника.")


async def get_source(session: AsyncSession, source_id: int) -> Source:
    source = await session.get(Source, source_id)
    if source is None:
        raise NotFound("Источник не найден.")
    return source


async def save_source(
    session: AsyncSession, form: dict[str, str], source_id: int | None = None
) -> Source:
    name = form.get("name", "").strip()
    kind = form.get("kind", "").strip()
    if not name or len(name) > 128:
        raise ValidationFailed("Название источника: от 1 до 128 символов.")
    crypto = get_crypto()
    source = await get_source(session, source_id) if source_id else None
    if source is not None:
        kind = source.kind  # тип менять нельзя
        old = crypto.decrypt_json(source.params_encrypted)
        # пустой секрет в форме = оставить прежний
        for key in ("s3_access_key", "s3_secret_key"):
            if not form.get(key, "").strip():
                form = {**form, key: old.get(key.removeprefix("s3_"), "")}
    params = validate_params(kind, form)
    if await session.scalar(
        select(Source.id).where(Source.name == name, Source.id != (source_id or 0))
    ):
        raise Conflict(f"Источник «{name}» уже существует.")
    if source is None:
        source = Source(name=name, kind=kind, params_encrypted=crypto.encrypt_json(params))
        session.add(source)
    else:
        source.name = name
        source.params_encrypted = crypto.encrypt_json(params)
    await session.flush()
    return source


async def import_trace(
    session: AsyncSession,
    name: str,
    data: bytes,
    *,
    seed: int,
    deferrable_share: float,
) -> Trace:
    if not data:
        raise ValidationFailed("Файл пустой.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValidationFailed("Файл слишком большой (максимум 100 МБ).")
    if not 0 <= deferrable_share <= 1:
        raise ValidationFailed("Доля откладываемых заданий должна быть от 0 до 1.")
    digest = hashlib.sha256(data).hexdigest()
    if await session.scalar(select(Trace.id).where(Trace.sha256 == digest)):
        raise Conflict("Эта трасса уже импортирована.")
    parsed = SwfTraceSource(data, name).parse()
    assign_deadlines(parsed.jobs, seed, deferrable_share)
    report = {**parsed.report, "seed": seed, "deferrable_share": deferrable_share}
    trace = Trace(
        name=name[:255], format="swf", jobs_count=len(parsed.jobs), sha256=digest, report=report
    )
    session.add(trace)
    await session.flush()
    rows: list[dict[str, Any]] = [
        {
            "trace_id": trace.id,
            "external_id": j.external_id,
            "submit_ts": j.submit_ts,
            "runtime_s": j.runtime_s,
            "procs": j.procs,
            "requested_time_s": j.requested_time_s,
            "deadline_ts": j.deadline_ts,
            "deferrable": j.deferrable,
            "input_dataset_ids": [],
            "command_hash": j.command_hash,
        }
        for j in parsed.jobs
    ]
    for start in range(0, len(rows), JOB_CHUNK):
        await session.execute(insert(Job), rows[start : start + JOB_CHUNK])
    return trace
