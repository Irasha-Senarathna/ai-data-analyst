"""Compile a metric request (metric + dimensions + time grain + date range) into DuckDB SQL.

Every identifier in the output comes from the validated semantic layer, and dates are typed,
so no caller text is pasted into the SQL.
"""

from collections.abc import Sequence
from datetime import date

from semantic.loader import Metric, SemanticLayer, SemanticLayerError, Table, TimeGrain

SCHEMA = "marts"
PERIOD_COLUMN = "period"


def compile_metric(
    layer: SemanticLayer,
    metric_name: str,
    dimensions: Sequence[str] = (),
    grain: TimeGrain | None = None,
    start: date | None = None,
    end: date | None = None,
) -> str:
    """Return a SELECT that computes the metric, grouped by grain then dimensions.

    `start` is inclusive and `end` exclusive, both on the base table's time column. Trends
    (a grain is given) default to the layer's complete-data window, so half-empty months at
    the edges of the dataset don't show up as fake spikes. Totals are not limited.
    """
    metric = layer.metric(metric_name)
    table = layer.table(metric.base_table)
    check_dates(start, end)
    if grain is not None and table.time_column is not None:
        start = start or layer.complete_data.start
        end = end or layer.complete_data.end
    check_request(metric, table, dimensions, grain, start, end)

    group_columns = [period_column(table, grain)] if grain else []
    group_columns += [f"{table.name}.{table.dimensions[name]} as {name}" for name in dimensions]
    select_list = [*group_columns, f"{metric.expression} as {metric.name}"]

    lines = ["select", ",\n".join(f"    {item}" for item in select_list)]
    lines.append(f"from {SCHEMA}.{table.name} as {table.name}")
    lines += [f"left join {SCHEMA}.{j.table} as {j.table} on {j.condition}" for j in metric.joins]
    conditions = where_conditions(metric, table, start, end)
    if conditions:
        lines.append("where " + "\n  and ".join(f"({condition})" for condition in conditions))
    if group_columns:
        positions = ", ".join(str(i) for i in range(1, len(group_columns) + 1))
        lines += [f"group by {positions}", f"order by {positions}"]
    return "\n".join(lines)


def check_dates(*values: object) -> None:
    for value in values:
        # datetime is a subclass of date, but its isoformat() would put a time into the SQL.
        if value is not None and type(value) is not date:
            raise SemanticLayerError(f"start and end must be datetime.date, got {value!r}")


def check_request(
    metric: Metric,
    table: Table,
    dimensions: Sequence[str],
    grain: TimeGrain | None,
    start: date | None,
    end: date | None,
) -> None:
    for name in dimensions:
        if name not in metric.dimensions:
            allowed = ", ".join(metric.dimensions) or "none"
            raise SemanticLayerError(
                f"metric '{metric.name}' cannot be split by '{name}' (allowed: {allowed})"
            )
    if len(set(dimensions)) != len(dimensions):
        raise SemanticLayerError("a dimension was requested more than once")
    if grain is not None and grain not in metric.time_grains:
        allowed = ", ".join(metric.time_grains) or "none"
        raise SemanticLayerError(
            f"metric '{metric.name}' has no time grain '{grain}' (allowed: {allowed})"
        )
    if (start or end) and table.time_column is None:
        raise SemanticLayerError(f"metric '{metric.name}' has no time column to filter on")
    if start and end and start >= end:
        raise SemanticLayerError(f"start must be before end (got {start} to {end})")


def period_column(table: Table, grain: TimeGrain) -> str:
    return (
        f"cast(date_trunc('{grain}', {table.name}.{table.time_column}) as date) as {PERIOD_COLUMN}"
    )


def where_conditions(
    metric: Metric, table: Table, start: date | None, end: date | None
) -> list[str]:
    conditions = [metric.filter] if metric.filter else []
    time_column = f"{table.name}.{table.time_column}"
    if start:
        conditions.append(f"{time_column} >= date '{start.isoformat()}'")
    if end:
        conditions.append(f"{time_column} < date '{end.isoformat()}'")
    return conditions
