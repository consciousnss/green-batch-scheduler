"""Гистограммы для дашборда: чистые функции без БД."""

from bisect import bisect_right
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

KB = 1024
SIZE_EDGES: tuple[float, ...] = (1, KB, 100 * KB, KB**2, 10 * KB**2, 100 * KB**2, KB**3, 10 * KB**3)
SIZE_LABELS: tuple[str, ...] = (
    "пусто",
    "< 1 КБ",
    "1–100 КБ",
    "100 КБ – 1 МБ",
    "1–10 МБ",
    "10–100 МБ",
    "100 МБ – 1 ГБ",
    "1–10 ГБ",
    "≥ 10 ГБ",
)
AGE_EDGES: tuple[float, ...] = (7, 30, 90, 180, 365, 730)
AGE_LABELS: tuple[str, ...] = (
    "< 7 дн.",
    "7–30 дн.",
    "30–90 дн.",
    "90–180 дн.",
    "180–365 дн.",
    "1–2 года",
    "≥ 2 лет",
)


@dataclass(frozen=True, slots=True)
class Histogram:
    labels: tuple[str, ...]
    counts: tuple[int, ...]

    @property
    def total(self) -> int:
        return sum(self.counts)


def histogram(values: Iterable[float], edges: Sequence[float], labels: Sequence[str]) -> Histogram:
    """Корзина i: [edges[i-1]; edges[i]); первая — всё левее первой границы, последняя — правее.

    Каждое значение попадает ровно в одну корзину, поэтому сумма счётчиков равна числу значений.
    """
    if len(labels) != len(edges) + 1:
        raise ValueError("Подписей должно быть на одну больше, чем границ.")
    if any(a >= b for a, b in zip(edges, edges[1:], strict=False)):
        raise ValueError("Границы корзин должны строго возрастать.")
    counts = [0] * len(labels)
    for v in values:
        counts[bisect_right(edges, v)] += 1
    return Histogram(tuple(labels), tuple(counts))


def size_histogram(sizes: Iterable[int]) -> Histogram:
    return histogram(sizes, SIZE_EDGES, SIZE_LABELS)


def age_histogram(ages_days: Iterable[float]) -> Histogram:
    return histogram(ages_days, AGE_EDGES, AGE_LABELS)
