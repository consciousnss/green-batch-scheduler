"""Эталонные сценарии с ручным расчётом: симулятор должен совпасть точно (допуск 1e-9).

Кластер: 2 узла × 4 ядра. Узел: P простоя 100 Вт, P макс 300 Вт, P выкл 10 Вт, P загрузки 200 Вт,
загрузка 100 с, выключение 50 с. Мощность узла = 100 + 200·u, где u = занятые ядра / 4.
PUE = 1,5. Тариф: «ночь» 0–1 ч (3600 с) по 2 руб/кВт·ч, «день» по 5 руб/кВт·ч; 0,5 кг CO2/кВт·ч.
1 кВт·ч = 3 600 000 Вт·с. Размещение — first-fit по номеру узла.

═══ Сценарий A (S0 и S1): четыре задания ═══
    J1: поступает в 0,    работает 2000 с, 4 ядра, запрошено 2500
    J2: поступает в 500,  работает 3000 с, 3 ядра, запрошено 3000
    J3: поступает в 1000, работает 1000 с, 6 ядер, запрошено 1000
    J4: поступает в 1500, работает 500 с,  1 ядро,  запрошено 600

S0 (FIFO). J1 → узел 0 (0 с). J2 → узел 1 (500 с). J3 (6 ядер) ждёт: свободно 1 ядро.
J4 стоит за J3. J1 заканчивается в 2000 — свободно 5 < 6. J2 заканчивается в 3500 — свободно 8:
J3 стартует в 3500 (узел 0: 4, узел 1: 2), следом J4 (узел 1: 1) в 3500.
Окончания: J3 — 4500, J4 — 4000. Ожидания: 0, 0, 2500, 2000. Длительность — 4500 с.

Мощность узлов по интервалам (Вт):
    узел 0: [0; 2000) 300 · [2000; 3500) 100 · [3500; 4500) 300
    узел 1: [0; 500) 100 · [500; 3500) 250 · [3500; 4000) 250 · [4000; 4500) 200
Сумма по кластеру: [0;500) 400 · [500;2000) 550 · [2000;3500) 350 · [3500;4000) 550 · [4000;4500) 500.
Энергия ИТ: узел 0 = 600 000 + 150 000 + 300 000 = 1 050 000 Вт·с,
            узел 1 = 50 000 + 750 000 + 125 000 + 100 000 = 1 025 000 Вт·с; всего 2 075 000 Вт·с.
По состояниям: busy 1 875 000, idle 200 000 (узел 0 в [2000;3500) = 150 000 и узел 1 в [0;500) = 50 000).
Граница тарифа 3600 с: ночь [0;3600) = 200 000 + 825 000 + 525 000 + 55 000 = 1 605 000 Вт·с,
день [3600;4500) = 220 000 + 250 000 = 470 000 Вт·с.
Стоимость = (1 605 000·2 + 470 000·5)·1,5 / 3 600 000 = 2,316666… руб.
Выбросы = 2 075 000·1,5 / 3 600 000 · 0,5 = 0,432291666… кг.
Загрузка = занятые ядро·с (4·2000 + 3·3000 + 6·1000 + 1·500 = 23 500) / включённые (8·4500 = 36 000).
Энергия заданий (ядра · 300/4 Вт · время): 600 000, 675 000, 450 000, 37 500.

S1 (EASY). В 1500 J3 — первое в очереди и ждёт; по оценкам J1 освободит ядра в 2500, J2 — в 3500;
6 ядер будет в 3500 (shadow = 3500, extra = 2). J4 (1 ядро, 1500 + 600 = 2100 ≤ 3500) стартует
сразу в 1500 на узле 1 и заканчивается в 2000. Остальные старты те же; энергия ИТ та же (2 075 000):
при всех включённых узлах она зависит только от работы и длительности.

═══ Сценарий B (S2): выключение простаивающих узлов ═══
idle_timeout = 600 с, min_on = 1. J1: поступает в 0, 1000 с, 4 ядра.
Таймер: узел 1 простаивает с 0 → в 600 выключается (600–650 с — выключение, далее выключен).
Узел 0 после J1 простаивает с 1000, но он последний включённый (min_on) и остаётся включённым.
J2 (поступает в 5000, 1000 с, 4 ядра) стартует сразу на узле 0 в 5000, заканчивается в 6000.
Мощность: [0;600) 400 · [600;650) 500 · [650;1000) 310 · [1000;5000) 110 · [5000;6000) 310.
Энергия ИТ: узел 0 = 300 000 + 400 000 + 300 000 = 1 000 000;
            узел 1 = 60 000 (простой) + 10 000 (выключение) + 53 500 (выкл. 5350 с · 10) = 123 500;
            всего 1 123 500 Вт·с. Ночь [0;3600) = 659 500, день = 464 000. Для S0: 1 600 000.

═══ Сценарий C (S2): включение по требованию ═══
То же, но J2 требует 6 ядер. В 5000 свободно 4 ядра (узел 1 выключен): включаем узел 1,
он готов в 5100; J2 стартует в 5100 (4 ядра узла 0 + 2 узла 1), ожидание 100 с, конец 6100.
Мощность: [0;600) 400 · [600;650) 500 · [650;1000) 310 · [1000;5000) 110 · [5000;5100) 300
          · [5100;6100) 500.
Энергия ИТ: узел 0 = 300 000 + 410 000 (простой 4100 с) + 300 000 = 1 010 000;
            узел 1 = 60 000 + 10 000 + 43 500 (4350 с · 10) + 20 000 (загрузка) + 200 000 = 333 500;
            всего 1 343 500. По состояниям: busy 800 000, idle 470 000, boot 30 000, off 43 500.
Ночь = 659 500, день = 684 000.
"""

from typing import Any

import pytest

from app.scheduling.params import StrategyParams
from app.simulator.model import JobSpec
from app.simulator.result import JobResult, SimResult
from tests.simulator.scenarios import job, run

KWH = 3_600_000.0
PUE = 1.5
TOL: dict[str, Any] = {"rel": 1e-12, "abs": 1e-9}


def A_jobs() -> list[JobSpec]:  # noqa: N802
    return [
        job(1, 0, 2000, 4, 2500),
        job(2, 500, 3000, 3, 3000),
        job(3, 1000, 1000, 6, 1000),
        job(4, 1500, 500, 1, 600),
    ]


def by_id(result: SimResult) -> dict[int, JobResult]:
    return {j.job_id: j for j in result.jobs}


def test_scenario_a_s0_schedule() -> None:
    result = run("S0", A_jobs())
    jobs = by_id(result)
    assert [(jobs[i].start, jobs[i].end) for i in (1, 2, 3, 4)] == [
        (0, 2000),
        (500, 3500),
        (3500, 4500),
        (3500, 4000),
    ]
    assert [jobs[i].wait for i in (1, 2, 3, 4)] == [0, 0, 2500, 2000]
    assert jobs[1].allocation == ((0, 4),)
    assert jobs[2].allocation == ((1, 3),)
    assert jobs[3].allocation == ((0, 4), (1, 2))
    assert jobs[4].allocation == ((1, 1),)
    assert result.makespan == 4500
    assert (result.boots, result.shutdowns) == (0, 0)


def test_scenario_a_s0_energy_cost_and_utilisation() -> None:
    result = run("S0", A_jobs())
    assert result.energy_by_state_ws == pytest.approx(
        {"busy": 1_875_000.0, "idle": 200_000.0, "boot": 0.0, "off": 0.0}, **TOL
    )
    assert result.energy_it_ws == pytest.approx(2_075_000.0, **TOL)
    assert result.energy_it_kwh == pytest.approx(2_075_000 / KWH, **TOL)
    assert result.energy_kwh == pytest.approx(2_075_000 * PUE / KWH, **TOL)
    assert result.energy_by_zone_ws == pytest.approx(
        {"ночь": 1_605_000.0, "день": 470_000.0}, **TOL
    )
    assert result.cost_rub == pytest.approx((1_605_000 * 2 + 470_000 * 5) * PUE / KWH, **TOL)
    assert result.co2_kg == pytest.approx(2_075_000 * PUE / KWH * 0.5, **TOL)
    assert result.busy_core_s == pytest.approx(23_500.0, **TOL)
    assert result.on_core_s == pytest.approx(36_000.0, **TOL)
    assert result.utilisation == pytest.approx(23_500 / 36_000, **TOL)
    assert result.idle_share == pytest.approx(200_000 / 2_075_000, **TOL)
    assert result.mean_wait_s == pytest.approx((0 + 0 + 2500 + 2000) / 4, **TOL)


def test_scenario_a_s0_power_series_and_job_energy() -> None:
    result = run("S0", A_jobs())
    assert result.power_series == (
        (0.0, 400.0),
        (500.0, 550.0),
        (2000.0, 350.0),
        (3500.0, 550.0),
        (4000.0, 500.0),
    )
    jobs = by_id(result)
    assert [jobs[i].energy_ws for i in (1, 2, 3, 4)] == pytest.approx(
        [600_000.0, 675_000.0, 450_000.0, 37_500.0], **TOL
    )


def test_scenario_a_s1_backfills_j4_without_delaying_head() -> None:
    result = run("S1", A_jobs())
    jobs = by_id(result)
    assert (jobs[4].start, jobs[4].end) == (1500, 2000)  # заполнил «дыру»
    assert (jobs[3].start, jobs[3].end) == (3500, 4500)  # первое в очереди — не позже, чем в S0
    assert (jobs[1].start, jobs[2].start) == (0, 500)
    assert result.energy_it_ws == pytest.approx(2_075_000.0, **TOL)
    assert result.mean_wait_s == pytest.approx((0 + 0 + 2500 + 0) / 4, **TOL)
    assert result.mean_wait_s < run("S0", A_jobs()).mean_wait_s


def sparse_jobs(second_procs: int) -> list[JobSpec]:
    return [job(1, 0, 1000, 4), job(2, 5000, 1000, second_procs)]


S2_PARAMS = StrategyParams(idle_timeout_s=600, min_on=1)


def test_scenario_b_s2_switches_off_idle_node() -> None:
    result = run("S2", sparse_jobs(4), params=S2_PARAMS)
    jobs = by_id(result)
    assert [(jobs[i].start, jobs[i].end) for i in (1, 2)] == [(0, 1000), (5000, 6000)]
    assert result.makespan == 6000
    assert (result.boots, result.shutdowns) == (0, 1)
    assert result.energy_by_state_ws == pytest.approx(
        {"busy": 600_000.0, "idle": 460_000.0, "boot": 10_000.0, "off": 53_500.0}, **TOL
    )
    assert result.energy_it_ws == pytest.approx(1_123_500.0, **TOL)
    assert result.energy_by_zone_ws == pytest.approx({"ночь": 659_500.0, "день": 464_000.0}, **TOL)
    assert result.cost_rub == pytest.approx((659_500 * 2 + 464_000 * 5) * PUE / KWH, **TOL)
    assert result.power_series == (
        (0.0, 400.0),
        (600.0, 500.0),
        (650.0, 310.0),
        (1000.0, 110.0),
        (5000.0, 310.0),
    )


def test_scenario_b_s0_on_same_jobs_wastes_energy() -> None:
    baseline = run("S0", sparse_jobs(4))
    assert baseline.energy_it_ws == pytest.approx(1_600_000.0, **TOL)
    saving = baseline.energy_it_ws - run("S2", sparse_jobs(4), params=S2_PARAMS).energy_it_ws
    assert saving == pytest.approx(476_500.0, **TOL)


def test_scenario_c_s2_boots_node_on_demand() -> None:
    result = run("S2", sparse_jobs(6), params=S2_PARAMS)
    j2 = by_id(result)[2]
    assert (j2.start, j2.end, j2.wait) == (5100, 6100, 100)
    assert j2.allocation == ((0, 4), (1, 2))
    assert (result.boots, result.shutdowns) == (1, 1)
    assert result.energy_by_state_ws == pytest.approx(
        {"busy": 800_000.0, "idle": 470_000.0, "boot": 30_000.0, "off": 43_500.0}, **TOL
    )
    assert result.energy_it_ws == pytest.approx(1_343_500.0, **TOL)
    assert result.energy_by_zone_ws == pytest.approx({"ночь": 659_500.0, "день": 684_000.0}, **TOL)
    assert result.makespan == 6100


def test_idle_timers_start_even_if_first_job_arrives_late() -> None:
    """Узлы простаивают с t=0: S2 должен выключить лишний узел, не дожидаясь первого задания."""
    result = run("S2", [job(1, 5000, 1000, 4)], params=S2_PARAMS)
    assert result.shutdowns == 1
    # узел 1: простой 600 с, выключение 50 с, выкл. до 6000 с
    assert result.energy_by_state_ws["off"] == pytest.approx(10 * (6000 - 650), **TOL)


def test_horizon_adds_idle_tail_for_all_on_cluster() -> None:
    """S0 в сценарии A до горизонта 5000 с: ещё 500 с простоя двух узлов (2·100 Вт) = 100 000 Вт·с."""
    result = run("S0", A_jobs(), horizon=5000)
    assert result.makespan == 4500 and result.end_time == 5000
    assert result.energy_by_state_ws["idle"] == pytest.approx(300_000.0, **TOL)
    assert result.energy_it_ws == pytest.approx(2_175_000.0, **TOL)
    assert result.energy_by_zone_ws["день"] == pytest.approx(570_000.0, **TOL)


def test_horizon_earlier_than_makespan_is_ignored() -> None:
    result = run("S0", A_jobs(), horizon=100)
    assert result.end_time == result.makespan == 4500


def test_s2_tail_powers_nodes_down_after_the_last_job() -> None:
    """Сценарий B до горизонта 8000: узел 0 остаётся (min_on), узел 1 выключен: 110 Вт · 2000 с."""
    result = run("S2", sparse_jobs(4), params=S2_PARAMS, horizon=8000)
    assert result.energy_it_ws == pytest.approx(1_123_500.0 + 110 * 2000, **TOL)
    assert result.shutdowns == 1
