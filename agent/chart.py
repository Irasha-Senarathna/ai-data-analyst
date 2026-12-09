"""Pick a simple chart spec for a compiled metric's result.

One rule, matching docs/architecture.md's "Answer payload": a time grain makes a line chart
(`period` on x), a dimension with no grain makes a bar chart (the dimension on x), and a
single aggregate value with neither becomes a number card. The result rows (already capped
at `agent.guardrails.sql_guard.ROW_LIMIT`) are reused as-is as the chart's data.
"""

from __future__ import annotations

from typing import Any, Literal

from semantic.compile import PERIOD_COLUMN

ChartType = Literal["line", "bar", "number"]


def build_chart_spec(
    *,
    metric_name: str,
    dimensions: tuple[str, ...],
    grain: str | None,
    columns: list[str],
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Return `{"type", "x", "y", "data"}`. `x` is None for a number card."""
    if grain:
        return {"type": "line", "x": PERIOD_COLUMN, "y": metric_name, "data": rows}
    if dimensions:
        return {"type": "bar", "x": dimensions[0], "y": metric_name, "data": rows}
    return {"type": "number", "x": None, "y": metric_name, "data": rows}
