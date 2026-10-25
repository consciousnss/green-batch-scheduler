from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

import app.auth.models  # noqa: F401  (внешние ключи на auth.users; нужен в процессе воркера)
import app.catalog.models  # noqa: F401  (внешние ключи на catalog.*)
from app.core.clock import utcnow
from app.core.db import Audited, Base

_SIM = {"schema": "sim"}


class Experiment(Audited, Base):
    """Эксперимент: одна трасса, один кластер и тариф, набор стратегий, один seed."""

    __tablename__ = "experiments"
    __table_args__ = _SIM

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    trace_id: Mapped[int] = mapped_column(ForeignKey("catalog.traces.id", ondelete="RESTRICT"))
    node_profile_id: Mapped[int] = mapped_column(
        ForeignKey("catalog.node_profiles.id", ondelete="RESTRICT")
    )
    tariff_id: Mapped[int] = mapped_column(ForeignKey("catalog.tariffs.id", ondelete="RESTRICT"))
    node_count: Mapped[int] = mapped_column(Integer)
    pue: Mapped[float] = mapped_column(Float)
    seed: Mapped[int] = mapped_column(Integer)
    jobs_limit: Mapped[int | None] = mapped_column(Integer)
    strategies: Mapped[list[str]] = mapped_column(JSONB)
    #: параметры стратегий (idle_timeout_s, min_on): сохраняются вместе с результатом
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    #: определения метрик, по которым считался индекс (воспроизводимость при смене весов)
    metric_snapshot: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    #: снимок состояния данных (метрики группы B) на момент запуска
    data_stats: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(
        String(16), default="pending"
    )  # pending|running|done|failed
    message: Mapped[str | None] = mapped_column(Text)
    task_id: Mapped[str | None] = mapped_column(String(64))
    #: общий горизонт учёта, с (ADR-0009)
    horizon_s: Mapped[float | None] = mapped_column(Float)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("auth.users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Run(Base):
    """Прогон одной стратегии в рамках эксперимента."""

    __tablename__ = "runs"
    __table_args__ = _SIM

    id: Mapped[int] = mapped_column(primary_key=True)
    experiment_id: Mapped[int] = mapped_column(
        ForeignKey("sim.experiments.id", ondelete="CASCADE"), index=True
    )
    strategy: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    toxicity: Mapped[float | None] = mapped_column(Float)
    index: Mapped[float | None] = mapped_column(Float)
    category: Mapped[str | None] = mapped_column(String(32))
    #: toxicity по метрикам, веса, энергия по состояниям/зонам, числа включений, makespan
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class RunMetric(Base):
    __tablename__ = "run_metrics"
    __table_args__ = _SIM

    run_id: Mapped[int] = mapped_column(
        ForeignKey("sim.runs.id", ondelete="CASCADE"), primary_key=True
    )
    metric: Mapped[str] = mapped_column(String(32), primary_key=True)
    value: Mapped[float] = mapped_column(Float)


class PowerPoint(Base):
    """Ряд мощности ИТ (усреднённый по корзинам): мощность на [ts; ts + шаг)."""

    __tablename__ = "power_series"
    __table_args__ = _SIM

    run_id: Mapped[int] = mapped_column(
        ForeignKey("sim.runs.id", ondelete="CASCADE"), primary_key=True
    )
    ts: Mapped[float] = mapped_column(Float, primary_key=True)
    power_w: Mapped[float] = mapped_column(Float)
