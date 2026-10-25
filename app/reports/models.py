from datetime import datetime

from sqlalchemy import DateTime, Float, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class Snapshot(Base):
    """Значение одного показателя в момент снятия снимка (динамика на дашборде)."""

    __tablename__ = "snapshots"
    __table_args__ = (UniqueConstraint("ts", "metric"), {"schema": "eco"})

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    metric: Mapped[str] = mapped_column(String(48), index=True)
    value: Mapped[float] = mapped_column(Float)
    tox: Mapped[float | None] = mapped_column(Float)
