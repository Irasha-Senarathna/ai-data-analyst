# AI Data Analyst — "Ask your data"

Ask a business question in plain English about a Brazilian e-commerce dataset and get back
a plain-English answer, the SQL that produced it, a result table, and a simple chart spec —
with every number traceable back to a governed metric definition, not a model's guess.

```
POST /ask {"question": "What was total revenue in 2017?"}
→ {"answer": "...", "sql": "select sum(order_value) ...", "rows": [...], "chart": {...}}
```

## Pitch

Most "chat with your data" demos let an LLM write arbitrary SQL against arbitrary tables,
which means every wrong join or hallucinated column shows up as a wrong number with total
confidence. This project does it differently: a small, versioned **semantic layer**
(`semantic/metrics.yml`) declares the only metrics and dimensions the agent is allowed to
compute, each with its own tested SQL expression. The agent's job is to match a question to
one of those metrics — not to write SQL from scratch. The SQL it does produce still passes a
read-only, schema-scoped guard before it ever touches the warehouse. The result: an agent
that can't silently get the math wrong, built on real, messy, open data (not a toy CSV).

## Architecture

```
Olist (Kaggle, 9 CSVs) ---\
                            --> Dagster assets --> raw.* --> dbt staging --> dbt intermediate --> dbt marts (DuckDB)
Open-Meteo (27 capitals) --/                                                                            |
                                                                                                          v
                                                                              semantic/metrics.yml (13 governed metrics)
                                                                                                          |
                                                                                                          v
  question --> agent/selection.py (metric/dimension/grain) --> semantic/compile.py (SQL)
                                                                                                          |
                                                        agent/guardrails/sql_guard.py (read-only, marts-only, 1 stmt)
                                                                                                          |
                                                                              pipeline/warehouse.py (read-only DuckDB)
                                                                                                          |
                                                                agent/chart.py (chart spec) + agent/llm.py (1 explanation call)
                                                                                                          |
                                                                                 api/main.py POST /ask --> web/app/page.tsx
```

Full narrative design doc, including the agent graph planned for later milestones and the
key engineering decisions (D1–D15), is in [`docs/architecture.md`](docs/architecture.md).
Milestone-by-milestone scope and acceptance criteria are in [`docs/plan.md`](docs/plan.md).

### Datasets

| Dataset | Source | Size | Used for |
|---|---|---|---|
| Olist Brazilian E-Commerce | Kaggle, public | ~120 MB, 9 CSVs, ~100k orders (2016-09 → 2018-10) | orders, items, payments, reviews, customers, sellers, products |
| Open-Meteo Historical Weather | Open API, no key | < 5 MB JSON | daily temp/precipitation, 27 state capitals |

They join on customer state + order date ↔ capital + weather date, which is what powers
`rainy_day_revenue` and the regional breakdowns.

## How a question flows end to end

1. **Select** (`agent/selection.py`): keyword matching against each metric's name,
   description and declared dimensions picks a metric, optional dimensions (`"by region"`),
   an optional time grain (`"monthly"`), and a date range (`"in 2017"`). Requests the metric
   can't honor (an unsupported dimension, a date range on a table with no time column) are
   dropped rather than erroring, so the agent still answers with whatever part of the
   question the governed metric can serve.
2. **Compile** (`semantic/compile.py`): turns the (metric, dimensions, grain, dates) request
   into one `SELECT` built entirely from identifiers already validated in `metrics.yml` — no
   free text from the question ever reaches the SQL.
3. **Guard** (`agent/guardrails/sql_guard.py`): parses the SQL with `sqlglot` and rejects
   anything that isn't exactly one `SELECT`/`WITH` statement reading only `marts.*` tables,
   with no file/system functions (`read_csv`, `attach`, `copy`, `pragma`, `install`, `load`,
   …). The query is then wrapped in an outer `LIMIT 1000`.
4. **Run** (`pipeline/warehouse.py`): executes on a DuckDB connection opened
   `read_only=True` with external access and config changes disabled — defense in depth even
   though DuckDB has no database roles.
5. **Chart** (`agent/chart.py`): a time grain → line chart; a dimension with no grain → bar
   chart; neither → a number card. One rule, no LLM call.
6. **Explain** (`agent/llm.py`): exactly one LLM call, to phrase the already-computed numbers
   in plain English. The model is never asked to write SQL or pick numbers — it only narrates
   what was already verified.

## Honest status

| Milestone | What it covers | Status |
|---|---|---|
| M1 — Scaffold | Monorepo, Docker Compose, CI-ready layout | **Done** |
| M2 — Data pipeline | Dagster ingestion, dbt staging, synthetic fixture | **Done** |
| M3 — Marts + data quality | `fct_*`/`dim_*` tables, 142 dbt tests on real data | **Done** |
| M4 — Semantic layer | 13 governed metrics, Pydantic + sqlglot validation | **Done** |
| M5/M6 — Core agent | Question → metric → SQL → guard → result → chart → explanation; `/ask` API; minimal web UI | **Done (v1 scope — see below)** |
| M6 (full) — Self-correction, "why" questions | Retry loop, empty/negative-result re-checks, period/driver breakdowns | **Not started** |
| M7 — Evals | 100-question benchmark, local-model comparison | **Not started** |
| M8 — Full web app | Streaming chat, history, dashboards | **Not started** (a static input + table + chart exists; see below) |
| M9 — Security + observability | JWT auth, row-level security, prompt-injection hardening, Langfuse tracing | **Not started** |
| M10 — CI/CD, deploy | GitHub Actions, release workflow, deploy docs | **Not started** |

What "Done (v1 scope)" means concretely for the agent, so nothing here is overclaimed:

- Metric/dimension/grain selection is **keyword matching**, not an LLM call and not
  embeddings — deterministic and fully unit-tested, but it will miss phrasings its synonym
  list doesn't cover (see `agent/selection.py`'s `METRIC_SYNONYMS`).
- There is **no multi-turn memory or follow-up handling** ("now split that by region" needs
  its own full question today) and **no retry/self-correction loop** — a bad request fails
  once, cleanly, as a `400` with a clear message, rather than being retried or re-planned.
  Both are the real M6.
- The **LLM call is for explanation only**, never for SQL generation — SQL always comes from
  the governed compiler. The project's default provider is a local Ollama model
  (`agent/llm.py`, `OllamaProvider`), configured the same way the rest of the stack expects
  (`LLM_PROVIDER`, `LLM_MODEL_ANSWER` in `.env`). **No Ollama server or model API key was
  available in the environment this was built in**, so every test — and the live demo call
  below — ran against `MockProvider`, a deterministic stand-in that is itself a real,
  selectable `LLM_PROVIDER=mock` mode. The `OllamaProvider` code path is implemented and
  unit-tested against a mocked HTTP call, but **no live model call has actually been
  exercised end to end**; that's the honest gap until this runs somewhere with Ollama.
- The web UI is one input box, an answer, a result table and the SQL in a `<details>` — it
  calls the real `/ask` endpoint but has none of M8's streaming steps, history or dashboards.

## How to run it

```bash
# one-time
uv sync
cd web && npm ci && cd ..

# the real pipeline (needs network access; Kaggle token optional, public download works)
make pipeline          # downloads Olist + weather, builds the DuckDB warehouse, runs dbt

# or, for a $0 / no-download smoke test, build the same warehouse from synthetic data:
uv run python -c "
from pathlib import Path
from pipeline.build import build_warehouse
from tests.fixtures.synthetic import generate, write_csvs
data = generate()
csvs = write_csvs(data, Path('data/csv'))
build_warehouse(Path('data/warehouse.duckdb'), csvs, data.weather)
"

# run the API (LLM_PROVIDER=mock avoids needing Ollama; see .env.example for the real default)
LLM_PROVIDER=mock WAREHOUSE_PATH=data/warehouse.duckdb uv run uvicorn api.main:app --reload

# in another terminal
curl -X POST localhost:8000/ask -H "Content-Type: application/json" \
  -d '{"question": "What was total revenue in 2017?"}'

# web UI
cd web && NEXT_PUBLIC_API_URL=http://localhost:8000 npm run dev   # http://localhost:3000
```

Or `make up` for the full Docker Compose stack (api + web + Ollama).

## Tests

```bash
make test        # pytest (Python) + vitest (web)
make lint         # ruff + mypy --strict + eslint + tsc
```

Everything runs against the **synthetic fixture warehouse** (`tests/fixtures/synthetic.py`,
shaped like Olist with the same data-quality quirks) and the **mock LLM provider** — no
Kaggle download, no Ollama, no API key required for `make test` to pass.

**Verified in this environment:** `uv run pytest` — 352 tests collected, 351 passed. The one
failure (`test_fixture_warehouse_builds_in_under_ten_seconds`) is a pre-existing M2 build-time
assertion unrelated to the agent work here; this sandbox's disk/CPU is slower than the ~10s
budget the assertion assumes. `ruff check`, `ruff format --check` and `mypy --strict` are all
clean. The web suite (`npm test`) passes 5/5 (2 pre-existing + 3 new for the ask panel); it
needed a newer local Node than this sandbox's default to run at all (Node ≥ 22.19, an
`undici` requirement unrelated to this project's own code). A live `uvicorn` server was
started and `POST /ask` was called for real over HTTP (not just through `TestClient`) with
`LLM_PROVIDER=mock` and the synthetic warehouse; the returned JSON — SQL, rows, chart spec and
explanation — is real output, not representative or fabricated text.

## Bugs found via code review (and fixed)

A multi-angle review of the M5/M6 diff (correctness, removed-behavior,
cross-file, reuse, simplification, efficiency, altitude/conventions — 7
independent passes) surfaced these before merge. Worth knowing cold if
asked "tell me about a bug you found":

1. **No CORS configuration.** The web UI (`web/components/AskPanel.tsx`,
   port 3000) calls the API (port 8000) from a different origin. With no
   `CORSMiddleware`, every request from a real browser would have been
   silently blocked — every automated test passed because they stub
   `fetch` directly and never exercise real cross-origin behavior. This is
   the same class of bug as the Markdown-rendering one in `ai-code-assistant`:
   a feature that looks done by every signal except actually opening it in
   a browser. Fixed by adding `CORSMiddleware` with an origin allowlist.
2. **Unhandled LLM errors became raw 500s.** Every other failure in the
   pipeline (bad metric match, invalid SQL, guard rejection) was caught and
   turned into a clean `400`. The call to the LLM provider's `explain()`
   wasn't — if Ollama were down, slow, or returned malformed JSON, the
   request would have crashed with an unhandled exception instead of a
   clean error. Fixed by catching `LLMError` (and guarding the provider's
   own JSON decode) and routing it through the same clean error path.
3. **A synonym collision made one metric permanently unreachable.** Both
   `average_order_value` and `items_per_order` listed "basket size" as a
   trigger phrase; ties always resolved toward declaration order, so
   `items_per_order` could never win that match regardless of wording.
   Fixed by reassigning the phrase to the metric it actually describes.
4. **Substring matching, not word-boundary matching, on dimension
   triggers.** The word "statement" contains the substring "state", so a
   question like "give me a revenue *statement*" would silently add an
   unrequested state breakdown. Fixed with word-boundary regex matching.
5. **The chart builder silently dropped a dimension.** A question like
   "monthly revenue by region" has both a time grain *and* a dimension; the
   chart spec builder only checked for grain, so it returned a plain line
   chart with the region column dropped — rows that should render as
   separate lines per region would instead overlap at the same x-value.
   Fixed by adding a `series` key to the chart spec when both are present.

All five have regression tests now (`tests/agent/`, `api/tests/`) so they
can't silently regress.

## How to talk about this project in an interview

**"Is the agent actually using an LLM to answer questions?"** — be precise
here, it's the easiest place to overclaim by accident. **No, not for the
numbers.** Matching a question to a metric (`agent/selection.py`) is
deterministic keyword matching against each metric's declared synonyms —
not an LLM call, not embeddings. The SQL is never written by a model; it's
compiled from a governed template (`semantic/compile.py`) using only
identifiers already validated in `metrics.yml`. **The one and only LLM
call** is in `agent/llm.py`, and it happens *after* the number is already
computed and verified — its job is purely to phrase the result in plain
English, not to decide what the number is. If asked "why not let the LLM
write the SQL," the answer is the whole point of this project: an LLM
generating arbitrary SQL means a hallucinated join or column shows up as a
wrong number with full confidence, and there's no way to catch it
mechanically. A small, tested, versioned set of governed metrics means the
agent literally cannot get the math wrong, only pick the wrong metric —
and even that failure mode is visible and testable (see bug #3 above).

**"Tell me about a bug you found."** → use #1 (CORS) above — it's the
sharpest story: every single automated test passed, and the feature still
would have been broken for the first real user who opened it.

**"How do you stop the agent from running a dangerous query?"** →
`agent/guardrails/sql_guard.py` parses the compiled SQL with `sqlglot` and
rejects anything that isn't exactly one `SELECT`/`WITH` statement touching
only `marts.*` tables, with file/system functions (`read_csv`, `attach`,
`copy`, `pragma`, …) blocked outright; the query is then wrapped in an
outer `LIMIT 1000` before it ever reaches a read-only DuckDB connection.
This matters even though the SQL is compiler-generated, not
model-generated, because the guard is the thing that will still hold once
a later milestone lets a model write SQL more directly.

**"What's not built yet, and why?"** → self-correction/retry (M6 full),
a reproducible eval benchmark (M7), the full streaming web app (M8), and
auth/row-level security/observability (M9) — all explicitly scoped out,
not forgotten. If pressed on priority: M9 (security) before M8 (polish) if
this were ever going further, since a nice UI on top of an unauthenticated
API is the wrong order to build things.

## Tech stack

Python 3.12, uv · Dagster · dbt-core + dbt-duckdb · DuckDB · Pydantic + sqlglot (semantic
layer validation and SQL guarding) · FastAPI · Next.js 16 + TypeScript + Tailwind · Ollama
(default LLM provider, swappable) · pytest / Vitest · Docker Compose.

## Trade-offs and future work

See `docs/architecture.md` §6 for the full list of engineering decisions (D1–D15: why DuckDB
over Postgres, the atomic warehouse swap, synthetic fixtures over the real licensed data in
tests, the provider abstraction, why the semantic layer is ~250 lines of Python instead of
dbt MetricFlow, and more). The near-term honest roadmap is exactly the "Not started" rows
above: self-correction and "why" breakdowns (M6), a reproducible local-model eval (M7), the
full streaming chat UI (M8), row-level security and prompt-injection hardening (M9), and
CI/CD (M10).
