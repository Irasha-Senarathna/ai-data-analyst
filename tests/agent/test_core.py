"""End-to-end agent.core.answer_question against the synthetic fixture warehouse.

Every test uses MockProvider, so this exercises the real metric selection, the real
semantic-layer compiler, the real SQL guard, and a real DuckDB query — the only thing
not real is the one LLM call at the end (see agent/llm.py for why, and docs/plan.md for
what a live-model eval would cover instead, M7).
"""

from pathlib import Path

import pytest

from agent.core import AgentError, answer_question
from agent.llm import MockProvider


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
