import enum
from datetime import datetime

from sqlalchemy import DateTime, Enum, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.clock import utcnow
from app.core.db import Audited, Base


class Role(enum.StrEnum):
    OWNER = "owner"
    PLANNER = "planner"
    ADMIN = "admin"
    AUDITOR = "auditor"


ROLE_LABELS: dict[Role, str] = {
    Role.OWNER: "Владелец заданий",
    Role.PLANNER: "Инженер планирования",
    Role.ADMIN: "Администратор",
    Role.AUDITOR: "Аудитор",
}


class User(Audited, Base):
    __tablename__ = "users"
    __table_args__ = {"schema": "auth"}
    __audit_mask__ = frozenset({"password_hash"})

    id: Mapped[int] = mapped_column(primary_key=True)
    login: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[Role] = mapped_column(
        Enum(
            Role,
            native_enum=False,
            length=16,
            values_callable=lambda e: [m.value for m in e],
            name="user_role",
        )
    )
    is_active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
