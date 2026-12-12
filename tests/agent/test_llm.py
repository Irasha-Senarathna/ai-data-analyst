"""Provider factory and the deterministic mock provider.

No test here makes a network call: `MockProvider` is exercised directly, and
`OllamaProvider.explain` is checked only against a monkeypatched `httpx.post` so the whole
suite runs with no Ollama server and no API key (see docs/architecture.md, D5).
"""

from typing import Any

import pytest

from agent.llm import LLMError, MockProvider, OllamaProvider, get_provider


def test_mock_provider_is_deterministic_and_grounded_in_the_result() -> None:
    provider = MockProvider()

    answer = provider.explain(
        question="What was revenue in 2017?",
        metric="revenue",
        sql="select sum(order_value) as revenue from marts.fct_orders",
        result_summary="revenue is 154471.36.",
    )

    assert "154471.36" in answer
    assert "revenue" in answer
    assert "no live LLM call was made" in answer
    assert answer == provider.explain(
        question="What was revenue in 2017?",
        metric="revenue",
        sql="select sum(order_value) as revenue from marts.fct_orders",
        result_summary="revenue is 154471.36.",
    )


def test_get_provider_defaults_to_ollama(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LLM_PROVIDER", raising=False)

    provider = get_provider()

    assert isinstance(provider, OllamaProvider)
    assert provider.name == "ollama"


def test_get_provider_returns_mock_when_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "mock")

    assert isinstance(get_provider(), MockProvider)


def test_get_provider_rejects_an_unknown_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "openai")

    with pytest.raises(LLMError, match="unknown LLM_PROVIDER"):
        get_provider()


def test_ollama_provider_calls_the_configured_base_url(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []

    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {"response": "Revenue was 154471.36 BRL."}

    def fake_post(url: str, json: dict[str, Any], timeout: float) -> FakeResponse:
        calls.append({"url": url, "json": json, "timeout": timeout})
        return FakeResponse()

    monkeypatch.setattr("httpx.post", fake_post)
    provider = OllamaProvider(base_url="http://localhost:11434", model="qwen2.5-coder:7b")

    answer = provider.explain(
        question="What was revenue?", metric="revenue", sql="select 1", result_summary="x"
    )

    assert answer == "Revenue was 154471.36 BRL."
    assert calls[0]["url"] == "http://localhost:11434/api/generate"
    assert calls[0]["json"]["model"] == "qwen2.5-coder:7b"


def test_ollama_provider_raises_llm_error_when_the_response_has_no_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {}

    monkeypatch.setattr("httpx.post", lambda *a, **k: FakeResponse())
    provider = OllamaProvider(base_url="http://localhost:11434", model="qwen2.5-coder:7b")

    with pytest.raises(LLMError, match="no text"):
        provider.explain(question="q", metric="revenue", sql="select 1", result_summary="x")


def test_ollama_provider_raises_llm_error_on_a_malformed_non_json_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A malformed/non-JSON body from Ollama must raise LLMError, not an uncaught
    exception, so callers always get the same clean error (issue #2)."""

    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            raise ValueError("Expecting value: line 1 column 1 (char 0)")

    monkeypatch.setattr("httpx.post", lambda *a, **k: FakeResponse())
    provider = OllamaProvider(base_url="http://localhost:11434", model="qwen2.5-coder:7b")

    with pytest.raises(LLMError, match="non-JSON"):
        provider.explain(question="q", metric="revenue", sql="select 1", result_summary="x")
