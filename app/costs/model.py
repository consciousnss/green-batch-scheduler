"""Стоимость и энергия хранения по удельным показателям (чистая модель без БД)."""

from dataclasses import dataclass

GB = 1024**3
TB = 1024**4
HOURS_PER_YEAR = 8760


@dataclass(frozen=True, slots=True)
class StorageRates:
    rub_per_gb_month: float
    w_per_tb: float
    pue: float = 1.0

    def __post_init__(self) -> None:
        if self.rub_per_gb_month < 0 or self.w_per_tb < 0 or self.pue < 1.0:
            raise ValueError("Удельные показатели хранения некорректны (PUE не меньше 1).")

    def monthly_cost_rub(self, size_bytes: int | float) -> float:
        return size_bytes / GB * self.rub_per_gb_month

    def annual_energy_kwh(self, size_bytes: int | float) -> float:
        """E = ТБ · Вт/ТБ · 8760 ч / 1000 · PUE."""
        return size_bytes / TB * self.w_per_tb * HOURS_PER_YEAR / 1000 * self.pue


@dataclass(frozen=True, slots=True)
class CostReport:
    total_bytes: int
    redundant_bytes: int  # объединение: копии дубликатов, устаревшие версии, тёмные данные
    dark_bytes: int
    monthly_cost_rub: float
    annual_energy_kwh: float
    redundant_monthly_rub: float
    redundant_annual_kwh: float

    @property
    def redundant_share(self) -> float:
        return self.redundant_bytes / self.total_bytes if self.total_bytes else 0.0

    @property
    def dark_share(self) -> float:
        return self.dark_bytes / self.total_bytes if self.total_bytes else 0.0


def cost_report(
    rates: StorageRates, total_bytes: int, redundant_bytes: int, dark_bytes: int
) -> CostReport:
    if not 0 <= dark_bytes <= total_bytes or not 0 <= redundant_bytes <= total_bytes:
        raise ValueError("Объём избыточных данных не может превышать общий объём.")
    return CostReport(
        total_bytes,
        redundant_bytes,
        dark_bytes,
        rates.monthly_cost_rub(total_bytes),
        rates.annual_energy_kwh(total_bytes),
        rates.monthly_cost_rub(redundant_bytes),
        rates.annual_energy_kwh(redundant_bytes),
    )
