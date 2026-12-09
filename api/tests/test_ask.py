"""POST /ask, against the synthetic fixture warehouse and the mock LLM provider.

No test here needs Ollama or Kaggle: `LLM_PROVIDER=mock` and `WAREHOUSE_PATH` pointing at
the fixture warehouse are set per test via monkeypatch, exactly as a real deployment would
set them through `.env` (docs/architecture.md, D4/D5).
"""

import importlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api.main as api_main
from agent.llm import LLMError, Provider
from api.main import app


@pytest.fixture(autouse=True)
def _mock_llm(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "mock")


@pytest.fixture(autouse=True)
def _point_at_fixture_warehouse(monkeypatch: pytest.MonkeyPatch, fixture_warehouse: Path) -> None:
    monkeypatch.setenv("WAREHOUSE_PATH", str(fixture_warehouse))


def test_ask_answers_a_simple_total_question() -> None:
    client = TestClient(app)

    response = client.post("/ask", json={"question": "What was total revenue in 2017?"})

    assert response.status_code == 200
    body = response.json()
    assert body["metric"] == "revenue"
    assert body["provider"] == "mock"
    assert body["chart"]["type"] == "number"
    assert len(body["rows"]) == 1
    assert body["rows"][0]["revenue"] > 0
    assert "marts.fct_orders" in body["sql"]
    assert "no live LLM call was made" in body["answer"]


def test_ask_answers_a_breakdown_question_with_a_bar_chart() -> None:
    client = TestClient(app)

    response = client.post("/ask", json={"question": "What is the cancellation rate by region?"})

    assert response.status_code == 200
    body = response.json()
    assert body["metric"] == "cancellation_rate"
    assert body["dimensions"] == ["region"]
    assert body["chart"]["type"] == "bar"
    assert len(body["rows"]) > 1


def test_ask_answers_a_grain_and_dimension_question_with_a_series_key() -> None:
    client = TestClient(app)

    response = client.post("/ask", json={"question": "What was monthly revenue by region?"})

    assert response.status_code == 200
    body = response.json()
    assert body["metric"] == "revenue"
    assert body["dimensions"] == ["region"]
    assert body["grain"] == "month"
    assert body["chart"]["type"] == "line"
    assert body["chart"]["series"] == "region"


def test_ask_resolves_basket_size_to_items_per_order_not_average_order_value() -> None:
    client = TestClient(app)

    response = client.post("/ask", json={"question": "What is our basket size?"})

    assert response.status_code == 200
    assert response.json()["metric"] == "items_per_order"


def test_ask_returns_400_for_an_unanswerable_question() -> None:
    client = TestClient(app)

    response = client.post("/ask", json={"question": "What is the meaning of life?"})

    assert response.status_code == 400
    assert "could not match a metric" in response.json()["detail"]


def test_ask_returns_400_for_an_empty_question() -> None:
    client = TestClient(app)

    response = client.post("/ask", json={"question": "   "})

    assert response.status_code == 400


def test_ask_rejects_a_malformed_request_body() -> None:
    client = TestClient(app)

    response = client.post("/ask", json={})

    assert response.status_code == 422


class _FailingProvider(Provider):
    """Simulates an unreachable/misbehaving Ollama server for an end-to-end 400 check."""

    name = "failing"

    def explain(self, *, question: str, metric: str, sql: str, result_summary: str) -> str:
        raise LLMError("Ollama request failed: connection refused")


def test_ask_returns_400_not_500_when_the_llm_provider_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Before this fix, an LLMError from the provider propagated past the /ask handler
    (which only caught AgentError) as an uncaught 500 instead of a clean 400 (issue #2)."""
    monkeypatch.setattr(api_main, "get_provider", lambda: _FailingProvider())
    client = TestClient(app)

    response = client.post("/ask", json={"question": "What was total revenue in 2017?"})

    assert response.status_code == 400
    assert "could not get an explanation" in response.json()["detail"]


def test_cors_allows_the_default_web_origin() -> None:
    """The web UI (web/components/AskPanel.tsx) calls the API cross-origin from the Next.js
    dev server; without CORSMiddleware the browser blocks every request (issue #1)."""
    client = TestClient(app)

    response = client.post(
        "/ask",
        json={"question": "What was total revenue in 2017?"},
        headers={"Origin": "http://localhost:3000"},
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"


def test_cors_rejects_an_origin_not_in_the_allowlist() -> None:
    client = TestClient(app)

    response = client.post(
        "/ask",
        json={"question": "What was total revenue in 2017?"},
        headers={"Origin": "http://evil.example.com"},
    )

    # The request still succeeds server-side; it is the browser that enforces CORS using the
    # (absent) allow-origin header, so we only assert the header is not echoed back.
    assert "access-control-allow-origin" not in response.headers


def test_cors_origin_allowlist_is_configurable_via_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """`WEB_ORIGINS` lets a real deployment point this at its own domain instead of
    the localhost default."""
    monkeypatch.setenv("WEB_ORIGINS", "https://app.example.com")
    try:
        reloaded = importlib.reload(api_main)
        assert reloaded.WEB_ORIGINS == ["https://app.example.com"]
    finally:
        monkeypatch.delenv("WEB_ORIGINS", raising=False)
        importlib.reload(api_main)  # restore the default for every later test in this module
