from datetime import datetime
from typing import Any

from sqlalchemy import (
    ARRAY,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.clock import utcnow
from app.core.db import Audited, Base

_SCHEMA = {"schema": "catalog"}


class Source(Audited, Base):
    """Источник данных (каталог ФС или S3-бакет). Параметры хранятся зашифрованными (Fernet)."""

    __tablename__ = "sources"
    __table_args__ = _SCHEMA
    __audit_mask__ = frozenset({"params_encrypted"})

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    kind: Mapped[str] = mapped_column(String(16))  # fs | s3
    params_encrypted: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_scan_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_scan_status: Mapped[str | None] = mapped_column(String(16))  # running | ok | failed
    last_scan_message: Mapped[str | None] = mapped_column(Text)


class Dataset(Audited, Base):
    __tablename__ = "datasets"
    __table_args__ = (UniqueConstraint("source_id", "path"), _SCHEMA)

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("catalog.sources.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(255), index=True)
    type: Mapped[str | None] = mapped_column(String(32), index=True)
    category: Mapped[str | None] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("auth.users.id", ondelete="SET NULL"))
    owner_label: Mapped[str | None] = mapped_column(String(128))  # владелец в источнике
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    modified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accessed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    sha256: Mapped[str | None] = mapped_column(String(64), index=True)
    path: Mapped[str] = mapped_column(String(1024))
    version_of_id: Mapped[int | None] = mapped_column(
        ForeignKey("catalog.datasets.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(16), default="active")  # active|archived|missing


class Trace(Audited, Base):
    __tablename__ = "traces"
    __table_args__ = _SCHEMA

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    format: Mapped[str] = mapped_column(String(16), default="swf")
    jobs_count: Mapped[int] = mapped_column(Integer, default=0)
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    report: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)  # отчёт об импорте


class Job(Base):
    """Задание. Не `Audited`: трассы содержат десятки тысяч строк, журнал ведётся по `Trace`."""

    __tablename__ = "jobs"
    __table_args__ = _SCHEMA

    id: Mapped[int] = mapped_column(primary_key=True)
    trace_id: Mapped[int | None] = mapped_column(
        ForeignKey("catalog.traces.id", ondelete="CASCADE"), index=True
    )
    external_id: Mapped[int | None] = mapped_column(Integer)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("auth.users.id", ondelete="SET NULL"))
    submit_ts: Mapped[float] = mapped_column(Float)  # секунды от начала трассы
    runtime_s: Mapped[float] = mapped_column(Float)
    procs: Mapped[int] = mapped_column(Integer)
    requested_time_s: Mapped[float] = mapped_column(Float)
    deadline_ts: Mapped[float | None] = mapped_column(Float)
    deferrable: Mapped[bool] = mapped_column(Boolean, default=False)
    input_dataset_ids: Mapped[list[int]] = mapped_column(ARRAY(Integer), default=list)
    command_hash: Mapped[str | None] = mapped_column(String(64), index=True)


class NodeProfile(Audited, Base):
    __tablename__ = "node_profiles"
    __table_args__ = _SCHEMA

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    cores: Mapped[int] = mapped_column(Integer)
    p_idle_w: Mapped[float] = mapped_column(Float)
    p_max_w: Mapped[float] = mapped_column(Float)
    p_off_w: Mapped[float] = mapped_column(Float)
    p_boot_w: Mapped[float] = mapped_column(Float)
    boot_s: Mapped[float] = mapped_column(Float)
    shutdown_s: Mapped[float] = mapped_column(Float)
    source: Mapped[str] = mapped_column(Text)  # откуда взяты значения (SPECpower, паспорт…)


class Tariff(Audited, Base):
    __tablename__ = "tariffs"
    __table_args__ = _SCHEMA

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    # [{"name": "ночь", "start_hour": 0, "end_hour": 7, "rub_per_kwh": 3.5}, ...] — покрывают 0..24
    zones: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    co2_kg_per_kwh: Mapped[float] = mapped_column(Float)
    source: Mapped[str] = mapped_column(Text)
