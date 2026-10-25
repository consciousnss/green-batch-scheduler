import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.toxicity.harrington import Scale, category


def test_reference_points_give_desirability_08_and_02() -> None:
    scale = Scale(x_good=10.0, x_bad=40.0)
    assert scale.desirability(10.0) == pytest.approx(0.8, abs=1e-3)
    assert scale.desirability(40.0) == pytest.approx(0.2, abs=1e-3)
    assert scale.toxicity(10.0) == pytest.approx(0.2, abs=1e-3)


def test_direction_is_set_by_reference_order() -> None:
    lower_better = Scale(0.7, 1.0)
    higher_better = Scale(0.8, 0.2)
    assert lower_better.toxicity(0.5) < lower_better.toxicity(1.2)
    assert higher_better.toxicity(0.9) < higher_better.toxicity(0.1)


def test_equal_references_are_rejected() -> None:
    with pytest.raises(ValueError, match="различаться"):
        Scale(1.0, 1.0)


def test_extreme_values_do_not_overflow() -> None:
    scale = Scale(0.0, 1.0)
    assert scale.toxicity(1e9) == 1.0
    assert scale.toxicity(-1e9) == pytest.approx(0.0)


@pytest.mark.parametrize(
    ("tox", "name"),
    [
        (0.0, "очень хорошо"),
        (0.19, "очень хорошо"),
        (0.20, "хорошо"),
        (0.36, "хорошо"),
        (0.37, "удовлетворительно"),
        (0.62, "удовлетворительно"),
        (0.63, "плохо"),
        (0.79, "плохо"),
        (0.80, "очень плохо"),
        (1.0, "очень плохо"),
    ],
)
def test_category_boundaries(tox: float, name: str) -> None:
    assert category(tox) == name


@given(st.floats(-1e6, 1e6), st.floats(-100, 100), st.floats(0.01, 100), st.booleans())
def test_toxicity_in_unit_interval_and_monotone(
    x: float, good: float, gap: float, flip: bool
) -> None:
    scale = Scale(good, good + gap if flip else good - gap)
    assert 0.0 <= scale.toxicity(x) <= 1.0
    worse = x + gap if flip else x - gap
    assert scale.toxicity(worse) >= scale.toxicity(x) - 1e-12
