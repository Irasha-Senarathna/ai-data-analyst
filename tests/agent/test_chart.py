"""Chart spec selection: grain -> line, dimension (no grain) -> bar, neither -> number."""

from agent.chart import build_chart_spec
from semantic.compile import PERIOD_COLUMN


def test_grain_gives_a_line_chart_on_the_period_column() -> None:
    rows = [{PERIOD_COLUMN: "2017-01-01", "revenue": 100.0}]

    chart = build_chart_spec(
        metric_name="revenue", dimensions=(), grain="month", columns=[], rows=rows
    )

    assert chart == {"type": "line", "x": PERIOD_COLUMN, "y": "revenue", "data": rows}


def test_dimension_without_grain_gives_a_bar_chart() -> None:
    rows = [{"region": "Sul", "revenue": 50.0}]

    chart = build_chart_spec(
        metric_name="revenue", dimensions=("region",), grain=None, columns=[], rows=rows
    )

    assert chart == {"type": "bar", "x": "region", "y": "revenue", "data": rows}


def test_grain_takes_priority_over_a_dimension() -> None:
    rows = [{PERIOD_COLUMN: "2017-01-01", "region": "Sul", "revenue": 50.0}]

    chart = build_chart_spec(
        metric_name="revenue", dimensions=("region",), grain="month", columns=[], rows=rows
    )

    assert chart["type"] == "line"
    assert chart["x"] == PERIOD_COLUMN


def test_neither_grain_nor_dimension_gives_a_number_card() -> None:
    rows = [{"revenue": 100.0}]

    chart = build_chart_spec(
        metric_name="revenue", dimensions=(), grain=None, columns=[], rows=rows
    )

    assert chart == {"type": "number", "x": None, "y": "revenue", "data": rows}
