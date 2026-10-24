from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class ChangeLog(Base):
    """Журнал изменений: кто, когда, что (старое/новое значение)."""

    __tablename__ = "change_log"
    __table_args__ = {"schema": "audit"}

    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("auth.users.id", ondelete="SET NULL"))
    entity: Mapped[str] = mapped_column(String(128), index=True)
    entity_id: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(16))  # insert | update | delete
    diff: Mapped[dict[str, Any]] = mapped_column(JSONB)  # {поле: [старое, новое]}


class AccessLog(Base):
    """Журнал доступа: обращения к маршрутам."""

    __tablename__ = "access_log"
    __table_args__ = {"schema": "audit"}

    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("auth.users.id", ondelete="SET NULL"))
    method: Mapped[str] = mapped_column(String(8))
    route: Mapped[str] = mapped_column(String(512))
    status: Mapped[int]
