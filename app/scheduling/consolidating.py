"""S3 — S2 + консолидация: размещение best-fit, чтобы чаще освобождались целые узлы."""

from app.scheduling.base import Context
from app.scheduling.poweroff import PowerOffIdle


class Consolidating(PowerOffIdle):
    name = "S3"
    title = "S2 + консолидация (best-fit)"

    def place(self, ctx: Context, procs: int) -> tuple[tuple[int, int], ...] | None:
        """Задание целиком на узел с наименьшим достаточным остатком; иначе — раскладка по узлам.

        При раскладке сначала добиваем частично занятые узлы (по возрастанию свободных ядер),
        затем берём пустые, чтобы остальные пустые узлы можно было выключить.
        """
        if ctx.free_total < procs:
            return None
        fitting = [n for n, free in ctx.free.items() if free >= procs]
        if fitting:
            best = min(fitting, key=lambda n: (ctx.free[n], n))
            return ((best, procs),)

        def key(node_id: int) -> tuple[int, int, int]:
            empty = ctx.free[node_id] == ctx.node(node_id).cores
            return (1 if empty else 0, ctx.free[node_id], node_id)

        allocation: list[tuple[int, int]] = []
        remaining = procs
        for node_id in sorted(ctx.free, key=key):
            take = min(remaining, ctx.free[node_id])
            allocation.append((node_id, take))
            remaining -= take
            if remaining == 0:
                break
        return tuple(allocation)
