"""S1 — EASY backfilling: S0 + запуск заданий из хвоста очереди вне очереди."""

from app.scheduling.base import Context
from app.scheduling.fifo import FifoScheduler
from app.simulator.api import RunningView
from app.simulator.model import JobSpec


class EasyBackfill(FifoScheduler):
    name = "S1"
    title = "EASY backfilling"

    def reservation(self, ctx: Context, head: JobSpec) -> tuple[float, int] | None:
        """Резервация первого задания: (shadow_time, extra) или None, если ядер не хватит.

        shadow_time — самый ранний момент, когда head гарантированно сможет стартовать по
        оценкам пользователей (start + requested); extra — ядра, которые в этот момент
        останутся лишними после старта head. Завершение, оценённое раньше `now`
        (пользователь занизил время), считаем наступающим сейчас.
        """
        releases: list[tuple[float, int]] = list(ctx.boot_events)
        running: list[RunningView] = [*ctx.state.running, *ctx.started]
        for r in running:
            releases.append((max(r.expected_end, ctx.now), r.job.procs))
        available = ctx.free_total
        for when, cores in sorted(releases):
            available += cores
            if available >= head.procs:
                return when, available - head.procs
        return None

    def schedule(self, ctx: Context) -> None:
        super().schedule(ctx)  # запускаем всё, что помещается подряд с начала очереди
        if len(ctx.queue) < 2:
            return
        reservation = self.reservation(ctx, ctx.queue[0])
        if reservation is None:
            return  # резервацию не построить — не рискуем задержать первое задание
        shadow, extra = reservation
        for job in list(ctx.queue[1:]):
            allocation = self.place(ctx, job.procs)
            if allocation is None:
                continue
            finishes_before = ctx.now + job.requested <= shadow
            if finishes_before or job.procs <= extra:
                if not finishes_before:
                    extra -= job.procs
                ctx.start(job, allocation)
