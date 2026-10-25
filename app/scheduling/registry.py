from app.scheduling.consolidating import Consolidating
from app.scheduling.easy import EasyBackfill
from app.scheduling.fifo import FifoScheduler
from app.scheduling.params import StrategyParams
from app.scheduling.poweroff import PowerOffIdle
from app.scheduling.timeshift import TimeShift

STRATEGIES: dict[str, type[FifoScheduler]] = {
    "S0": FifoScheduler,
    "S1": EasyBackfill,
    "S2": PowerOffIdle,
    "S3": Consolidating,
    "S4": TimeShift,
}


def build_scheduler(code: str, params: StrategyParams | None = None) -> FifoScheduler:
    try:
        return STRATEGIES[code](params)
    except KeyError:
        raise ValueError(
            f"Неизвестная стратегия «{code}». Доступны: {', '.join(STRATEGIES)}."
        ) from None
