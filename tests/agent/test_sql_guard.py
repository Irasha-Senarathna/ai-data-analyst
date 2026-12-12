"""The guard accepts every compiled metric and rejects DDL/DML, multi-statement SQL, file
and system functions, and tables outside the `marts` schema."""

import pytest

from agent.guardrails.sql_guard import GuardError, ensure_safe_select, wrap_with_row_limit
from semantic.compile import compile_metric
from semantic.loader import load_semantic_layer

LAYER = load_semantic_layer()


@pytest.mark.parametrize("name", [metric.name for metric in LAYER.metrics])
def test_every_compiled_metric_passes_the_guard(name: str) -> None:
    metric = LAYER.metric(name)
    sql = compile_metric(
        LAYER,
        name,
        dimensions=metric.dimensions,
        grain=metric.time_grains[0] if metric.time_grains else None,
    )

    ensure_safe_select(sql)  # must not raise


@pytest.mark.parametrize(
    ("label", "sql"),
    [
        ("ddl", "drop table marts.fct_orders"),
        ("dml_update", "update marts.fct_orders set order_value = 0"),
        ("dml_insert", "insert into marts.fct_orders values (1)"),
        ("multi_statement", "select 1; drop table marts.fct_orders"),
        ("trailing_statement", "select * from marts.fct_orders; select 1"),
        ("read_csv", "select * from read_csv('x.csv')"),
        ("read_parquet", "select * from read_parquet('x.parquet')"),
        ("attach", "attach 'other.db' as other"),
        ("copy", "copy marts.fct_orders to 'x.csv'"),
        ("pragma", "pragma table_info('marts.fct_orders')"),
        ("install", "install 'httpfs'"),
        ("load", "load 'httpfs'"),
        ("non_mart_schema", "select * from raw.orders"),
        ("unqualified_table", "select * from fct_orders"),
        ("non_mart_in_join", "select * from marts.fct_orders join raw.orders using (order_id)"),
    ],
)
def test_guard_rejects(label: str, sql: str) -> None:
    with pytest.raises(GuardError):
        ensure_safe_select(sql)


def test_guard_rejects_empty_statement() -> None:
    with pytest.raises(GuardError):
        ensure_safe_select("")


def test_row_limit_wraps_without_changing_the_inner_query() -> None:
    inner = "select region, sum(order_value) as revenue from marts.fct_orders group by 1"

    wrapped = wrap_with_row_limit(inner, limit=10)

    assert inner in wrapped
    assert "limit 10" in wrapped
    ensure_safe_select(wrapped)  # the wrapped query must itself still pass the guard
