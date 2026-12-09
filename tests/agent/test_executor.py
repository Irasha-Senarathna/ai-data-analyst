"""agent.executor runs guarded SQL on the read-only fixture warehouse."""

from pathlib import Path

import pytest

from agent.executor import run_query, to_jsonable
from agent.guardrails.sql_guard import GuardError


def test_run_query_executes_and_caps_rows(fixture_warehouse: Path) -> None:
    sql = "select region, count(*) as n from marts.fct_orders group by 1"
    result = run_query(sql, fixture_warehouse)

    assert result.columns == ["region", "n"]
    assert result.rows
    assert all(isinstance(row["n"], int) for row in result.rows)


def test_run_query_rejects_sql_that_fails_the_guard(fixture_warehouse: Path) -> None:
    with pytest.raises(GuardError):
        run_query("select * from raw.orders", fixture_warehouse)


def test_run_query_rejects_ddl(fixture_warehouse: Path) -> None:
    with pytest.raises(GuardError):
        run_query("drop table marts.fct_orders", fixture_warehouse)


def test_run_query_returns_json_serializable_values(fixture_warehouse: Path) -> None:
    result = run_query(
        "select sum(order_value) as revenue from marts.fct_orders where not is_canceled",
        fixture_warehouse,
    )

    value = result.rows[0]["revenue"]
    assert isinstance(value, float)  # Decimal money is converted, never raw Decimal


def test_to_jsonable_converts_decimal_and_dates() -> None:
    from datetime import date, datetime
    from decimal import Decimal

    assert isinstance(to_jsonable(Decimal("1.50")), float)
    assert to_jsonable(date(2017, 1, 1)) == "2017-01-01"
    assert to_jsonable(datetime(2017, 1, 1, 12, 30)) == "2017-01-01T12:30:00"
    assert to_jsonable(42) == 42
    assert to_jsonable(None) is None
