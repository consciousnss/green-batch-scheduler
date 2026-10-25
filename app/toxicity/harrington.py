"""Обратная шкала желательности Харрингтона (docs/metrics.md, Абашин п. 6.2).

Линейное преобразование y = a + b·x подбирается так, чтобы y(x_good) = 1.500 (d = 0.8)
и y(x_bad) = −0.476 (d = 0.2); d = exp(−exp(−y)), токсичность tox = 1 − d.
"""

import math
from dataclasses import dataclass

Y_GOOD = 1.5
Y_BAD = -0.476

#: Шкала оценки токсичности (табл. 6.2.1 монографии): верхняя граница и название
CATEGORIES: tuple[tuple[float, str], ...] = (
    (0.19, "очень хорошо"),
    (0.36, "хорошо"),
    (0.62, "удовлетворительно"),
    (0.79, "плохо"),
    (1.0, "очень плохо"),
)


@dataclass(frozen=True, slots=True)
class Scale:
    """x_good — значение с желательностью 0.8, x_bad — с желательностью 0.2."""

    x_good: float
    x_bad: float

    def __post_init__(self) -> None:
        if math.isclose(self.x_good, self.x_bad):
            raise ValueError("Опорные значения x_good и x_bad должны различаться.")

    def y(self, x: float) -> float:
        b = (Y_GOOD - Y_BAD) / (self.x_good - self.x_bad)
        return Y_GOOD + b * (x - self.x_good)

    def desirability(self, x: float) -> float:
        # exp(−y) переполняется при очень «плохом» x: желательность там и так 0
        y = self.y(x)
        if y < -700:
            return 0.0
        return math.exp(-math.exp(-y))

    def toxicity(self, x: float) -> float:
        return 1.0 - self.desirability(x)


def category(tox: float) -> str:
    """Словесная оценка токсичности по шкале монографии."""
    for upper, name in CATEGORIES:
        if tox <= upper + 0.005:  # границы шкалы заданы с точностью до сотых
            return name
    return CATEGORIES[-1][1]
