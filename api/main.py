"""FastAPI entry point."""

import os
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from agent.core import AgentError, answer_question
from agent.llm import get_provider
from pipeline.settings import PipelineSettings

app = FastAPI(title="AI Data Analyst API", version="0.1.0")

# The web app (web/components/AskPanel.tsx) calls this API directly from the browser in the
# M5/M6 scope (see that file's comment: M8 will proxy through Next's server instead), so the
# browser enforces CORS. `WEB_ORIGINS` is a comma-separated allowlist, read from the
# environment so prod can point this at a real domain; defaults to the Next.js dev server's
# origin so `make up`/local dev works out of the box without extra config.
_default_web_origins = "http://localhost:3000"
WEB_ORIGINS = [
    origin.strip()
    for origin in os.environ.get("WEB_ORIGINS", _default_web_origins).split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=WEB_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness check used by Docker Compose and CI."""
    return {"status": "ok"}


class AskRequest(BaseModel):
    question: str


class AskResponse(BaseModel):
    question: str
    answer: str
    metric: str
    dimensions: list[str]
    grain: str | None
    sql: str
    columns: list[str]
    rows: list[dict[str, Any]]
    chart: dict[str, Any]
    provider: str
    notes: list[str]


@app.post("/ask", response_model=AskResponse)
def ask(request: AskRequest) -> AskResponse:
    """Answer a plain-English business question with SQL, a result table and a chart spec.

    Settings (warehouse path, LLM provider) are read from the environment on every call
    (see `.env.example`), so tests can point `WAREHOUSE_PATH`/`LLM_PROVIDER` at a fixture
    warehouse and the mock provider without any code change.
    """
    settings = PipelineSettings.from_env()
    try:
        result = answer_question(
            request.question,
            warehouse_path=settings.warehouse_path,
            provider=get_provider(),
        )
    except AgentError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

    return AskResponse(
        question=result.question,
        answer=result.answer,
        metric=result.metric,
        dimensions=list(result.dimensions),
        grain=result.grain,
        sql=result.sql,
        columns=result.columns,
        rows=result.rows,
        chart=result.chart,
        provider=result.provider,
        notes=result.notes,
    )
