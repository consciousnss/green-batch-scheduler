from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

import app.experiments.models  # noqa: F401  (внешний ключ на sim.experiments)
from app.core.clock import utcnow
from app.core.db import Audited, Base

_ECO = {"schema": "eco"}


class MetricDefRow(Audited, Base):
    """Определение метрики: опорные значения шкалы Харрингтона, вес и источник."""

    __tablename__ = "metric_defs"
    __table_args__ = _ECO

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    group: Mapped[str] = mapped_column(String(1))  # A — вычисления, B — данные
    title: Mapped[str] = mapped_column(String(255))
    unit: Mapped[str] = mapped_column(String(32), default="")
    x_good: Mapped[float] = mapped_column(Float)
    x_bad: Mapped[float] = mapped_column(Float)
    weight: Mapped[float] = mapped_column(Float)
    relative_to_baseline: Mapped[bool] = mapped_column(Boolean, default=False)
    weight_source: Mapped[str] = mapped_column(Text)


class Recommendation(Base):
    __tablename__ = "recommendations"
    __table_args__ = _ECO

    id: Mapped[int] = mapped_column(primary_key=True)
    experiment_id: Mapped[int] = mapped_column(
        ForeignKey("sim.experiments.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(16))
    from_code: Mapped[str] = mapped_column(String(8))
    to_code: Mapped[str] = mapped_column(String(8))
    text: Mapped[str] = mapped_column(Text)
    delta_kwh_year: Mapped[float] = mapped_column(Float)
    delta_rub_year: Mapped[float] = mapped_column(Float)
    delta_co2_year: Mapped[float] = mapped_column(Float)
    delta_deadline_miss: Mapped[float] = mapped_column(Float)
    delta_wait_h: Mapped[float] = mapped_column(Float)
    delta_gb: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    index_before: Mapped[float] = mapped_column(Float)
    index_after: Mapped[float] = mapped_column(Float)
    inputs: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
