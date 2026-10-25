from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

import app.auth.models  # noqa: F401  (внешний ключ на auth.users)
from app.core.clock import utcnow
from app.core.db import Audited, Base


class DuplicateDecision(Audited, Base):
    """Решение planner по группе дубликатов; ключ — SHA-256, поэтому переживает пересканирование."""

    __tablename__ = "duplicate_decisions"
    __table_args__ = {"schema": "eco"}

    sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    status: Mapped[str] = mapped_column(String(16))  # confirmed | rejected
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("auth.users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
