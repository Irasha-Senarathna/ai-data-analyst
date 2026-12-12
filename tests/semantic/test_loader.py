"""Validation rules for semantic/metrics.yml."""

from pathlib import Path
from typing import Any

import pytest
import yaml

from semantic.loader import SemanticLayerError, load_semantic_layer

EXPECTED_METRICS = {
    "revenue",
    "orders",
    "average_order_value",
    "items_per_order",
    "freight_share",
    "on_time_delivery_rate",
    "avg_delivery_days",
    "avg_review_score",
    "repeat_customer_rate",
    "active_sellers",
    "cancellation_rate",
    "rainy_day_revenue",
    "avg_daily_precipitation",
}


def valid_config() -> dict[str, Any]:
    return {
        "version": 1,
        "complete_data": {"start": "2017-01-01", "end": "2018-09-01"},
        "dimensions": [
            {"name": "region", "description": "Buyer's macro-region."},
            {"name": "state", "description": "Buyer's state code."},
        ],
        "tables": [
            {
                "name": "fct_orders",
                "description": "One row per order.",
                "time_column": "purchase_date",
                "dimensions": {"region": "region", "state": "customer_state"},
            },
            {
                "name": "fct_daily_weather",
                "description": "One row per state and day.",
                "time_column": "weather_date",
                "dimensions": {"region": "region", "state": "state"},
            },
        ],
        "metrics": [
            {
                "name": "revenue",
                "description": "Revenue in BRL.",
                "unit": "BRL",
                "base_table": "fct_orders",
                "expression": "sum(order_value)",
                "filter": "not is_canceled",
                "dimensions": ["region", "state"],
                "time_grains": ["month", "year"],
            }
        ],
    }


def write_config(tmp_path: Path, config: dict[str, Any]) -> Path:
    path = tmp_path / "metrics.yml"
    path.write_text(yaml.safe_dump(config, sort_keys=False))
    return path


def first_metric(config: dict[str, Any]) -> dict[str, Any]:
    metric: dict[str, Any] = config["metrics"][0]
    return metric


def assert_rejected(tmp_path: Path, config: dict[str, Any], message: str) -> None:
    with pytest.raises(SemanticLayerError, match=message):
        load_semantic_layer(write_config(tmp_path, config))


# --- the repo's metrics.yml -------------------------------------------------------------


def test_repo_metrics_file_defines_the_planned_metrics() -> None:
    layer = load_semantic_layer()

    assert {metric.name for metric in layer.metrics} == EXPECTED_METRICS


def test_repo_metrics_count_is_within_12_to_15() -> None:
    assert 12 <= len(load_semantic_layer().metrics) <= 15


@pytest.mark.parametrize("name", sorted(EXPECTED_METRICS))
def test_repo_metric_is_fully_described(name: str) -> None:
    metric = load_semantic_layer().metric(name)

    assert len(metric.description) > 20
    assert metric.dimensions, "every metric should allow at least one dimension"
    assert metric.time_grains, "every metric should allow at least one time grain"


def test_repo_metrics_only_use_mart_tables() -> None:
    layer = load_semantic_layer()

    assert all(table.name.startswith(("fct_", "dim_")) for table in layer.tables)


# --- validation errors --------------------------------------------------------------------


def test_minimal_valid_config_loads(tmp_path: Path) -> None:
    layer = load_semantic_layer(write_config(tmp_path, valid_config()))

    assert layer.metric("revenue").base_table == "fct_orders"


def test_unknown_dimension_on_metric_is_rejected(tmp_path: Path) -> None:
    config = valid_config()
    first_metric(config)["dimensions"].append("product_color")

    assert_rejected(tmp_path, config, "metric 'revenue': unknown dimension 'product_color'")


def test_table_dimension_must_be_declared(tmp_path: Path) -> None:
    config = valid_config()
    config["tables"][0]["dimensions"]["channel"] = "sales_channel"

    assert_rejected(tmp_path, config, "table 'fct_orders': unknown dimension 'channel'")


def test_missing_base_table_is_rejected(tmp_path: Path) -> None:
    config = valid_config()
    first_metric(config)["base_table"] = "fct_sessions"

    assert_rejected(tmp_path, config, "metric 'revenue': base table 'fct_sessions' is not declared")


def test_unknown_join_table_is_rejected(tmp_path: Path) -> None:
    config = valid_config()
    first_metric(config)["joins"] = [
        {"table": "fct_clicks", "condition": "fct_orders.id = fct_clicks.id"}
    ]

    assert_rejected(tmp_path, config, "metric 'revenue': join table 'fct_clicks' is not declared")


def test_duplicate_metric_name_is_rejected(tmp_path: Path) -> None:
    config = valid_config()
    config["metrics"].append(dict(first_metric(config)))

    assert_rejected(tmp_path, config, "duplicate metric name 'revenue'")


def test_duplicate_dimension_name_is_rejected(tmp_path: Path) -> None:
    config = valid_config()
    config["dimensions"].append({"name": "region", "description": "Again."})

    assert_rejected(tmp_path, config, "duplicate dimension name 'region'")


def test_duplicate_table_name_is_rejected(tmp_path: Path) -> None:
    config = valid_config()
    config["tables"].append(dict(config["tables"][0]))

    assert_rejected(tmp_path, config, "duplicate table name 'fct_orders'")


def test_metric_and_dimension_names_must_not_clash(tmp_path: Path) -> None:
    config = valid_config()
    first_metric(config)["name"] = "region"

    assert_rejected(tmp_path, config, "'region' is both a metric and a dimension")


def test_time_grain_needs_a_time_column(tmp_path: Path) -> None:
    config = valid_config()
    del config["tables"][0]["time_column"]

    assert_rejected(tmp_path, config, "metric 'revenue': time grains need a time column")


def test_complete_data_window_must_not_be_empty(tmp_path: Path) -> None:
    config = valid_config()
    config["complete_data"] = {"start": "2018-09-01", "end": "2017-01-01"}

    assert_rejected(tmp_path, config, "complete_data: start must be before end")


def test_unsupported_time_grain_is_rejected(tmp_path: Path) -> None:
    config = valid_config()
    first_metric(config)["time_grains"] = ["fortnight"]

    assert_rejected(tmp_path, config, "time_grains")


@pytest.mark.parametrize(
    ("field", "bad_sql"),
    [
        ("expression", "sum(order_value"),
        ("expression", "sum(order_value); drop table marts.fct_orders"),
        ("expression", "select sum(order_value) from marts.fct_orders"),
        ("expression", "(select max(order_value) from marts.fct_orders)"),
        ("filter", "not is_canceled; pragma version"),
    ],
)
def test_invalid_sql_fragment_is_rejected(tmp_path: Path, field: str, bad_sql: str) -> None:
    config = valid_config()
    first_metric(config)[field] = bad_sql

    assert_rejected(tmp_path, config, "single SQL expression")


def test_bad_identifier_is_rejected(tmp_path: Path) -> None:
    config = valid_config()
    first_metric(config)["base_table"] = "fct_orders; drop table x"

    assert_rejected(tmp_path, config, "base_table")


def test_misspelled_field_is_rejected(tmp_path: Path) -> None:
    config = valid_config()
    first_metric(config)["expresion"] = first_metric(config).pop("expression")

    assert_rejected(tmp_path, config, "expresion")


def test_missing_file_gives_a_clear_error(tmp_path: Path) -> None:
    with pytest.raises(SemanticLayerError, match="not found"):
        load_semantic_layer(tmp_path / "nope.yml")


def test_non_mapping_yaml_gives_a_clear_error(tmp_path: Path) -> None:
    path = tmp_path / "metrics.yml"
    path.write_text("- just\n- a list\n")

    with pytest.raises(SemanticLayerError, match="must be a YAML mapping"):
        load_semantic_layer(path)


def test_unknown_metric_lookup_lists_known_metrics(tmp_path: Path) -> None:
    layer = load_semantic_layer(write_config(tmp_path, valid_config()))

    with pytest.raises(SemanticLayerError, match="unknown metric 'profit'.*revenue"):
        layer.metric("profit")
