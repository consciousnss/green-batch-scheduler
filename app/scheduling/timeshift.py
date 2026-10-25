"""S4 — S3 + сдвиг во времени: откладываемые задания ждут начала дешёвой тарифной зоны."""

import math

from app.scheduling.base import Context
from app.scheduling.consolidating import Consolidating
from app.simulator.api import Hold
from app.simulator.model import TIME_EPS
from app.simulator.tariff import TariffModel


def in_cheap_zone(tariff: TariffModel, t: float) -> bool:
    return tariff.zone_at(t + TIME_EPS).rub_per_kwh <= tariff.min_price


def next_cheap_start(tariff: TariffModel, now: float) -> float:
    """Ближайший момент (не раньше `now`), когда действует дешёвая зона (минимальная цена)."""
    if in_cheap_zone(tariff, now):
        return now
    t = now
    for _ in range(len(tariff.zones) + 1):
        t = tariff.next_boundary(t)
        if in_cheap_zone(tariff, t):
            return t
    return math.inf


class TimeShift(Consolidating):
    name = "S4"
    title = "S3 + сдвиг во времени"

    def select_queue(self, ctx: Context) -> None:
        """Удерживаем откладываемые задания, если до дедлайна успеем дождаться дешёвой зоны.

        Условие: start_дешёвой_зоны + requested ≤ deadline. Иначе задание планируется как в S3.
        """
        super().select_queue(ctx)
        now = ctx.now
        cheap_now = in_cheap_zone(ctx.state.tariff, now)
        kept = []
        for job in ctx.queue:
            until = ctx.state.held.get(job.id)
            if until is not None and until > now + TIME_EPS:
                continue  # уже удерживается
            if job.deferrable and job.deadline is not None and not cheap_now:
                start_at = next_cheap_start(ctx.state.tariff, now)
                if start_at + job.requested <= job.deadline:
                    ctx.actions.append(Hold(job.id, start_at))
                    continue
            kept.append(job)
        ctx.queue = kept
