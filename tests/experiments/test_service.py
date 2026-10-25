from typing import Any

import pytest
from sqlalchemy import select

from app.auth import seed
from app.core.errors import ValidationFailed
from app.experiments import service
from app.experiments.models import Experiment, PowerPoint, Run, RunMetric
from app.experiments.schemas import ExperimentIn
from app.inventory.service import import_trace
from app.toxicity.models import Recommendation
from tests.conftest import run, with_session


def swf(count: int = 120) -> bytes:
    lines = []
    for i in range(count):
        runtime = 300 + (i % 7) * 200
        procs = 1 << (i % 4)
        lines.append(
            f"{i + 1} {i * 120} 0 {runtime} {procs} -1 -1 {procs} {runtime * 2} -1 1 {i % 5 + 1} 1 {i % 9 + 1} 1 1 -1 -1"
        )
    return ("\n".join(lines) + "\n").encode()


class Progress:
    def __init__(self) -> None:
        self.events: list[tuple[str, int, int | None, str]] = []

    async def __call__(self, state: str, done: int, total: int | None, message: str = "") -> None:
        self.events.append((state, done, total, message))


@with_session
async def _prepare(s: Any, name: str = "t") -> dict[str, int]:
    from app.catalog.models import NodeProfile, Tariff

    await s.commit()
    trace = await import_trace(s, name, swf(), seed=1, deferrable_share=0.5)
    return {
        "trace_id": trace.id,
        "node_profile_id": (await s.scalar(select(NodeProfile.id))) or 0,
        "tariff_id": (await s.scalar(select(Tariff.id))) or 0,
    }


def _form(ids: dict[str, int], **over: Any) -> ExperimentIn:
    raw: dict[str, Any] = {
        "name": "эксперимент",
        "node_count": 4,
        "pue": 1.4,
        "seed": 5,
        **{k: str(v) for k, v in ids.items()},
        **over,
    }
    return service.parse_form(raw, over.get("strategies_list", ["S0", "S1", "S2", "S3", "S4"]))


@with_session
async def _create(s: Any, ids: dict[str, int], **over: Any) -> int:
    exp = await service.create_experiment(s, _form(ids, **over), actor_id=None)
    return exp.id


@with_session
async def _execute(s: Any, experiment_id: int, progress: Progress) -> None:
    await service.execute(s, experiment_id, progress)


@with_session
async def _snapshot(s: Any, experiment_id: int) -> dict[str, Any]:
    exp = await s.get(Experiment, experiment_id)
    runs = (
        await s.scalars(select(Run).where(Run.experiment_id == experiment_id).order_by(Run.id))
    ).all()
    metrics = {
        (r.strategy, m.metric): m.value
        for r in runs
        for m in await s.scalars(select(RunMetric).where(RunMetric.run_id == r.id))
    }
    points = len((await s.scalars(select(PowerPoint))).all())
    recs = (
        await s.scalars(select(Recommendation).where(Recommendation.experiment_id == experiment_id))
    ).all()
    return {
        "status": exp.status,
        "message": exp.message,
        "horizon": exp.horizon_s,
        "runs": [(r.strategy, r.index, r.category) for r in runs],
        "metrics": metrics,
        "points": points,
        "recs": [r.text for r in recs],
    }


@pytest.fixture
def ids() -> dict[str, int]:
    run(seed.seed_catalog())
    return _prepare()


def test_experiment_runs_all_strategies_and_stores_results(ids: dict[str, int]) -> None:
    experiment_id = _create(ids)
    progress = Progress()
    _execute(experiment_id, progress)
    snap = _snapshot(experiment_id)
    assert snap["status"] == "done" and snap["horizon"] > 0
    assert [r[0] for r in snap["runs"]] == ["S0", "S1", "S2", "S3", "S4"]
    assert all(0 <= r[1] <= 1 and r[2] for r in snap["runs"])
    assert snap["points"] == 5 * 1000
    assert len(snap["metrics"]) == 5 * 9
    assert progress.events[0][0] == "running" and progress.events[-1][0] == "done"


def test_same_seed_gives_identical_metrics(ids: dict[str, int]) -> None:
    first, second = _create(ids), _create(ids)
    for experiment_id in (first, second):
        _execute(experiment_id, Progress())
    assert _snapshot(first)["metrics"] == _snapshot(second)["metrics"]
    assert _snapshot(first)["runs"] == _snapshot(second)["runs"]


@with_session
async def _tiny_profile(s: Any) -> int:
    from app.catalog.models import NodeProfile

    profile = NodeProfile(
        name="tiny", cores=4, p_idle_w=50, p_max_w=100, p_off_w=5, p_boot_w=80,
        boot_s=60, shutdown_s=30, source="тест",
    )  # fmt: skip
    s.add(profile)
    await s.flush()
    return int(profile.id)


def test_too_small_cluster_is_reported_not_raised(ids: dict[str, int]) -> None:
    """В трассе есть задания на 8 ядер, кластер из одного узла на 4 — статус failed + сообщение."""
    experiment_id = _create({**ids, "node_profile_id": _tiny_profile()}, node_count=1)
    progress = Progress()
    _execute(experiment_id, progress)
    snap = _snapshot(experiment_id)
    assert snap["status"] == "failed" and "ядер" in snap["message"]
    assert progress.events[-1][0] == "failed" and snap["runs"] == []


def test_form_validation_messages() -> None:
    with pytest.raises(ValidationFailed, match="Неизвестные стратегии"):
        service.parse_form(
            {
                "name": "x",
                "trace_id": "1",
                "node_profile_id": "1",
                "tariff_id": "1",
                "node_count": "2",
            },
            ["S9"],
        )
    with pytest.raises(ValidationFailed, match="Проверьте форму"):
        service.parse_form({"name": "", "node_count": "0"}, [])


def test_unknown_references_are_rejected(ids: dict[str, int]) -> None:
    bad = {**ids, "trace_id": 9999}
    with pytest.raises(ValidationFailed, match="Трасса"):
        _create(bad)
    with pytest.raises(ValidationFailed, match="Профиль"):
        _create({**ids, "node_profile_id": 9999})
    with pytest.raises(ValidationFailed, match="Тариф"):
        _create({**ids, "tariff_id": 9999})
