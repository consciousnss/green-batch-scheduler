from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class StrategyParams:
    """Параметры стратегий; задаются в эксперименте и сохраняются вместе с результатом."""

    #: S2+: узел выключается, если простаивает дольше этого времени, с
    idle_timeout_s: float = 600.0
    #: S2+: минимум узлов, которые всегда включены (или загружаются)
    min_on: int = 1

    def __post_init__(self) -> None:
        if self.idle_timeout_s < 0 or self.min_on < 0:
            raise ValueError("Параметры стратегии не могут быть отрицательными.")
