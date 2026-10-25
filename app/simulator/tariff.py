"""Тарифная модель: зоны суток с ценой руб/кВт·ч и коэффициентом выбросов сети."""

import math
from bisect import bisect_right
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from app.simulator.errors import SimulationError

DAY_S = 86400.0
HOUR_S = 3600.0


@dataclass(frozen=True, slots=True)
class TariffZone:
    name: str
    start_hour: int
    end_hour: int
    rub_per_kwh: float


class TariffModel:
    """Зоны покрывают сутки [0; 24) подряд без пропусков. `offset_s` — сдвиг начала симуляции
    относительно полуночи (t=0 симуляции соответствует `offset_s` секунд от начала суток)."""

    def __init__(
        self, zones: Sequence[TariffZone], co2_kg_per_kwh: float, offset_s: float = 0.0
    ) -> None:
        ordered = sorted(zones, key=lambda z: z.start_hour)
        expected = 0
        for z in ordered:
            if z.start_hour != expected or z.end_hour <= z.start_hour:
                raise SimulationError(
                    "Зоны тарифа должны покрывать сутки подряд, начиная с 0 часов."
                )
            if z.rub_per_kwh < 0:
                raise SimulationError("Цена электроэнергии не может быть отрицательной.")
            expected = z.end_hour
        if not ordered or expected != 24:
            raise SimulationError("Зоны тарифа должны покрывать сутки целиком (до 24 часов).")
        if co2_kg_per_kwh < 0:
            raise SimulationError("Коэффициент выбросов не может быть отрицательным.")
        self.zones: tuple[TariffZone, ...] = tuple(ordered)
        self.co2_kg_per_kwh = co2_kg_per_kwh
        self.offset_s = offset_s
        self._starts = [z.start_hour * HOUR_S for z in ordered]

    @property
    def min_price(self) -> float:
        return min(z.rub_per_kwh for z in self.zones)

    def _local(self, t: float) -> float:
        return (t + self.offset_s) % DAY_S

    def zone_at(self, t: float) -> TariffZone:
        return self.zones[bisect_right(self._starts, self._local(t)) - 1]

    def next_boundary(self, t: float) -> float:
        """Ближайшее время строго после `t`, когда меняется зона (или начинаются новые сутки)."""
        local = self._local(t)
        idx = bisect_right(self._starts, local)
        target = self._starts[idx] if idx < len(self._starts) else DAY_S
        return max(t + (target - local), math.nextafter(t, math.inf))

    def segments(self, t0: float, t1: float) -> Iterator[tuple[TariffZone, float]]:
        """Разбивает [t0; t1) по границам зон: (зона, длительность, с)."""
        t = t0
        while t < t1:
            end = min(self.next_boundary(t), t1)
            yield self.zone_at(t), end - t
            t = end
