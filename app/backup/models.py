from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

import app.auth.models  # noqa: F401  (внешний ключ на auth.users)
from app.core.clock import utcnow
from app.core.db import Audited, Base

_OPS = {"schema": "ops"}


class Backup(Audited, Base):
    """Копия в цепочке «полное + инкрементальные». Источник истины — манифест в хранилище."""

    __tablename__ = "backups"
    __table_args__ = _OPS

    id: Mapped[int] = mapped_column(primary_key=True)
    uid: Mapped[str] = mapped_column(String(48), unique=True)
    kind: Mapped[str] = mapped_column(String(16))  # full | incremental
    parent_uid: Mapped[str | None] = mapped_column(String(48))
    status: Mapped[str] = mapped_column(String(16), default="running")  # running|done|failed
    message: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: объём новых объектов этой копии (в хранилище, после шифрования)
    size_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    entries_count: Mapped[int] = mapped_column(Integer, default=0)
    alembic_revision: Mapped[str | None] = mapped_column(String(32))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    verify_status: Mapped[str | None] = mapped_column(String(16))  # ok | failed
    verify_message: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("auth.users.id", ondelete="SET NULL"))
    task_id: Mapped[str | None] = mapped_column(String(64))


class BackupFile(Base):
    __tablename__ = "backup_files"
    __table_args__ = _OPS

    backup_id: Mapped[int] = mapped_column(
        ForeignKey("ops.backups.id", ondelete="CASCADE"), primary_key=True
    )
    path: Mapped[str] = mapped_column(String(1024), primary_key=True)
    size: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(16))  # added | changed | deleted


class Restore(Audited, Base):
    """Восстановление из копии в отдельный каталог и БД (демонстрация и проверка)."""

    __tablename__ = "restores"
    __table_args__ = _OPS

    id: Mapped[int] = mapped_column(primary_key=True)
    backup_uid: Mapped[str] = mapped_column(String(48))
    status: Mapped[str] = mapped_column(String(16), default="running")
    message: Mapped[str | None] = mapped_column(Text)
    target_dir: Mapped[str | None] = mapped_column(String(512))
    target_db: Mapped[str | None] = mapped_column(String(64))
    files_checked: Mapped[int] = mapped_column(Integer, default=0)
    tables_checked: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("auth.users.id", ondelete="SET NULL"))
    task_id: Mapped[str | None] = mapped_column(String(64))
