import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.reports.hist import age_histogram, histogram, size_histogram


def test_empty_input_gives_zero_counts() -> None:
    h = size_histogram([])
    assert h.total == 0
    assert len(h.counts) == len(h.labels)


def test_boundaries_belong_to_upper_bin() -> None:
    h = histogram([0, 9, 10, 99, 100], [10, 100], ["a", "b", "c"])
    assert h.counts == (2, 2, 1)


def test_zero_size_goes_to_empty_bin_and_negative_to_first() -> None:
    h = size_histogram([0, -5, 1, 1023, 1024])
    assert h.counts[0] == 2
    assert h.counts[1] == 2
    assert h.counts[2] == 1


def test_age_histogram_last_bin_is_open() -> None:
    assert age_histogram([10_000]).counts[-1] == 1


def test_invalid_edges_are_rejected() -> None:
    with pytest.raises(ValueError, match="возрастать"):
        histogram([1], [5, 5], ["a", "b", "c"])
    with pytest.raises(ValueError, match="Подписей"):
        histogram([1], [5], ["a"])


@given(st.lists(st.integers(-10, 10**13)))
def test_sum_of_bins_equals_number_of_values(sizes: list[int]) -> None:
    assert size_histogram(sizes).total == len(sizes)
