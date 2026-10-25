from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

import app.auth.models  # noqa: F401  (внешние ключи на auth.users)
import app.catalog.models  # noqa: F401  (внешний ключ на catalog.datasets)
from app.core.clock import utcnow
from app.core.db import Audited, Base

_OPS = {"schema": "ops"}

OPEN_STATUSES = ("requested", "approved")


class RetentionRule(Audited, Base):
    """Срок хранения датасетов категории и действие по его истечении."""

    __tablename__ = "retention_rules"
    __table_args__ = _OPS

    id: Mapped[int] = mapped_column(primary_key=True)
    category: Mapped[str] = mapped_column(String(64), unique=True)
    keep_days: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(16))  # archive | delete
    created_by: Mapped[int | None] = mapped_column(ForeignKey("auth.users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class DeletionRequest(Audited, Base):
    """Заявка на архивирование или удаление: заявка → подтверждение → исполнение."""

    __tablename__ = "deletion_requests"
    __table_args__ = _OPS

    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[int | None] = mapped_column(
        ForeignKey("catalog.datasets.id", ondelete="SET NULL"), index=True
    )
    #: снимок датасета на момент заявки: журнал остаётся понятным после удаления записи
    dataset_name: Mapped[str] = mapped_column(String(255))
    dataset_path: Mapped[str] = mapped_column(String(1024))
    action: Mapped[str] = mapped_column(String(16))  # archive | delete
    reason: Mapped[str | None] = mapped_column(Text)
    #: requested | approved | rejected | executed | failed
    status: Mapped[str] = mapped_column(String(16), default="requested", index=True)
    rule_id: Mapped[int | None] = mapped_column(
        ForeignKey("ops.retention_rules.id", ondelete="SET NULL")
    )
    requested_by: Mapped[int | None] = mapped_column(
        ForeignKey("auth.users.id", ondelete="SET NULL")
    )  # NULL — заявку создала система по правилу
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("auth.users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    executed_by: Mapped[int | None] = mapped_column(
        ForeignKey("auth.users.id", ondelete="SET NULL")
    )
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    message: Mapped[str | None] = mapped_column(Text)
