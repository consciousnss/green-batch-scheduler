"""S2 — S1 + выключение простаивающих узлов и включение по требованию."""

from app.scheduling.base import Context
from app.scheduling.easy import EasyBackfill
from app.simulator.api import PowerOff, WakeAt
from app.simulator.model import TIME_EPS, NodeState


class PowerOffIdle(EasyBackfill):
    name = "S2"
    title = "S1 + выключение простаивающих узлов"

    def provision(self, ctx: Context) -> None:
        """Включаем узлы, если спрос ожидающих заданий превышает свободные и загружающиеся ядра."""
        booting = sum(n.cores for n in ctx.state.nodes if n.state == NodeState.BOOTING)
        deficit = sum(j.procs for j in ctx.queue) - ctx.free_total - booting
        for node in ctx.state.nodes:
            if deficit <= 0:
                break
            if node.state == NodeState.OFF:
                ctx.power_on(node)
                deficit -= node.cores

    def reclaim(self, ctx: Context) -> None:
        if ctx.queue:
            return  # есть ожидающие задания — узлы ещё понадобятся
        timeout = self.params.idle_timeout_s
        powered = sum(
            1
            for n in ctx.state.nodes
            if n.state in (NodeState.IDLE, NodeState.BUSY, NodeState.BOOTING)
        )
        idle = [
            n
            for n in ctx.state.nodes
            if n.state == NodeState.IDLE
            and ctx.free.get(n.id) == n.cores
            and n.idle_since is not None
        ]
        # дольше всех простаивающие первыми; при равенстве — с большим номером
        # (first-fit заполняет младшие номера, старшие освобождаются первыми)
        for node in sorted(idle, key=lambda n: (n.idle_since or 0.0, -n.id)):
            due = (node.idle_since or 0.0) + timeout
            if ctx.now + TIME_EPS >= due:
                if powered > self.params.min_on:
                    ctx.actions.append(PowerOff(node.id))
                    ctx.powered_off.add(node.id)
                    powered -= 1
            else:
                ctx.actions.append(WakeAt(due))
