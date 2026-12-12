"""Orchestrate one question: select metric -> compile SQL -> guard -> run -> chart -> explain.

This is the M5 "core agent" scope: a single question in, one answer out. Multi-turn memory,
the self-correction retry loop, and "why" breakdowns are a later milestone (docs/plan.md,
M6) and are not implemented here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from agent.chart import build_chart_spec
from agent.executor import run_query
from agent.guardrails.sql_guard import GuardError
from agent.llm import LLMError, Provider, get_provider
from agent.selection import ParsedQuestion, SelectionError, parse_question
from semantic.compile import compile_metric
from semantic.loader import SemanticLayer, SemanticLayerError, load_semantic_layer


class AgentError(ValueError):
    """The question could not be answered. Safe to show `str(error)` to the user."""


@dataclass
class AskResult:
    question: str
    answer: str
    metric: str
    dimensions: tuple[str, ...]
    grain: str | None
    start: date | None
    end: date | None
    sql: str
    columns: list[str]
    rows: list[dict[str, Any]]
    chart: dict[str, Any]
    provider: str
    notes: list[str] = field(default_factory=list)


def summarize_result(metric_name: str, rows: list[dict[str, Any]]) -> str:
    """A short, deterministic description of the result, given to the LLM as grounding."""
    if not rows:
        return f"The query returned no rows for '{metric_name}'."
    if len(rows) == 1 and len(rows[0]) == 1:
        value = next(iter(rows[0].values()))
        return f"{metric_name} is {value}."
    sample = rows[: min(3, len(rows))]
    return f"{len(rows)} row(s) were returned for '{metric_name}'. First rows: {sample}."


def answer_question(
    question: str,
    *,
    warehouse_path: Path,
    layer: SemanticLayer | None = None,
    provider: Provider | None = None,
) -> AskResult:
    """Answer one plain-English question end to end. Raises AgentError on any bad input."""
    if not question or not question.strip():
        raise AgentError("the question must not be empty")

    layer = layer or load_semantic_layer()
    provider = provider or get_provider()

    try:
        parsed: ParsedQuestion = parse_question(question, layer)
    except SelectionError as error:
        raise AgentError(str(error)) from error

    try:
        sql = compile_metric(
            layer,
            parsed.metric.name,
            dimensions=parsed.dimensions,
            grain=parsed.grain,
            start=parsed.start,
            end=parsed.end,
        )
    except SemanticLayerError as error:
        raise AgentError(str(error)) from error

    try:
        result = run_query(sql, warehouse_path)
    except GuardError as error:
        # The compiler only emits SQL built from the validated semantic layer, so this
        # should never happen; treat it as a hard agent error rather than a 500.
        raise AgentError(f"generated SQL failed the safety guard: {error}") from error

    chart = build_chart_spec(
        metric_name=parsed.metric.name,
        dimensions=parsed.dimensions,
        grain=parsed.grain,
        columns=result.columns,
        rows=result.rows,
    )
    summary = summarize_result(parsed.metric.name, result.rows)
    try:
        answer = provider.explain(
            question=question, metric=parsed.metric.name, sql=sql, result_summary=summary
        )
    except LLMError as error:
        raise AgentError(f"could not get an explanation from the LLM: {error}") from error

    return AskResult(
        question=question,
        answer=answer,
        metric=parsed.metric.name,
        dimensions=parsed.dimensions,
        grain=parsed.grain,
        start=parsed.start,
        end=parsed.end,
        sql=sql,
        columns=result.columns,
        rows=result.rows,
        chart=chart,
        provider=provider.name,
        notes=parsed.dropped,
    )
