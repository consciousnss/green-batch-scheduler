"""Метрики группы A по умолчанию.

ВСЕ опорные значения и веса — экспертные ЗАГЛУШКИ до опроса экспертов (docs/metrics.md,
«Обоснование весов»); веса равные, как допускает монография до накопления статистики.
Редактируются ролью planner в каталоге метрик.
"""

from app.toxicity.metrics import GROUP_A, MetricDef

SOURCE = "ЗАГЛУШКА: экспертная оценка, TODO — опрос экспертов (docs/metrics.md)"


def _m(
    code: str,
    title: str,
    unit: str,
    good: float,
    bad: float,
    *,
    relative: bool = False,
) -> MetricDef:
    return MetricDef(code, GROUP_A, title, unit, good, bad, 1.0, relative, SOURCE)


DEFAULT_GROUP_A: tuple[MetricDef, ...] = (
    _m("c_energy", "Энергопотребление объекта", "доля от S0", 0.8, 1.0, relative=True),
    _m("c_idle_share", "Доля энергии простоя", "доля", 0.05, 0.30),
    _m("c_util", "Средняя загрузка", "доля", 0.80, 0.40),
    _m("c_kwh_per_cpuh", "Энергия на ядро·ч", "доля от S0", 0.8, 1.0, relative=True),
    _m("c_cost", "Стоимость электроэнергии", "доля от S0", 0.8, 1.0, relative=True),
    _m("c_peak_share", "Доля энергии в дорогих зонах", "доля", 0.30, 0.70),
    _m("c_co2", "Выбросы CO₂", "доля от S0", 0.8, 1.0, relative=True),
    _m("c_deadline_miss", "Доля сорванных дедлайнов", "доля", 0.02, 0.20),
    _m("c_wait", "Среднее ожидание", "ч", 0.5, 12.0),
)
