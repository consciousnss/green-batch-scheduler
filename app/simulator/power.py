"""Модель мощности узла (docs/simulator.md): кусочно-постоянная по состояниям."""

from app.simulator.model import NodeProfileSpec, NodeState


def node_power(profile: NodeProfileSpec, state: NodeState, used_cores: int) -> float:
    """P = p_off (выкл.); p_boot (загрузка/выключение); p_idle + (p_max − p_idle)·u (включён)."""
    if state == NodeState.OFF:
        return profile.p_off_w
    if state in (NodeState.BOOTING, NodeState.SHUTTING_DOWN):
        return profile.p_boot_w
    utilisation = used_cores / profile.cores
    return profile.p_idle_w + (profile.p_max_w - profile.p_idle_w) * utilisation


def state_category(state: NodeState) -> str:
    """Категория для учёта энергии: busy / idle / boot / off."""
    if state == NodeState.OFF:
        return "off"
    if state in (NodeState.BOOTING, NodeState.SHUTTING_DOWN):
        return "boot"
    return "busy" if state == NodeState.BUSY else "idle"
