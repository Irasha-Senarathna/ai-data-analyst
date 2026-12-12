"""End-to-end agent.core.answer_question against the synthetic fixture warehouse.

Every test uses MockProvider, so this exercises the real metric selection, the real
semantic-layer compiler, the real SQL guard, and a real DuckDB query — the only thing
not real is the one LLM call at the end (see agent/llm.py for why, and docs/plan.md for
what a live-model eval would cover instead, M7).
"""

from pathlib import Path

import pytest

from agent.core import AgentError, answer_question
from agent.llm import LLMError, MockProvider, Provider


def test_answer_question_totals(fixture_warehouse: Path) -> None:
    result = answer_question(
        "What was total revenue in 2017?",
        warehouse_path=fixture_warehouse,
        provider=MockProvider(),
    )

    assert result.metric == "revenue"
    assert result.dimensions == ()
    assert result.chart["type"] == "number"
    assert len(result.rows) == 1
    assert result.rows[0]["revenue"] > 0
    assert "marts.fct_orders" in result.sql
    assert result.provider == "mock"


def test_answer_question_with_a_dimension_gives_a_bar_chart(fixture_warehouse: Path) -> None:
    result = answer_question(
        "What is the cancellation rate by region?",
        warehouse_path=fixture_warehouse,
        provider=MockProvider(),
    )

    assert result.metric == "cancellation_rate"
    assert result.dimensions == ("region",)
    assert result.chart["type"] == "bar"
    assert len(result.rows) > 1
    assert all(0 <= row["cancellation_rate"] <= 1 for row in result.rows)


def test_answer_question_with_a_grain_gives_a_line_chart(fixture_warehouse: Path) -> None:
    result = answer_question(
        "What was monthly average order value in 2017?",
        warehouse_path=fixture_warehouse,
        provider=MockProvider(),
    )

    assert result.metric == "average_order_value"
    assert result.grain == "month"
    assert result.chart["type"] == "line"
    assert len(result.rows) == 12


def test_answer_question_with_grain_and_dimension_keeps_both(fixture_warehouse: Path) -> None:
    """ "monthly revenue by region" must keep the region breakdown in the chart spec instead
    of silently flattening it into one misleading line (issue #5)."""
    result = answer_question(
        "What was monthly revenue by region in 2017?",
        warehouse_path=fixture_warehouse,
        provider=MockProvider(),
    )

    assert result.metric == "revenue"
    assert result.dimensions == ("region",)
    assert result.grain == "month"
    assert result.chart["type"] == "line"
    assert result.chart["series"] == "region"
    assert "region" in result.columns


def test_answer_question_rejects_an_empty_question(fixture_warehouse: Path) -> None:
    with pytest.raises(AgentError, match="must not be empty"):
        answer_question("", warehouse_path=fixture_warehouse, provider=MockProvider())


def test_answer_question_rejects_an_unmatched_question(fixture_warehouse: Path) -> None:
    with pytest.raises(AgentError, match="could not match a metric"):
        answer_question(
            "What is the meaning of life?",
            warehouse_path=fixture_warehouse,
            provider=MockProvider(),
        )


def test_answer_includes_the_mock_disclaimer_so_callers_know_no_live_llm_ran(
    fixture_warehouse: Path,
) -> None:
    result = answer_question(
        "How many active sellers do we have?",
        warehouse_path=fixture_warehouse,
        provider=MockProvider(),
    )

    assert "no live LLM call was made" in result.answer


class _FailingProvider(Provider):
    """Always raises LLMError, simulating an unreachable/misbehaving Ollama server."""

    name = "failing"

    def explain(self, *, question: str, metric: str, sql: str, result_summary: str) -> str:
        raise LLMError("Ollama request failed: connection refused")


def test_answer_question_converts_an_llm_error_into_a_clean_agent_error(
    fixture_warehouse: Path,
) -> None:
    """Before this fix, LLMError propagated uncaught past answer_question and api/main.py's
    /ask handler (which only catches AgentError), producing a raw 500 (issue #2)."""
    with pytest.raises(AgentError, match="could not get an explanation"):
        answer_question(
            "What was total revenue in 2017?",
            warehouse_path=fixture_warehouse,
            provider=_FailingProvider(),
        )
