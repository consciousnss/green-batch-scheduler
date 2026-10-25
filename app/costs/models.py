from sqlalchemy import Float, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Audited, Base


class StorageProfile(Audited, Base):
    """Удельные показатели хранения. Используется первый профиль по номеру."""

    __tablename__ = "storage_profiles"
    __table_args__ = {"schema": "eco"}

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    rub_per_gb_month: Mapped[float] = mapped_column(Float)
    w_per_tb: Mapped[float] = mapped_column(Float)
    pue: Mapped[float] = mapped_column(Float, default=1.4)
    source: Mapped[str] = mapped_column(Text)
