"""Run guarded SQL against the read-only warehouse and return JSON-serializable rows."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from agent.guardrails.sql_guard import ensure_safe_select, wrap_with_row_limit
from pipeline.warehouse import connect_read_only


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[dict[str, Any]]


def to_jsonable(value: Any) -> Any:
    """DuckDB returns Decimal for money and date/datetime for time columns."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def run_query(sql: str, warehouse_path: Path) -> QueryResult:
    """Guard, cap at 1000 rows, and execute `sql` on the read-only warehouse."""
    ensure_safe_select(sql)
    capped_sql = wrap_with_row_limit(sql)
    with connect_read_only(warehouse_path) as con:
        cursor = con.execute(capped_sql)
        columns = [description[0] for description in cursor.description]
        rows = [
            {column: to_jsonable(value) for column, value in zip(columns, row, strict=True)}
            for row in cursor.fetchall()
        ]
    return QueryResult(columns=columns, rows=rows)
