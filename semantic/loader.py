"""Load and validate the semantic layer (semantic/metrics.yml).

The YAML declares dimensions, the mart tables metrics are built on, and the metrics
themselves. Cross-references are checked here so a bad edit fails loudly at load time.
"""

from collections import Counter
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from typing import Annotated, Literal, Self

import sqlglot
import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)
from sqlglot import exp
from sqlglot.errors import SqlglotError

DEFAULT_METRICS_PATH = Path(__file__).resolve().parent / "metrics.yml"
SQL_DIALECT = "duckdb"

Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z_][a-z0-9_]*$")]
TimeGrain = Literal["day", "week", "month", "quarter", "year"]
Unit = Literal["BRL", "count", "ratio", "days", "score", "mm", "number"]


class SemanticLayerError(ValueError):
    """metrics.yml is invalid, or a metric request cannot be compiled."""


def check_sql_expression(sql: str) -> str:
    """Accept exactly one scalar/boolean SQL expression, with no subquery."""
    try:
        nodes = sqlglot.parse(sql, read=SQL_DIALECT)
    except SqlglotError as error:
        raise ValueError(f"must be a single SQL expression: {sql!r} ({error})") from error
    node = nodes[0] if len(nodes) == 1 else None
    if not isinstance(node, exp.Condition) or node.find(exp.Query) is not None:
        raise ValueError(f"must be a single SQL expression without subqueries: {sql!r}")
    return sql


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Dimension(_Model):
    name: Identifier
    description: str = Field(min_length=1)


class Table(_Model):
    name: Identifier
    description: str = Field(min_length=1)
    time_column: Identifier | None = None
    dimensions: dict[Identifier, Identifier] = Field(default_factory=dict)
    """Dimension name -> column on this table."""


class Join(_Model):
    table: Identifier
    condition: str

    _check_condition = field_validator("condition")(check_sql_expression)


class Metric(_Model):
    name: Identifier
    description: str = Field(min_length=1)
    unit: Unit
    base_table: Identifier
    expression: str
    filter: str | None = None
    joins: tuple[Join, ...] = ()
    dimensions: tuple[Identifier, ...] = ()
    time_grains: tuple[TimeGrain, ...] = ()

    _check_expression = field_validator("expression")(check_sql_expression)

    @field_validator("filter")
    @classmethod
    def _check_filter(cls, value: str | None) -> str | None:
        return None if value is None else check_sql_expression(value)


class DateWindow(_Model):
    """Days with complete data: `start` inclusive, `end` exclusive."""

    start: date
    end: date

    @model_validator(mode="after")
    def _check_order(self) -> Self:
        if self.start >= self.end:
            raise ValueError("complete_data: start must be before end")
        return self


def duplicates(names: Iterable[str]) -> list[str]:
    return [name for name, count in Counter(names).items() if count > 1]


class SemanticLayer(_Model):
    version: Literal[1]
    complete_data: DateWindow
    dimensions: tuple[Dimension, ...]
    tables: tuple[Table, ...]
    metrics: tuple[Metric, ...]

    @model_validator(mode="after")
    def _check_references(self) -> Self:
        problems = [
            *(f"duplicate dimension name '{n}'" for n in duplicates(self.dimension_names)),
            *(f"duplicate table name '{n}'" for n in duplicates(t.name for t in self.tables)),
            *(f"duplicate metric name '{n}'" for n in duplicates(m.name for m in self.metrics)),
            *(
                f"'{name}' is both a metric and a dimension"
                for name in sorted({m.name for m in self.metrics} & set(self.dimension_names))
            ),
            *(problem for table in self.tables for problem in self._table_problems(table)),
            *(problem for metric in self.metrics for problem in self._metric_problems(metric)),
        ]
        if problems:
            raise ValueError("\n".join(problems))
        return self

    def _table_problems(self, table: Table) -> list[str]:
        return [
            f"table '{table.name}': unknown dimension '{name}'"
            for name in table.dimensions
            if name not in self.dimension_names
        ]

    def _metric_problems(self, metric: Metric) -> list[str]:
        prefix = f"metric '{metric.name}'"
        tables = {table.name: table for table in self.tables}
        problems = [
            f"{prefix}: join table '{join.table}' is not declared in tables"
            for join in metric.joins
            if join.table not in tables
        ]
        base = tables.get(metric.base_table)
        if base is None:
            return [f"{prefix}: base table '{metric.base_table}' is not declared in tables"]
        allowed = ", ".join(base.dimensions) or "none"
        problems += [
            f"{prefix}: unknown dimension '{name}' (base table '{base.name}' allows: {allowed})"
            for name in metric.dimensions
            if name not in base.dimensions
        ]
        if metric.time_grains and base.time_column is None:
            problems.append(f"{prefix}: time grains need a time column on '{base.name}'")
        return problems

    @property
    def dimension_names(self) -> list[str]:
        return [dimension.name for dimension in self.dimensions]

    def metric(self, name: str) -> Metric:
        for metric in self.metrics:
            if metric.name == name:
                return metric
        known = ", ".join(sorted(m.name for m in self.metrics))
        raise SemanticLayerError(f"unknown metric '{name}'. Known metrics: {known}")

    def table(self, name: str) -> Table:
        for table in self.tables:
            if table.name == name:
                return table
        raise SemanticLayerError(f"unknown table '{name}'")


def load_semantic_layer(path: Path = DEFAULT_METRICS_PATH) -> SemanticLayer:
    """Read and validate metrics.yml. Raises SemanticLayerError with every problem found."""
    if not path.is_file():
        raise SemanticLayerError(f"semantic layer file not found: {path}")
    data = yaml.safe_load(path.read_text())
    if not isinstance(data, dict):
        raise SemanticLayerError(f"{path} must be a YAML mapping at the top level")
    try:
        return SemanticLayer.model_validate(data)
    except ValidationError as error:
        raise SemanticLayerError(f"invalid semantic layer {path}:\n{error}") from error
