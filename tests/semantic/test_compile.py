"""Every metric compiles to SQL that runs on the fixture warehouse and gives sane numbers."""

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pytest
import sqlglot
from sqlglot import exp

from semantic.compile import PERIOD_COLUMN, compile_metric
from semantic.loader import Metric, SemanticLayer, SemanticLayerError, load_semantic_layer

LAYER = load_semantic_layer()
METRIC_NAMES = [metric.name for metric in LAYER.metrics]
METRIC_GRAINS = [(metric.name, grain) for metric in LAYER.metrics for grain in metric.time_grains]
RATE_METRICS = [
    "cancellation_rate",
    "freight_share",
    "on_time_delivery_rate",
    "repeat_customer_rate",
]


def run(warehouse: Path, sql: str) -> tuple[list[str], list[tuple[object, ...]]]:
    with duckdb.connect(str(warehouse), read_only=True) as con:
        cursor = con.execute(sql)
        columns = [column[0] for column in cursor.description]
        return columns, cursor.fetchall()


def as_number(value: object) -> float:
    """Money columns come back as Decimal, counts as int, averages as float."""
    assert isinstance(value, int | float | Decimal)
    return float(value)


def metric_total(
    warehouse: Path, name: str, start: date | None = None, end: date | None = None
) -> float:
    _, rows = run(warehouse, compile_metric(LAYER, name, start=start, end=end))
    return as_number(rows[0][0])


def direct_scalar(warehouse: Path, sql: str) -> float:
    _, rows = run(warehouse, sql)
    return as_number(rows[0][0])


def layer_metric(name: str) -> Metric:
    return LAYER.metric(name)


# --- every metric compiles and runs ---------------------------------------------------------


@pytest.mark.parametrize("name", METRIC_NAMES)
def test_metric_total_runs_and_returns_one_value(fixture_warehouse: Path, name: str) -> None:
    columns, rows = run(fixture_warehouse, compile_metric(LAYER, name))

    assert columns == [name]
    assert len(rows) == 1
    assert rows[0][0] is not None


@pytest.mark.parametrize(("name", "grain"), METRIC_GRAINS)
def test_metric_runs_with_every_dimension_at_every_grain(
    fixture_warehouse: Path, name: str, grain: str
) -> None:
    dimensions = layer_metric(name).dimensions

    columns, rows = run(
        fixture_warehouse,
        compile_metric(LAYER, name, dimensions=dimensions, grain=grain),  # type: ignore[arg-type]
    )

    assert columns == [PERIOD_COLUMN, *dimensions, name]
    assert rows


@pytest.mark.parametrize(
    ("name", "dimension"),
    [(metric.name, dimension) for metric in LAYER.metrics for dimension in metric.dimensions],
)
def test_metric_runs_split_by_each_dimension(
    fixture_warehouse: Path, name: str, dimension: str
) -> None:
    columns, rows = run(fixture_warehouse, compile_metric(LAYER, name, dimensions=[dimension]))

    assert columns == [dimension, name]
    assert len({row[0] for row in rows}) == len(rows), "one row per dimension value"


@pytest.mark.parametrize("name", METRIC_NAMES)
def test_compiled_sql_reads_only_mart_tables(name: str) -> None:
    metric = layer_metric(name)
    sql = compile_metric(LAYER, name, dimensions=metric.dimensions, grain=metric.time_grains[0])

    tree = sqlglot.parse_one(sql, read="duckdb")
    tables = {(table.db, table.name) for table in tree.find_all(exp.Table)}

    assert tables
    assert all(schema == "marts" for schema, _ in tables)


# --- numbers match hand-written SQL ----------------------------------------------------------


def test_revenue_matches_direct_sum(fixture_warehouse: Path) -> None:
    expected = direct_scalar(
        fixture_warehouse, "select sum(order_value) from marts.fct_orders where not is_canceled"
    )

    assert metric_total(fixture_warehouse, "revenue") == pytest.approx(expected)


def test_revenue_split_by_region_adds_up_to_total(fixture_warehouse: Path) -> None:
    _, rows = run(fixture_warehouse, compile_metric(LAYER, "revenue", dimensions=["region"]))

    total = sum(as_number(row[1]) for row in rows)

    assert total == pytest.approx(metric_total(fixture_warehouse, "revenue"))


def test_date_range_filters_on_purchase_date(fixture_warehouse: Path) -> None:
    expected = direct_scalar(
        fixture_warehouse,
        "select sum(order_value) from marts.fct_orders where not is_canceled "
        "and purchase_date >= date '2017-01-01' and purchase_date < date '2018-01-01'",
    )

    actual = metric_total(
        fixture_warehouse, "revenue", start=date(2017, 1, 1), end=date(2018, 1, 1)
    )

    assert actual == pytest.approx(expected)


def test_average_order_value_is_revenue_over_orders(fixture_warehouse: Path) -> None:
    revenue = metric_total(fixture_warehouse, "revenue")
    orders = metric_total(fixture_warehouse, "orders")

    assert metric_total(fixture_warehouse, "average_order_value") == pytest.approx(revenue / orders)


def test_rainy_plus_dry_revenue_equals_revenue(fixture_warehouse: Path) -> None:
    """Catches a fan-out in the weather join: rainy and dry days must split revenue exactly."""
    dry = direct_scalar(
        fixture_warehouse,
        "select sum(o.order_value) from marts.fct_orders as o "
        "join marts.fct_daily_weather as w "
        "on o.customer_state = w.state and o.purchase_date = w.weather_date "
        "where not o.is_canceled and not w.is_rainy_day",
    )
    rainy = metric_total(fixture_warehouse, "rainy_day_revenue")

    assert rainy > 0
    assert rainy + dry == pytest.approx(metric_total(fixture_warehouse, "revenue"))


def test_rainy_day_revenue_is_part_of_revenue(fixture_warehouse: Path) -> None:
    rainy = metric_total(fixture_warehouse, "rainy_day_revenue")

    assert 0 < rainy < metric_total(fixture_warehouse, "revenue")


def test_active_sellers_counts_distinct_sellers(fixture_warehouse: Path) -> None:
    expected = direct_scalar(
        fixture_warehouse,
        "select count(distinct seller_id) from marts.fct_order_items where not is_canceled",
    )

    assert metric_total(fixture_warehouse, "active_sellers") == expected


@pytest.mark.parametrize("name", RATE_METRICS)
def test_rates_are_between_zero_and_one(fixture_warehouse: Path, name: str) -> None:
    assert 0 <= metric_total(fixture_warehouse, name) <= 1


def test_avg_review_score_is_on_the_1_to_5_scale(fixture_warehouse: Path) -> None:
    assert 1 <= metric_total(fixture_warehouse, "avg_review_score") <= 5


# --- bad requests ----------------------------------------------------------------------------


def test_unknown_metric_is_rejected() -> None:
    with pytest.raises(SemanticLayerError, match="unknown metric 'profit'"):
        compile_metric(LAYER, "profit")


def test_dimension_not_allowed_for_metric_is_rejected() -> None:
    with pytest.raises(SemanticLayerError, match="'avg_daily_precipitation'.*'category'"):
        compile_metric(LAYER, "avg_daily_precipitation", dimensions=["category"])


def test_repeated_dimension_is_rejected() -> None:
    with pytest.raises(SemanticLayerError, match="more than once"):
        compile_metric(LAYER, "revenue", dimensions=["region", "region"])


def test_grain_not_allowed_for_metric_is_rejected() -> None:
    layer = SemanticLayer.model_validate(
        {
            "version": 1,
            "complete_data": {"start": "2017-01-01", "end": "2018-09-01"},
            "dimensions": [],
            "tables": [{"name": "fct_orders", "description": "x", "time_column": "purchase_date"}],
            "metrics": [
                {
                    "name": "orders",
                    "description": "x",
                    "unit": "count",
                    "base_table": "fct_orders",
                    "expression": "count(*)",
                    "time_grains": ["month"],
                }
            ],
        }
    )

    with pytest.raises(SemanticLayerError, match="time grain 'day'"):
        compile_metric(layer, "orders", grain="day")


def layer_with_window(start: str, end: str) -> SemanticLayer:
    return LAYER.model_copy(
        update={
            "complete_data": LAYER.complete_data.model_copy(
                update={"start": date.fromisoformat(start), "end": date.fromisoformat(end)}
            )
        }
    )


def test_trends_default_to_the_complete_data_window(fixture_warehouse: Path) -> None:
    layer = layer_with_window("2017-03-01", "2017-06-01")

    _, rows = run(fixture_warehouse, compile_metric(layer, "orders", grain="month"))

    assert [row[0] for row in rows] == [date(2017, 3, 1), date(2017, 4, 1), date(2017, 5, 1)]


def test_explicit_dates_override_the_complete_data_window(fixture_warehouse: Path) -> None:
    layer = layer_with_window("2017-03-01", "2017-06-01")

    _, rows = run(
        fixture_warehouse,
        compile_metric(
            layer, "orders", grain="month", start=date(2017, 1, 1), end=date(2017, 3, 1)
        ),
    )

    assert [row[0] for row in rows] == [date(2017, 1, 1), date(2017, 2, 1)]


def test_totals_are_not_limited_to_the_window(fixture_warehouse: Path) -> None:
    layer = layer_with_window("2017-03-01", "2017-06-01")
    _, rows = run(fixture_warehouse, compile_metric(layer, "orders"))

    assert as_number(rows[0][0]) == metric_total(fixture_warehouse, "orders")


def test_repo_window_is_the_complete_olist_months() -> None:
    assert (LAYER.complete_data.start, LAYER.complete_data.end) == (
        date(2017, 1, 1),
        date(2018, 9, 1),
    )


@pytest.mark.parametrize(
    "bad",
    [
        {"start": datetime(2017, 1, 1, 12)},
        {"start": "2017-01-01"},
        {"grain": "fortnight"},
    ],
)
def test_badly_typed_arguments_are_rejected(bad: dict[str, Any]) -> None:
    with pytest.raises(SemanticLayerError):
        compile_metric(LAYER, "revenue", **bad)


def test_empty_date_range_is_rejected() -> None:
    with pytest.raises(SemanticLayerError, match="start must be before end"):
        compile_metric(LAYER, "revenue", start=date(2018, 1, 1), end=date(2017, 1, 1))
