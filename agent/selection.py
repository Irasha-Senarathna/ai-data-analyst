"""Select a metric, dimensions, time grain and date range from a plain-English question.

v1 is deliberately simple and deterministic (keyword matching, not an LLM or embeddings),
so the whole `/ask` flow is testable without any model call. `agent/llm.py` is only used
afterwards, to phrase the already-computed answer in words.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from semantic.loader import Metric, SemanticLayer, TimeGrain

# Extra words/phrases that point at a metric beyond its own name and description. Keys must
# be metric names declared in semantic/metrics.yml.
METRIC_SYNONYMS: dict[str, tuple[str, ...]] = {
    "revenue": ("sales", "gmv", "money", "earn", "earned"),
    "orders": ("order volume", "number of orders", "how many orders"),
    "average_order_value": ("aov", "average order", "average basket"),
    "items_per_order": ("items per order", "basket size", "items in an order"),
    "freight_share": ("freight", "shipping cost", "shipping share"),
    "on_time_delivery_rate": ("on time", "on-time", "late delivery", "arrived on time"),
    "avg_delivery_days": (
        "delivery time",
        "days to deliver",
        "shipping time",
        "how long",
        "how many days",
        "take to deliver",
    ),
    "avg_review_score": ("review", "reviews", "rating", "ratings", "satisfaction"),
    "repeat_customer_rate": ("repeat customer", "repeat customers", "retention", "returning"),
    "active_sellers": ("active seller", "active sellers", "how many sellers"),
    "cancellation_rate": ("cancellation", "cancellations", "canceled", "cancelled"),
    "rainy_day_revenue": ("rainy day", "rain", "rainy"),
    "avg_daily_precipitation": ("precipitation", "rainfall", "how much rain", "mm of rain"),
}

# Dimension name -> phrases in the question that request a breakdown by it.
DIMENSION_TRIGGERS: dict[str, tuple[str, ...]] = {
    "region": ("region", "regions", "macro-region", "macro region"),
    "state": ("state", "states", "by state", "per state"),
    "payment_type": ("payment type", "payment method", "payment types", "how people pay"),
    "category": ("category", "categories", "product category", "product categories"),
    "seller_state": ("seller state", "seller's state", "seller states"),
    "seller_region": ("seller region", "seller's region", "seller regions"),
}

GRAIN_TRIGGERS: dict[TimeGrain, tuple[str, ...]] = {
    "day": ("daily", "by day", "per day", "each day"),
    "week": ("weekly", "by week", "per week", "each week"),
    "month": ("monthly", "by month", "per month", "each month"),
    "quarter": ("quarterly", "by quarter", "per quarter", "each quarter"),
    "year": ("yearly", "annual", "annually", "by year", "per year", "each year"),
}

YEAR_PATTERN = re.compile(r"\b(19|20)\d{2}\b")

_WORD_PATTERN = re.compile(r"[a-z]+")

# Common words filtered out of bag-of-words scoring so they can't tip a tie (e.g. "what",
# "is", "the" appear in nearly every question and every metric description).
STOPWORDS = frozenset(
    [
        "a",
        "an",
        "the",
        "is",
        "are",
        "was",
        "were",
        "do",
        "does",
        "did",
        "how",
        "what",
        "which",
        "who",
        "when",
        "where",
        "why",
        "in",
        "on",
        "at",
        "by",
        "for",
        "to",
        "of",
        "from",
        "with",
        "and",
        "or",
        "that",
        "this",
        "these",
        "those",
        "we",
        "you",
        "it",
        "its",
        "per",
        "our",
        "many",
        "much",
    ]
)


def tokenize(text: str) -> set[str]:
    return set(_WORD_PATTERN.findall(text.lower()))


def significant_tokens(text: str) -> set[str]:
    """Tokens used for bag-of-words scoring: stopwords removed so they can't tip a tie."""
    return tokenize(text) - STOPWORDS


@dataclass
class ParsedQuestion:
    """What the question asked for, before it is checked against the metric's own rules."""

    metric: Metric
    dimensions: tuple[str, ...] = ()
    grain: TimeGrain | None = None
    start: date | None = None
    end: date | None = None
    score: int = 0
    dropped: list[str] = field(default_factory=list)
    """Human-readable notes about requests that were dropped (unsupported for this metric)."""


class SelectionError(ValueError):
    """No metric in the semantic layer matches the question well enough to answer it."""


def score_metric(question: str, tokens: set[str], metric: Metric) -> int:
    score = 0
    name_phrase = metric.name.replace("_", " ")
    if name_phrase in question:
        score += 5
    score += len(tokens & significant_tokens(metric.name.replace("_", " ")))
    score += len(tokens & significant_tokens(metric.description))
    for synonym in METRIC_SYNONYMS.get(metric.name, ()):
        if synonym in question:
            score += 3
    return score


def select_metric(question: str, layer: SemanticLayer) -> Metric:
    """Pick the best-scoring metric. Ties keep the first (declaration order, deterministic)."""
    normalized = question.lower()
    tokens = significant_tokens(normalized)
    scored = [(score_metric(normalized, tokens, metric), metric) for metric in layer.metrics]
    best_score, best_metric = max(scored, key=lambda pair: pair[0])
    if best_score <= 0:
        known = ", ".join(sorted(m.name for m in layer.metrics))
        raise SelectionError(f"could not match a metric to this question. Known metrics: {known}")
    return best_metric


def select_dimensions(question: str, metric: Metric) -> list[str]:
    """Match dimension trigger phrases, most specific first.

    "seller_region" is checked (and its matched phrase removed from the working text)
    before "region", so "by seller region" doesn't also trigger the generic buyer "region".
    """
    remaining = question.lower()
    order = {name: index for index, name in enumerate(metric.dimensions)}
    most_specific_first = sorted(metric.dimensions, key=lambda name: -len(name))
    selected: set[str] = set()
    for name in most_specific_first:
        triggers = DIMENSION_TRIGGERS.get(name, ())
        matches = [
            trigger for trigger in triggers if re.search(rf"\b{re.escape(trigger)}\b", remaining)
        ]
        if matches:
            selected.add(name)
            for trigger in matches:
                remaining = re.sub(rf"\b{re.escape(trigger)}\b", " ", remaining)
    return sorted(selected, key=lambda name: order[name])


def select_grain(question: str, metric: Metric) -> TimeGrain | None:
    normalized = question.lower()
    for grain, triggers in GRAIN_TRIGGERS.items():
        if grain in metric.time_grains and any(trigger in normalized for trigger in triggers):
            return grain
    return None


def select_date_range(question: str) -> tuple[date | None, date | None]:
    """Only whole-year ranges are understood in v1 ("in 2017", "2017 to 2018")."""
    years = sorted({int(match.group()) for match in YEAR_PATTERN.finditer(question)})
    if not years:
        return None, None
    start = date(years[0], 1, 1)
    end = date(years[-1] + 1, 1, 1)
    return start, end


def parse_question(question: str, layer: SemanticLayer) -> ParsedQuestion:
    """Select a metric and everything the question asked to slice it by.

    Requests the metric does not support (an unsupported dimension or grain) are dropped
    rather than raising, so the agent still answers with whatever part of the question the
    governed metric can serve; `ParsedQuestion.dropped` records what was left out.
    """
    metric = select_metric(question, layer)
    dropped: list[str] = []

    requested_dimensions = select_dimensions(question, metric)
    dimensions = tuple(dict.fromkeys(requested_dimensions))  # dedupe, keep order

    grain = select_grain(question, metric)
    start, end = select_date_range(question)
    table = layer.table(metric.base_table)
    if (start or end) and table.time_column is None:
        # The metric's base table has no time column to filter on; drop the date range
        # rather than letting compile_metric raise.
        dropped.append(f"a date range ('{metric.base_table}' has no time column)")
        start, end = None, None

    return ParsedQuestion(
        metric=metric,
        dimensions=dimensions,
        grain=grain,
        start=start,
        end=end,
        dropped=dropped,
    )
