"""Метрики групп A (вычисления) и B (данные) по умолчанию.

ВСЕ опорные значения и веса — экспертные ЗАГЛУШКИ до опроса экспертов (docs/metrics.md,
«Обоснование весов»); веса равные, как допускает монография до накопления статистики.
Редактируются ролью planner в каталоге метрик.
"""

from app.toxicity.metrics import GROUP_A, GROUP_B, MetricDef

SOURCE = "ЗАГЛУШКА: экспертная оценка, TODO — опрос экспертов (docs/metrics.md)"


def _m(
    code: str,
    title: str,
    unit: str,
    good: float,
    bad: float,
    *,
    relative: bool = False,
    group: str = GROUP_A,
) -> MetricDef:
    return MetricDef(code, group, title, unit, good, bad, 1.0, relative, SOURCE)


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
    _m("c_redundant_energy", "Доля энергии на повторные вычисления", "доля", 0.02, 0.20),
)

DEFAULT_GROUP_B: tuple[MetricDef, ...] = (
    _m("d_dup_share", "Доля копий дубликатов по объёму", "доля", 0.02, 0.20, group=GROUP_B),
    _m("d_version_share", "Доля устаревших версий по объёму", "доля", 0.02, 0.20, group=GROUP_B),
    _m("d_dark_share", "Доля «тёмных» данных по объёму", "доля", 0.05, 0.30, group=GROUP_B),
    _m(
        "d_nometa_share",
        "Доля записей без владельца и категории",
        "доля",
        0.02,
        0.20,
        group=GROUP_B,
    ),
    _m("d_anomaly_share", "Доля аномальных записей", "доля", 0.01, 0.10, group=GROUP_B),
    _m(
        "d_overdue_share",
        "Доля данных с истёкшим сроком хранения",
        "доля",
        0.02,
        0.20,
        group=GROUP_B,
    ),
    _m(
        "d_unbacked_share",
        "Доля данных вне актуальной резервной копии",
        "доля",
        0.05,
        0.50,
        group=GROUP_B,
    ),
)

ALL_DEFAULTS: tuple[MetricDef, ...] = DEFAULT_GROUP_A + DEFAULT_GROUP_B

#: Веса составляющих индекса (docs/metrics.md). TODO: подтвердить экспертами
W_COMPUTE = 0.7
W_DATA = 0.3
