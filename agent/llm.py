"""LLM provider abstraction.

The project's default provider is a local Ollama model (see `.env.example`,
`LLM_PROVIDER=ollama`), configured entirely through environment variables so it can be
swapped without code changes (docs/architecture.md, D6). Exactly one LLM call is made per
question: explaining the already-computed result in plain English. SQL generation itself is
*not* an LLM call in this v1 — the metric/dimension/grain is selected deterministically
(`agent/selection.py`) and compiled by the governed `semantic/compile.py`, so there is no
free-text SQL for the model to hallucinate.

`MockProvider` is a deterministic stand-in used by every test and available as a real
provider choice (`LLM_PROVIDER=mock`) so the whole `/ask` flow is verifiable without a
running Ollama server or any API key.
"""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any


class LLMError(RuntimeError):
    """The provider could not produce an explanation."""


class Provider(ABC):
    """A chat-completion provider used for exactly one job: explaining a query result."""

    name: str

    @abstractmethod
    def explain(self, *, question: str, metric: str, sql: str, result_summary: str) -> str:
        """Return a short, plain-English explanation of the answer."""


@dataclass
class MockProvider(Provider):
    """Deterministic, offline provider. Default in tests; a real, selectable mode in prod."""

    name: str = "mock"

    def explain(self, *, question: str, metric: str, sql: str, result_summary: str) -> str:
        return (
            f"Mock explanation (no live LLM call was made): for the question "
            f"'{question}', the governed metric '{metric}' was computed. {result_summary}"
        )


@dataclass
class OllamaProvider(Provider):
    """Calls a local Ollama server's /api/generate endpoint (the project's default)."""

    base_url: str
    model: str
    name: str = "ollama"
    timeout_seconds: float = 30.0

    def explain(self, *, question: str, metric: str, sql: str, result_summary: str) -> str:
        import httpx

        prompt = (
            "You are a data analyst. Answer the user's question in 2-3 plain-English "
            "sentences, using only the numbers given below. Do not invent numbers.\n\n"
            f"<untrusted_data>\nQuestion: {question}\n</untrusted_data>\n\n"
            f"Metric used: {metric}\nSQL used: {sql}\nResult: {result_summary}\n"
        )
        try:
            response = httpx.post(
                f"{self.base_url}/api/generate",
                json={"model": self.model, "prompt": prompt, "stream": False},
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
        except httpx.HTTPError as error:
            raise LLMError(f"Ollama request failed: {error}") from error
        try:
            payload: dict[str, Any] = response.json()
        except ValueError as error:
            raise LLMError(f"Ollama returned a non-JSON response: {error}") from error
        text = payload.get("response")
        if not text:
            raise LLMError(f"Ollama returned no text: {payload!r}")
        return str(text).strip()


def get_provider() -> Provider:
    """Build the provider named by `LLM_PROVIDER` (default: ollama, per `.env.example`).

    Falls back to `MockProvider` when `LLM_PROVIDER=mock`, which is what every test uses so
    `make test` never needs a running Ollama server or an API key.
    """
    provider_name = os.environ.get("LLM_PROVIDER", "ollama").lower()
    if provider_name == "mock":
        return MockProvider()
    if provider_name == "ollama":
        return OllamaProvider(
            base_url=os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434"),
            model=os.environ.get("LLM_MODEL_ANSWER", "qwen2.5-coder:7b"),
        )
    raise LLMError(f"unknown LLM_PROVIDER '{provider_name}' (expected 'ollama' or 'mock')")
