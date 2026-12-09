"""POST /ask, against the synthetic fixture warehouse and the mock LLM provider.

No test here needs Ollama or Kaggle: `LLM_PROVIDER=mock` and `WAREHOUSE_PATH` pointing at
the fixture warehouse are set per test via monkeypatch, exactly as a real deployment would
set them through `.env` (docs/architecture.md, D4/D5).
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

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
