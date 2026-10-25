import pytest

from app.scheduling.params import StrategyParams
from app.scheduling.registry import STRATEGIES, build_scheduler
from app.scheduling.timeshift import in_cheap_zone, next_cheap_start
from app.simulator.result import JobResult, SimResult
from tests.simulator.scenarios import job, run, tariff

QUIET = StrategyParams(
    idle_timeout_s=10**9, min_on=2
)  # без выключений: проверяем только размещение
DAY = 86400.0


def starts(result: SimResult) -> dict[int, JobResult]:
    return {j.job_id: j for j in result.jobs}


def test_s1_does_not_backfill_a_job_that_would_delay_the_head() -> None:
    """J3 ждёт 6 ядер; J4 (1 ядро) не успевает до shadow и занимает ядро, нужное J3 → ждёт."""
    jobs = [
        job(1, 0, 2000, 4, 2000),
        job(2, 0, 3000, 3, 3000),
        job(3, 100, 1000, 8, 1000),  # нужен весь кластер
        job(4, 200, 5000, 1, 5000),  # закончится после shadow и не влезает в extra=0
    ]
    r = starts(run("S1", jobs))
    assert r[3].start == 3000  # не задержан backfill'ом
    assert r[4].start == 4000  # J4 стартует после J3


def test_s1_backfills_when_head_has_spare_cores_at_shadow() -> None:
    """Если после старта головы остаются лишние ядра (extra), долгий мелкий job может стартовать."""
    jobs = [
        job(1, 0, 1000, 8, 1000),
        job(2, 10, 1000, 6, 1000),  # голова: ждёт до 1000, останется extra = 2
        job(3, 20, 9000, 2, 9000),  # 2 ≤ extra, но ядер сейчас нет → ждёт J1
    ]
    r = starts(run("S1", jobs))
    assert r[2].start == 1000
    assert r[3].start == 1000  # стартует вместе с головой на лишних ядрах


def test_s1_uses_requested_not_actual_time_for_reservation() -> None:
    """Пользователь занизил оценку: резервация считает, что J1 уже должен был закончиться."""
    jobs = [job(1, 0, 2000, 8, 500), job(2, 10, 100, 8, 100), job(3, 20, 50, 1, 50)]
    result = run("S1", jobs)
    assert {j.job_id for j in result.jobs} == {1, 2, 3}  # без тупика и ошибок


def test_s3_best_fit_keeps_whole_node_free_unlike_first_fit() -> None:
    jobs = [job(1, 0, 1000, 4), job(2, 0, 3000, 1), job(3, 1500, 1000, 1)]
    first_fit = starts(run("S2", jobs, params=QUIET))
    best_fit = starts(run("S3", jobs, params=QUIET))
    assert first_fit[3].nodes == (0,)  # освободился узел 0 — first-fit берёт младший номер
    assert best_fit[3].nodes == (1,)  # best-fit добивает уже занятый узел 1
    assert best_fit[2].nodes == (1,)


def test_s3_saves_energy_by_letting_a_node_power_off() -> None:
    """J3 приходит, пока узел 0 ещё не выключен (800 с > 500 с простоя).

    S2 (first-fit) кладёт её на пустой узел 0 и держит его включённым; S3 (best-fit) добивает
    узел 1, и узел 0 выключается по таймеру в 1800 с.
    """
    params = StrategyParams(idle_timeout_s=800, min_on=1)
    jobs = [job(1, 0, 1000, 4), job(2, 0, 6000, 1), job(3, 1500, 1500, 1)]
    s2, s3 = run("S2", jobs, params=params), run("S3", jobs, params=params)
    assert starts(s2)[3].nodes == (0,) and starts(s3)[3].nodes == (1,)
    assert s3.energy_it_ws < s2.energy_it_ws
    assert s3.makespan == s2.makespan == 6000  # время выполнения заданий не изменилось


def test_s3_spills_across_nodes_filling_partial_first() -> None:
    jobs = [job(1, 0, 5000, 3), job(2, 10, 1000, 5)]  # 8 ядер: узел 0 занят на 3 → 1 свободно
    r = starts(run("S3", jobs, params=QUIET))
    assert r[2].allocation == ((0, 1), (1, 4))


# --- S4: сдвиг во времени ---------------------------------------------------


def test_s4_holds_deferrable_job_until_cheap_zone() -> None:
    jobs = [
        job(1, 4000, 1000, 2, 1000),
        job(2, 4000, 1000, 2, 1000, deadline=100_000, deferrable=True),
    ]
    s3 = starts(run("S3", jobs))
    s4 = starts(run("S4", jobs))
    assert s3[2].start == 4000
    assert s4[1].start == 4000  # не откладываемое — сразу
    assert s4[2].start == DAY  # ночь следующих суток
    assert not s4[2].deadline_missed
    assert s4[2].wait == DAY - 4000


def test_s4_does_not_hold_when_deadline_does_not_allow() -> None:
    jobs = [job(1, 4000, 1000, 2, 1000, deadline=5500, deferrable=True)]
    assert starts(run("S4", jobs))[1].start == 4000


def test_s4_exact_deadline_boundary_is_allowed() -> None:
    """start_cheap + requested == deadline: ещё укладывается, значит удерживаем."""
    jobs = [job(1, 4000, 1000, 2, 1000, deadline=DAY + 1000, deferrable=True)]
    assert starts(run("S4", jobs))[1].start == DAY
    late = [job(1, 4000, 1000, 2, 1000, deadline=DAY + 999, deferrable=True)]
    assert starts(run("S4", late))[1].start == 4000


def test_s4_does_not_hold_inside_cheap_zone_or_non_deferrable() -> None:
    jobs = [
        job(1, 100, 500, 2, 500, deadline=100_000, deferrable=True),  # уже дешёвая зона
        job(2, 4000, 500, 2, 500, deadline=100_000, deferrable=False),
        job(3, 4000, 500, 2, 500, deferrable=True),  # без дедлайна не откладываем
    ]
    r = starts(run("S4", jobs))
    assert (r[1].start, r[2].start, r[3].start) == (100, 4000, 4000)


def test_s4_held_job_does_not_block_the_queue() -> None:
    jobs = [
        job(1, 4000, 500, 8, 500, deadline=100_000, deferrable=True),
        job(2, 4100, 500, 8, 500),
    ]
    r = starts(run("S4", jobs, params=QUIET))
    assert r[2].start == 4100 and r[1].start == DAY


def test_s4_lets_idle_nodes_power_off_while_jobs_are_held() -> None:
    """Пока задание удерживается, лишние узлы выключаются; сравнение — на общем горизонте."""
    params = StrategyParams(idle_timeout_s=300, min_on=1)
    jobs = [job(1, 4000, 500, 2, 500, deadline=200_000, deferrable=True)]
    horizon = DAY + 4000
    s3 = run("S3", jobs, params=params, horizon=horizon)
    s4 = run("S4", jobs, params=params, horizon=horizon)
    assert s3.end_time == s4.end_time == horizon
    assert s4.shutdowns >= 1 and s4.makespan == DAY + 500
    assert s4.cost_rub < s3.cost_rub  # то же задание ночью дешевле


def test_s4_cost_is_lower_when_work_moves_to_cheap_zone() -> None:
    """Одна и та же работа: днём 5 руб/кВт·ч, ночью 2 — стоимость падает (общий горизонт)."""
    jobs = [job(1, 4000, 3000, 8, 3000, deadline=500_000, deferrable=True)]
    params = StrategyParams(idle_timeout_s=60, min_on=0)
    horizon = DAY + 10_000
    day = run("S3", jobs, params=params, horizon=horizon)
    night = run("S4", jobs, params=params, horizon=horizon)
    assert night.cost_rub < day.cost_rub
    assert starts(night)[1].start == DAY + 100  # ждёт загрузки узлов после начала ночи
    assert night.makespan > day.makespan  # сдвиг удлиняет прогон — поэтому нужен общий горизонт


def test_cheap_zone_helpers() -> None:
    t = tariff()
    assert in_cheap_zone(t, 0) and in_cheap_zone(t, 3599) and not in_cheap_zone(t, 3600)
    assert next_cheap_start(t, 100) == 100
    assert next_cheap_start(t, 3600) == DAY
    assert next_cheap_start(t, DAY - 1) == DAY
    shifted = tariff(offset_s=3500)  # t=0 → 00:58:20, граница дешёвой зоны через 100 с
    assert in_cheap_zone(shifted, 0) and not in_cheap_zone(shifted, 100)
    assert next_cheap_start(shifted, 200) == DAY - 3500


def test_registry_builds_all_strategies() -> None:
    assert list(STRATEGIES) == ["S0", "S1", "S2", "S3", "S4"]
    for code in STRATEGIES:
        assert build_scheduler(code).name == code
    with pytest.raises(ValueError, match="Неизвестная стратегия"):
        build_scheduler("S9")
    with pytest.raises(ValueError):
        StrategyParams(idle_timeout_s=-1)
