"""Draw /artifacts/bench.json as SVG files for the documentation. Needs nothing but Python.

Usage: bench_charts.py [bench.json] [output directory]
"""

import itertools
import json
import math
import pathlib
import sys
from html import escape

SOURCE = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/artifacts/bench.json")
TARGET = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/artifacts/media")

WIDTH = 760
LEFT, RIGHT = 60, 250  # the labels of the lines need the space on the right
TOP, PLOT_HEIGHT, BOTTOM = 76, 270, 46
LABEL_GAP = 17
# Colours for both themes of GitHub, in an order that color-blind readers can tell apart. The picture is transparent.
STYLE = """
  text { font: 13px system-ui, -apple-system, "Segoe UI", sans-serif; fill: #57606a }
  .title { font-size: 16px; font-weight: 600; fill: #1f2328 }
  .label { font-weight: 600; fill: #1f2328 }
  .grid { stroke: #d0d7de; stroke-width: 1 }
  .line { fill: none; stroke-width: 2.5; stroke-linejoin: round }
  .s0 { stroke: #257de0 } .d0 { fill: #257de0 }
  .s1 { stroke: #f47230 } .d1 { fill: #f47230 }
  .s2 { stroke: #00b894 } .d2 { fill: #00b894 }
  .s3 { stroke: #f2a600 } .d3 { fill: #f2a600 }
  .s4 { stroke: #ee7fac } .d4 { fill: #ee7fac }
  @media (prefers-color-scheme: dark) {
    text { fill: #9198a1 }
    .title, .label { fill: #f0f6fc }
    .grid { stroke: #3d444d }
    .s0 { stroke: #338ced } .d0 { fill: #338ced }
    .s1 { stroke: #e76624 } .d1 { fill: #e76624 }
    .s2 { stroke: #00a888 } .d2 { fill: #00a888 }
    .s3 { stroke: #d28e05 } .d3 { fill: #d28e05 }
    .s4 { stroke: #e24d8b } .d4 { fill: #e24d8b }
  }
"""
# File name, title, and the measurements with their short labels.
CHARTS = [
    (
        "bench-lists",
        "Screens that look at every order line",
        {
            "Shortage list, count, without prefilter": "Shortages, no prefilter",
            "Shortage list, count, with JIT": "Shortages, JIT on",
            "Overview": "Overview",
            "Exposure statement, PDF": "Exposure statement, PDF",
            "Shortage list, count": "Shortages, as shipped",
        },
    ),
    (
        "bench-steps",
        "Work on one claim",
        {
            "Claim notice, PDF": "Claim notice, PDF",
            "Approve it": "Approve",
            "Create a claim with 10 lines": "Create",
            "Submit it": "Submit",
            "Quantity guard, claim with 10 lines": "Quantity guard",
        },
    ),
]


def duration(milliseconds):
    if milliseconds >= 1000:
        return f"{milliseconds / 1000:.1f} s" if milliseconds < 10_000 else f"{milliseconds / 1000:.0f} s"
    return f"{milliseconds:.0f} ms"


def spread(positions):
    """Move labels apart that would overlap, keeping their order."""
    order = sorted(range(len(positions)), key=positions.__getitem__)
    placed = list(positions)
    for previous, current in itertools.pairwise(order):
        placed[current] = max(placed[current], placed[previous] + LABEL_GAP)
    overflow = max(0, max(placed) - (TOP + PLOT_HEIGHT))
    return [position - overflow for position in placed]


def draw(title, volumes, series, note):
    """A line chart with two logarithmic scales. ``series``: ``{label: [median ms per volume]}``."""
    x_low, x_high = math.log10(volumes[0]), math.log10(volumes[-1])
    values = [value for medians in series.values() for value in medians]
    y_low, y_high = math.floor(math.log10(min(values))), math.ceil(math.log10(max(values)))

    def x(volume):
        return LEFT + (WIDTH - LEFT - RIGHT) * (math.log10(volume) - x_low) / ((x_high - x_low) or 1)

    def y(milliseconds):
        return TOP + PLOT_HEIGHT * (1 - (math.log10(milliseconds) - y_low) / ((y_high - y_low) or 1))

    height = TOP + PLOT_HEIGHT + BOTTOM
    summary = "; ".join(f"{label}: {', '.join(map(duration, medians))}" for label, medians in series.items())
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {height}" width="{WIDTH}" role="img" '
        f'aria-labelledby="title description">',
        f'<title id="title">{escape(title)}</title>',
        f'<desc id="description">Median at {" / ".join(map(str, volumes))} order lines. {escape(summary)}</desc>',
        f"<style>{STYLE}</style>",
        f'<text class="title" x="0" y="18">{escape(title)}</text>',
        f'<text x="0" y="40">{escape(note)}</text>',
    ]
    for power in range(y_low, y_high + 1):
        height_of_tick = y(10**power)
        parts.append(f'<path class="grid" d="M{LEFT} {height_of_tick:.1f}H{WIDTH - RIGHT}"/>')
        parts.append(
            f'<text x="{LEFT - 8}" y="{height_of_tick + 4:.1f}" text-anchor="end">{duration(10**power)}</text>'
        )
    parts += [
        f'<text x="{x(volume):.1f}" y="{TOP + PLOT_HEIGHT + 22}" text-anchor="middle">{volume:,} lines</text>'
        for volume in volumes
    ]
    labels = spread([y(medians[-1]) for medians in series.values()])
    for index, (label, medians) in enumerate(series.items()):
        points = [(x(volume), y(median)) for volume, median in zip(volumes, medians, strict=True)]
        parts.append(f'<polyline class="line s{index}" points="{" ".join(f"{a:.1f},{b:.1f}" for a, b in points)}"/>')
        parts += [f'<circle class="d{index}" cx="{a:.1f}" cy="{b:.1f}" r="4"/>' for a, b in points]
        parts.append(
            f'<circle class="d{index}" cx="{WIDTH - RIGHT + 18}" cy="{labels[index]:.1f}" r="4"/>'
            f'<text class="label" x="{WIDTH - RIGHT + 28}" y="{labels[index] + 4:.1f}">{escape(label)}'
            f'<tspan dx="6" font-weight="400">{duration(medians[-1])}</tspan></text>'
        )
    return "\n".join([*parts, "</svg>"]) + "\n"


def main():
    document = json.loads(SOURCE.read_text())
    measured = [volume for volume in document["volumes"] if "measures" in volume]
    if len(measured) < 2:
        print("No charts: they need at least two measured volumes")
        return
    note = "Median time by number of purchase order lines, both scales logarithmic"
    TARGET.mkdir(parents=True, exist_ok=True)
    for name, title, labels in CHARTS:
        series = {
            label: [
                next(result["median_ms"] for result in volume["measures"] if result["name"] == measure)
                for volume in measured
            ]
            for measure, label in labels.items()
        }
        path = TARGET / f"{name}.svg"
        path.write_text(draw(title, [volume["lines"] for volume in measured], series, note))
        print(path)


main()
