"""Keyword-based metric/dimension/grain/date selection (agent/selection.py)."""

from datetime import date

import pytest

from agent.selection import (
    SelectionError,
    parse_question,
    select_date_range,
    select_dimensions,
    select_grain,
    select_metric,
)
from semantic.loader import SemanticLayer, load_semantic_layer

LAYER = load_semantic_layer()


@pytest.mark.parametrize(
    ("question", "expected_metric"),
    [
        ("What was total revenue in 2017?", "revenue"),
        ("How many orders did we get last year?", "orders"),
        ("What is the average order value?", "average_order_value"),
        ("How many items per order on average?", "items_per_order"),
        ("What share of revenue is freight?", "freight_share"),
        ("What is our on-time delivery rate?", "on_time_delivery_rate"),
        ("How many days does delivery take on average?", "avg_delivery_days"),
        ("What is the average review score?", "avg_review_score"),
        ("What is the repeat customer rate?", "repeat_customer_rate"),
        ("How many active sellers do we have?", "active_sellers"),
        ("What is the cancellation rate?", "cancellation_rate"),
        ("How much revenue comes from rainy days?", "rainy_day_revenue"),
        ("What is the average daily precipitation?", "avg_daily_precipitation"),
    ],
)
def test_select_metric_matches_the_intended_metric(question: str, expected_metric: str) -> None:
    assert select_metric(question, LAYER).name == expected_metric


def test_select_metric_raises_for_an_unrelated_question() -> None:
    with pytest.raises(SelectionError, match="could not match a metric"):
        select_metric("What is the meaning of life?", LAYER)


def test_select_metric_basket_size_resolves_to_items_per_order() -> None:
    """ "basket size" means items per basket, not average spend; it used to be registered for
    both metrics, so declaration order always won and items_per_order could never be picked
    via this phrase (issue #3)."""
    assert select_metric("What is our basket size?", LAYER).name == "items_per_order"


def test_select_metric_average_order_value_has_its_own_distinct_trigger() -> None:
    assert select_metric("What is the average basket?", LAYER).name == "average_order_value"


def test_select_dimensions_matches_an_allowed_dimension() -> None:
    metric = LAYER.metric("revenue")

    assert select_dimensions("revenue by region", metric) == ["region"]


def test_select_dimensions_ignores_a_dimension_the_metric_does_not_allow() -> None:
    metric = LAYER.metric("avg_daily_precipitation")  # does not allow 'payment_type'

    assert select_dimensions("precipitation by payment type", metric) == []


def test_select_dimensions_distinguishes_seller_region_from_region() -> None:
    metric = LAYER.metric("active_sellers")

    assert select_dimensions("active sellers by seller region", metric) == ["seller_region"]
    assert select_dimensions("active sellers by region", metric) == ["region"]


def test_select_dimensions_does_not_match_state_as_a_substring_of_statement() -> None:
    """Plain substring containment ("state" in "statement") used to false-positive on
    unrelated words; matching must respect word boundaries (issue #4)."""
    metric = LAYER.metric("revenue")

    assert select_dimensions("give me a revenue statement", metric) == []
    assert select_dimensions("revenue by state", metric) == ["state"]


def test_select_dimensions_can_match_more_than_one() -> None:
    metric = LAYER.metric("revenue")

    assert set(select_dimensions("revenue by region and payment type", metric)) == {
        "region",
        "payment_type",
    }


def test_select_grain_matches_a_supported_grain() -> None:
    metric = LAYER.metric("revenue")

    assert select_grain("monthly revenue", metric) == "month"


def test_select_grain_ignores_an_unsupported_grain() -> None:
    metric = LAYER.metric("freight_share")  # does not allow the 'day' grain

    assert select_grain("daily freight share", metric) is None


def test_select_grain_is_none_without_a_trigger() -> None:
    metric = LAYER.metric("revenue")

    assert select_grain("revenue by region", metric) is None


def test_select_date_range_parses_a_single_year() -> None:
    assert select_date_range("revenue in 2017") == (date(2017, 1, 1), date(2018, 1, 1))


def test_select_date_range_parses_a_year_span() -> None:
    assert select_date_range("revenue from 2017 to 2018") == (date(2017, 1, 1), date(2019, 1, 1))


def test_select_date_range_is_none_without_a_year() -> None:
    assert select_date_range("what was revenue") == (None, None)


def test_parse_question_combines_metric_dimension_grain_and_dates() -> None:
    parsed = parse_question("What was monthly revenue by region in 2017?", LAYER)

    assert parsed.metric.name == "revenue"
    assert parsed.dimensions == ("region",)
    assert parsed.grain == "month"
    assert parsed.start == date(2017, 1, 1)
    assert parsed.end == date(2018, 1, 1)
    assert parsed.dropped == []


def test_parse_question_drops_a_date_range_the_base_table_cannot_filter_on() -> None:
    """Every real mart table has a time column; build one without to exercise the drop path."""
    layer = SemanticLayer.model_validate(
        {
            "version": 1,
            "complete_data": {"start": "2017-01-01", "end": "2018-09-01"},
            "dimensions": [],
            "tables": [{"name": "fct_orders", "description": "x"}],  # no time_column
            "metrics": [
                {
                    "name": "orders",
                    "description": "Number of orders.",
                    "unit": "count",
                    "base_table": "fct_orders",
                    "expression": "count(*)",
                }
            ],
        }
    )

    parsed = parse_question("how many orders in 2017?", layer)

    assert parsed.metric.name == "orders"
    assert parsed.start is None and parsed.end is None
    assert parsed.dropped and "date range" in parsed.dropped[0]
