"""Validate that agent-produced SQL is a single read-only SELECT over allow-listed tables.

The semantic-layer compiler (`semantic/compile.py`) only ever emits SQL built from the
validated `semantic/metrics.yml`, but every query still passes through this guard before it
touches the warehouse (defense in depth). This covers the M5 scope: DDL/DML, multiple
statements, file/system functions, and the marts-only table allow-list. Row-level security
and full prompt-injection hardening are M9 (see docs/plan.md) and are not implemented here.
"""

from __future__ import annotations

import re

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

SQL_DIALECT = "duckdb"
ALLOWED_SCHEMA = "marts"
ROW_LIMIT = 1000

# Functions/statements that read files, change config, or reach outside the warehouse.
_BLOCKED_FUNCTION_PATTERN = re.compile(
    r"\b(read_\w*|glob|attach|detach|copy|pragma|install|load|export|import|call)\s*\(",
    re.IGNORECASE,
)


class GuardError(ValueError):
    """The SQL did not pass the read-only / allow-list guard."""


def ensure_safe_select(sql: str) -> None:
    """Raise GuardError unless `sql` is exactly one SELECT over `marts.*` tables.

    Checks, in order: parses cleanly; is exactly one statement; that statement is a
    SELECT (a leading WITH clause is fine, sqlglot attaches it to the SELECT node); every
    table read is in the `marts` schema; no blocked file/system function is called.
    """
    try:
        statements = [s for s in sqlglot.parse(sql, read=SQL_DIALECT) if s is not None]
    except SqlglotError as error:
        raise GuardError(f"could not parse SQL: {error}") from error

    if len(statements) != 1:
        raise GuardError(f"exactly one SQL statement is allowed, got {len(statements)}")

    statement = statements[0]
    if not isinstance(statement, exp.Select):
        raise GuardError(
            "only a single SELECT (optionally with a WITH clause) is allowed, "
            f"got {type(statement).__name__}"
        )

    _check_tables(statement)
    _check_blocked_functions(statement)


def _check_tables(statement: exp.Select) -> None:
    tables = list(statement.find_all(exp.Table))
    if not tables:
        raise GuardError("query does not read from any table")
    for table in tables:
        schema = table.db
        if schema != ALLOWED_SCHEMA:
            qualified = f"{schema}.{table.name}" if schema else table.name
            raise GuardError(
                f"table '{qualified}' is not in the allow-listed '{ALLOWED_SCHEMA}' schema"
            )


def _check_blocked_functions(statement: exp.Select) -> None:
    rendered = statement.sql(dialect=SQL_DIALECT)
    match = _BLOCKED_FUNCTION_PATTERN.search(rendered)
    if match:
        raise GuardError(f"blocked function call: {match.group(1)}(...)")


def wrap_with_row_limit(sql: str, limit: int = ROW_LIMIT) -> str:
    """Cap any query's result at `limit` rows without needing to understand its shape."""
    return f"select * from (\n{sql}\n) as guarded_result\nlimit {limit}"  # noqa: S608
