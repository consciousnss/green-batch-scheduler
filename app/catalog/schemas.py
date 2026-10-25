"""Pydantic-схемы форм каталога. Сообщения об ошибках — по-русски (идут в UI)."""

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator, model_validator


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


AwareDatetime = Annotated[datetime, AfterValidator(lambda v: _aware(v))]


class _Form(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)


class DatasetIn(_Form):
    name: str = Field(min_length=1, max_length=255)
    type: str | None = Field(default=None, max_length=32)
    category: str | None = Field(default=None, max_length=64)
    size_bytes: int = Field(default=0, ge=0)
    path: str = Field(min_length=1, max_length=1024)
    owner_id: int | None = None
    created_at: AwareDatetime | None = None
    modified_at: AwareDatetime | None = None
    accessed_at: AwareDatetime | None = None
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    status: Literal["active", "archived", "missing"] = "active"


class JobIn(_Form):
    external_id: int | None = None
    owner_id: int | None = None
    submit_ts: float = Field(ge=0)
    runtime_s: float = Field(gt=0)
    procs: int = Field(ge=1)
    requested_time_s: float = Field(gt=0)
    deadline_ts: float | None = Field(default=None, ge=0)
    deferrable: bool = False
    command_hash: str | None = Field(default=None, max_length=64)


class NodeProfileIn(_Form):
    name: str = Field(min_length=1, max_length=128)
    cores: int = Field(ge=1)
    p_idle_w: float = Field(ge=0)
    p_max_w: float = Field(ge=0)
    p_off_w: float = Field(ge=0)
    p_boot_w: float = Field(ge=0)
    boot_s: float = Field(ge=0)
    shutdown_s: float = Field(ge=0)
    source: str = Field(min_length=1)

    @model_validator(mode="after")
    def _power_order(self) -> "NodeProfileIn":
        if not (self.p_off_w <= self.p_idle_w <= self.p_max_w):
            raise ValueError("Должно выполняться P выкл ≤ P простоя ≤ P максимум.")
        return self


def parse_zones(text: str) -> list[dict[str, Any]]:
    """Формат: по строке на зону — `название; с_часа; по_час; руб/кВт·ч`."""
    zones: list[dict[str, Any]] = []
    for number, line in enumerate(text.strip().splitlines(), start=1):
        parts = [p.strip() for p in line.split(";")]
        if len(parts) != 4:
            raise ValueError(f"Строка {number}: ожидается «название; с_часа; по_час; цена».")
        try:
            start, end, price = int(parts[1]), int(parts[2]), float(parts[3].replace(",", "."))
        except ValueError:
            raise ValueError(f"Строка {number}: часы — целые числа, цена — число.") from None
        zones.append({"name": parts[0], "start_hour": start, "end_hour": end, "rub_per_kwh": price})
    return zones


def validate_zones(zones: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not zones:
        raise ValueError("Укажите хотя бы одну зону.")
    expected_start = 0
    for z in sorted(zones, key=lambda z: z["start_hour"]):
        if not z["name"]:
            raise ValueError("У каждой зоны должно быть название.")
        if z["start_hour"] != expected_start or z["end_hour"] <= z["start_hour"]:
            raise ValueError("Зоны должны идти подряд без пропусков и пересечений, начиная с 0.")
        if z["rub_per_kwh"] < 0:
            raise ValueError("Цена не может быть отрицательной.")
        expected_start = z["end_hour"]
    if expected_start != 24:
        raise ValueError("Зоны должны покрывать сутки целиком: последняя заканчивается в 24.")
    return sorted(zones, key=lambda z: z["start_hour"])


def format_zones(zones: list[dict[str, Any]]) -> str:
    return "\n".join(
        f"{z['name']}; {z['start_hour']}; {z['end_hour']}; {z['rub_per_kwh']}" for z in zones
    )


class TariffIn(_Form):
    name: str = Field(min_length=1, max_length=128)
    zones: list[dict[str, Any]]
    co2_kg_per_kwh: float = Field(ge=0)
    source: str = Field(min_length=1)

    @field_validator("zones", mode="before")
    @classmethod
    def _parse(cls, value: Any) -> Any:
        return parse_zones(value) if isinstance(value, str) else value

    @field_validator("zones")
    @classmethod
    def _check(cls, value: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return validate_zones(value)


class MetricDefIn(_Form):
    code: str = Field(min_length=1, max_length=32, pattern=r"^[a-z][a-z0-9_]*$")
    group: Literal["A", "B"] = "A"
    title: str = Field(min_length=1, max_length=255)
    unit: str = Field(default="", max_length=32)
    x_good: float
    x_bad: float
    weight: float = Field(ge=0)
    relative_to_baseline: bool = False
    weight_source: str = Field(min_length=1)

    @model_validator(mode="after")
    def _references_differ(self) -> "MetricDefIn":
        if self.x_good == self.x_bad:
            raise ValueError("Опорные значения «хорошо» и «плохо» должны различаться.")
        return self


class StorageProfileIn(_Form):
    name: str = Field(min_length=1, max_length=128)
    rub_per_gb_month: float = Field(ge=0)
    w_per_tb: float = Field(ge=0)
    pue: float = Field(ge=1.0, le=3.0)
    source: str = Field(min_length=1)
