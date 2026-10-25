"""S0 — FIFO, все узлы включены. Базовая линия сравнения.

Класс задаёт каркас решения (`plan`); следующие стратегии переопределяют по одному шагу:
`select_queue` (S4), `provision`/`reclaim` (S2), `place` (S3), `schedule` (S1).
"""

from app.scheduling.base import Context
from app.scheduling.params import StrategyParams
from app.simulator.api import Action, ClusterState, SimEvent


class FifoScheduler:
    name = "S0"
    title = "FIFO, всё включено"

    def __init__(self, params: StrategyParams | None = None) -> None:
        self.params = params or StrategyParams()

    def on_event(self, state: ClusterState, event: SimEvent) -> list[Action]:
        ctx = Context(state)
        self.select_queue(ctx)
        self.provision(ctx)
        self.schedule(ctx)
        self.reclaim(ctx)
        return ctx.actions

    # --- шаги, которые переопределяют стратегии ---

    def select_queue(self, ctx: Context) -> None:
        """Какие ожидающие задания рассматривать (S4 исключает удерживаемые)."""

    def provision(self, ctx: Context) -> None:
        """Включить узлы под спрос (S2+). В S0/S1 все узлы всегда включены."""

    def reclaim(self, ctx: Context) -> None:
        """Выключить простаивающие узлы (S2+)."""

    def place(self, ctx: Context, procs: int) -> tuple[tuple[int, int], ...] | None:
        """First-fit: узлы по возрастанию номера, ядра можно брать с нескольких узлов."""
        if ctx.free_total < procs:
            return None
        allocation: list[tuple[int, int]] = []
        remaining = procs
        for node_id in sorted(ctx.free):
            take = min(remaining, ctx.free[node_id])
            allocation.append((node_id, take))
            remaining -= take
            if remaining == 0:
                break
        return tuple(allocation)

    def schedule(self, ctx: Context) -> None:
        """Строго по очереди: если первое задание не помещается, остальные ждут."""
        for job in list(ctx.queue):
            allocation = self.place(ctx, job.procs)
            if allocation is None:
                break
            ctx.start(job, allocation)
