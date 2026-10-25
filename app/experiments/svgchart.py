"""Простые SVG-графики для документации (без внешних библиотек)."""

from collections.abc import Mapping, Sequence
from xml.sax.saxutils import escape

PALETTE = ("#2f6f9f", "#e08a1e", "#3a9d5d", "#b04a8f", "#7a7a7a", "#c0392b")
WIDTH, HEIGHT = 720, 380
LEFT, RIGHT, TOP, BOTTOM = 70, 20, 50, 70


def _ticks(maximum: float, count: int = 5) -> list[float]:
    return [maximum * i / count for i in range(count + 1)]


def _fmt(value: float) -> str:
    return f"{value:.3g}"


def bar_chart(
    title: str,
    categories: Sequence[str],
    series: Mapping[str, Sequence[float]],
    *,
    stacked: bool = False,
    y_label: str = "",
    y_max: float | None = None,
) -> str:
    """Столбчатая диаграмма: группы по категориям или стопка по сериям."""
    names = list(series)
    n = len(categories)
    totals = (
        [sum(series[s][i] for s in names) for i in range(n)]
        if stacked
        else [max((series[s][i] for s in names), default=0.0) for i in range(n)]
    )
    top = y_max if y_max is not None else (max(totals, default=0.0) or 1.0) * 1.1
    plot_w, plot_h = WIDTH - LEFT - RIGHT, HEIGHT - TOP - BOTTOM
    slot = plot_w / max(n, 1)

    def y(value: float) -> float:
        return TOP + plot_h * (1 - value / top)

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
        f'viewBox="0 0 {WIDTH} {HEIGHT}" font-family="sans-serif" font-size="12">',
        f'<rect width="{WIDTH}" height="{HEIGHT}" fill="#ffffff"/>',
        f'<text x="{WIDTH / 2}" y="24" text-anchor="middle" font-size="15" font-weight="bold">'
        f"{escape(title)}</text>",
    ]
    for tick in _ticks(top):
        out.append(
            f'<line x1="{LEFT}" x2="{WIDTH - RIGHT}" y1="{y(tick):.1f}" y2="{y(tick):.1f}" '
            'stroke="#dddddd"/>'
            f'<text x="{LEFT - 6}" y="{y(tick) + 4:.1f}" text-anchor="end">{_fmt(tick)}</text>'
        )
    if y_label:
        out.append(
            f'<text x="16" y="{TOP + plot_h / 2}" text-anchor="middle" '
            f'transform="rotate(-90 16 {TOP + plot_h / 2})">{escape(y_label)}</text>'
        )
    for i, category in enumerate(categories):
        x0 = LEFT + i * slot
        out.append(
            f'<text x="{x0 + slot / 2:.1f}" y="{HEIGHT - BOTTOM + 18}" text-anchor="middle">'
            f"{escape(category)}</text>"
        )
        if stacked:
            base = 0.0
            for k, name in enumerate(names):
                value = series[name][i]
                out.append(_rect(x0 + slot * 0.2, slot * 0.6, y(base + value), y(base), k, name))
                base += value
        else:
            width = slot * 0.8 / max(len(names), 1)
            for k, name in enumerate(names):
                value = series[name][i]
                x = x0 + slot * 0.1 + k * width
                out.append(_rect(x, width * 0.9, y(value), y(0), k, name))
                out.append(
                    f'<text x="{x + width * 0.45:.1f}" y="{y(value) - 4:.1f}" '
                    f'text-anchor="middle" font-size="11">{_fmt(value)}</text>'
                )
    out.append(
        f'<line x1="{LEFT}" x2="{WIDTH - RIGHT}" y1="{y(0):.1f}" y2="{y(0):.1f}" stroke="#333333"/>'
    )
    if len(names) > 1:
        for k, name in enumerate(names):
            x = LEFT + k * 150
            out.append(
                f'<rect x="{x}" y="{HEIGHT - 22}" width="12" height="12" fill="{_color(k)}"/>'
                f'<text x="{x + 17}" y="{HEIGHT - 12}">{escape(name)}</text>'
            )
    out.append("</svg>")
    return "\n".join(out) + "\n"


def _color(index: int) -> str:
    return PALETTE[index % len(PALETTE)]


def _rect(x: float, width: float, y_top: float, y_bottom: float, k: int, name: str) -> str:
    height = max(y_bottom - y_top, 0.0)
    return (
        f'<rect x="{x:.1f}" y="{y_top:.1f}" width="{width:.1f}" height="{height:.1f}" '
        f'fill="{_color(k)}"><title>{escape(name)}</title></rect>'
    )
