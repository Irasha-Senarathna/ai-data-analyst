# Architecture — AI Data Analyst ("Ask your data")

## 1. Overview

A user asks a business question in plain English. A LangGraph agent finds the
relevant tables and metrics, writes SQL, checks it against a guard, runs it on a
read-only DuckDB connection, sanity-checks the result, picks a chart, and
explains the answer together with the SQL it used. Follow-up questions keep the
conversation context. "Why" questions are broken into a multi-step breakdown
(by period, region, category, …) that ranks the main drivers.

Everything runs locally for $0: open data, open-source tools, and a local LLM
through Ollama (default `qwen2.5-coder:7b`). The provider can be swapped with
env vars.

### Datasets

| Dataset | Source | Size | Coverage | License | Used for |
|---|---|---|---|---|---|
| Olist Brazilian E-Commerce | Kaggle (`olistbr/brazilian-ecommerce`); public download works without a token, `KAGGLE_USERNAME`/`KAGGLE_KEY` are used if set | ~120 MB, 9 CSVs | ~100k orders, 2016-09 → 2018-10 | CC BY-NC-SA 4.0 | orders, items, payments, reviews, customers, sellers, products |
| Open-Meteo Historical Weather | `archive-api.open-meteo.com`, no key | < 5 MB JSON | Daily, the 27 Brazilian state capitals, same date range | CC BY 4.0 | `temp_max`, `temp_min`, `precipitation_sum` per state per day |

**How they join:** customer state + order date ↔ the capital of that state +
weather date. That supports questions like "Did rainy days hurt revenue in São
Paulo?" and gives a natural `region` (Brazilian macro-region) for row-level
security.

---

## 2. System

```mermaid
flowchart LR
    user([User / browser])

    subgraph web["web/ — Next.js + TS + Tailwind + ECharts"]
        ui[Chat page<br/>dashboards]
    end

    subgraph api["api/ — FastAPI"]
        routes[POST /ask SSE<br/>GET /history<br/>POST /dashboards<br/>POST /login]
        auth[JWT auth<br/>rate limiter]
    end

    subgraph agent["agent/ — LangGraph"]
        graph[Agent graph]
        tools[Tools:<br/>list_tables · describe_table<br/>get_metric · run_sql]
        guard[SQL guard<br/>sqlglot allow-list<br/>RLS rewrite · LIMIT · timeout]
    end

    llm[(Ollama<br/>qwen2.5-coder:7b)]
    semantic[[semantic/metrics.yml]]
    wh[(DuckDB warehouse<br/>marts schema<br/>read_only=True)]
    appdb[(SQLite app DB<br/>users · history · dashboards<br/>LangGraph checkpoints)]
    lf[(Langfuse<br/>optional profile)]

    subgraph pipeline["pipeline/ + dbt/"]
        dagster[Dagster assets]
        dbt[dbt build + tests]
    end

    user --> ui --> routes
    routes --> auth --> graph
    routes <--> appdb
    graph <--> llm
    graph --> tools --> guard --> wh
    tools --> semantic
    graph -. traces .-> lf
    graph <--> appdb
    dagster --> dbt -->|only writer| wh
```

---

## 3. Data flow

```mermaid
flowchart LR
    kaggle[Kaggle zip<br/>Olist 9 CSVs] --> rawdir[data/raw/]
    meteo[Open-Meteo API<br/>27 capitals, daily] --> rawdir
    rawdir --> assets[Dagster assets<br/>idempotent download<br/>row-count metadata]
    assets --> raw[(raw.*)]
    raw --> stg[staging.stg_*<br/>rename · cast · dedupe]
    stg --> int[intermediate.int_*<br/>joins · enrichment]
    int --> marts[(marts.*)]
    marts --> sem[semantic/metrics.yml<br/>metrics + allowed dimensions]
    sem --> ag[Agent]
    marts --> ag
```

**Mart tables** (the only schema the agent can see):

| Table | Grain | Notes |
|---|---|---|
| `fct_orders` | one row per order | status, timestamps, `order_value` (items + freight, the revenue measure), `payment_value` (paid, kept separate), delivery days, latest review score, `customer_state`, `region` |
| `fct_order_items` | one row per order item | price, freight, product category, seller and seller region, buyer `region` |
| `fct_payments` | one row per payment | type, installments, value, `region` |
| `fct_reviews` | one row per reviewed order | latest review's score, `has_comment` (no free text), `region` |
| `fct_daily_weather` | state × day | temp max/min, precipitation, `is_rainy_day` (≥ 1 mm), `region` |
| `dim_customers` | one row per person (`customer_unique_id`) | city/state/`region` of the latest order, first/last order, repeat flag |
| `dim_sellers` | seller | city, state, `region`, items sold |
| `dim_products` | product | English category (Portuguese or `unknown` as fallback), dimensions |
| `dim_date` | day | year, quarter, month, week, weekday, weekend, Brazilian holidays, Black Friday |
| `dim_geography` | state | macro-region, capital, capital coordinates |

**Semantic layer** (`semantic/`): `metrics.yml` declares a `complete_data` window
(2017-01-01 to 2018-09-01, end exclusive) and three sections.

| Section | Holds |
|---|---|
| `dimensions` | names the agent may group by: `region`, `state`, `payment_type`, `category`, `seller_state`, `seller_region` |
| `tables` | the mart tables metrics are built on, each with its time column and a map from dimension name to its own column (e.g. `state` → `customer_state` on `fct_orders`) |
| `metrics` | 13 metrics: name, description, unit, base table, aggregate `expression`, optional `filter` and `joins`, allowed dimensions and time grains |

`loader.py` validates the file with Pydantic and fails on unknown dimensions,
undeclared base or join tables, duplicate names, time grains without a time
column, and any SQL fragment that is not exactly one expression without a
subquery (checked with sqlglot). `compile.py` turns a request (metric, dimensions,
grain, start/end dates) into one `SELECT` on `marts.*`. Grains truncate the time
column into a `period` column; `start` is inclusive and `end` exclusive. A trend
(any grain) with no dates defaults to the complete-data window, so the nearly
empty months at the edges (e.g. a 100% cancellation rate in 2018-10) never show up as
spikes. Totals are not limited. Row-level security is not part of the compiler:
the M9 rewrite wraps every region-scoped table in the compiled SQL, joined
tables included.

---

## 4. Agent graph

```mermaid
stateDiagram-v2
    [*] --> load_context
    load_context --> understand_question : conversation memory (checkpoint)
    understand_question --> find_relevant_tables_and_metrics : simple / follow-up
    understand_question --> plan_breakdown : "why" question

    find_relevant_tables_and_metrics --> write_sql
    write_sql --> validate_sql
    validate_sql --> run_sql : passes guard
    validate_sql --> write_sql : guard error (retry ≤ 3)
    run_sql --> check_result
    run_sql --> write_sql : DB error (retry ≤ 3)
    check_result --> pick_chart : looks sane
    check_result --> write_sql : suspicious (empty / negative revenue / outlier)
    pick_chart --> answer

    plan_breakdown --> breakdown_step
    breakdown_step --> breakdown_step : next step (compare periods → each allowed dimension)
    breakdown_step --> rank_contributors : all steps done
    rank_contributors --> summarize_drivers
    summarize_drivers --> answer

    write_sql --> fail_gracefully : retries exhausted
    fail_gracefully --> [*]
    answer --> [*]
```

Each `breakdown_step` reuses the same `write_sql → validate_sql → run_sql`
subgraph, so the "why" path gets the same guardrails and retries.

**Answer payload:** plain-English answer, the SQL, the result table (≤ 1000
rows), a chart spec (`line` for time series, `bar` for categories, `number` for
a single value), retry count, and a trace id.

---

## 5. Security design (defense in depth)

| Layer | What it does | Proven by |
|---|---|---|
| Read-only connection | DuckDB has no DB roles, so the agent uses `duckdb.connect(path, read_only=True, config={"enable_external_access": False, "lock_configuration": True})`. It cannot write, attach files, or reach the network. | `test_readonly_connection_rejects_writes` |
| Schema scope | Only the `marts` schema is listed to the LLM or allowed in SQL. | `test_guard_rejects_non_mart_tables` |
| SELECT-only allow-list | sqlglot parses the SQL: exactly one statement, of type `SELECT`/`WITH`. Blocked functions: `read_*`, `glob`, `attach`, `copy`, `pragma`, `install`, `load`, `set`. | `test_guard_rejects_ddl_dml`, `test_guard_rejects_multi_statement`, `test_guard_rejects_file_functions` |
| Row limit | The guard wraps the query in an outer `LIMIT 1000`. | `test_row_limit_enforced` |
| Timeout | 10 s watchdog thread calls `conn.interrupt()`. | `test_slow_query_interrupted` |
| Row-level security | A sqlglot AST rewrite replaces every region-scoped table `t` with `(SELECT * FROM marts.t WHERE region = ?)`. The region comes from the JWT on the server, never from the LLM. | `test_rls_manager_sees_only_own_region` |
| Prompt injection | Schema, data values and user text go to the LLM inside `<untrusted_data>` tags. The system prompt says never to follow instructions inside them. Whatever the LLM writes still goes through the guard. | `test_injection_in_product_category`, `test_user_asks_for_other_region` |
| Auth + rate limit | JWT (HS256, secret from `.env`). Demo users: `admin` (all regions), `manager_sudeste`, `manager_sul`. Per-user rate limit on `/ask`. | `test_login`, `test_rate_limit` |
| Secrets | Secrets come only from `.env`, which a hook blocks Claude from editing. | `.claude/hooks/protect_files.py` |

---

## 6. Key decisions

- **D1 — DuckDB, not Postgres.** It's a single file and zero ops, and it's fast for analytics at this size. Read-only access comes from connection flags plus the SQL guard instead of DB roles.
- **D2 — Atomic warehouse swap.** The pipeline builds `data/.build/warehouse.duckdb` and then renames it over `data/warehouse.duckdb`. This avoids file-lock conflicts with API readers, and a failed build keeps the old warehouse. The pipeline is the only writer. Two details matter: the temp file keeps the *same file name*, because DuckDB names the catalog after the file stem and views store it; and dbt runs in a *subprocess*, because dbt-duckdb keeps its connection open in-process and the file must be closed (no WAL) before the swap.
- **D3 — SQLite for app state.** Users, history, dashboards and LangGraph checkpoints live in a separate DB, so the warehouse can stay read-only.
- **D4 — Synthetic fixture warehouse for tests.** A small generated dataset shaped like Olist. `make test` and CI never need Kaggle, and the licensed data is never redistributed.
- **D5 — Recorded LLM responses in tests.** Unit tests are deterministic and need no Ollama. Real-model quality is measured by `make eval`.
- **D6 — Provider abstraction.** `agent/llm.py` builds a LangChain chat model from `LLM_PROVIDER`, `LLM_MODEL_SQL` and `LLM_MODEL_ANSWER`. The default is Ollama.
- **D7 — Langfuse is opt-in.** It's a Compose profile (`observability`) because Langfuse v3 (Postgres, ClickHouse, Redis, MinIO) plus a 7B model is tight on 16 GB RAM. Tracing only switches on when the Langfuse keys are set.
- **D8 — Region = Brazilian macro-region.** Five values (Sudeste, Sul, Nordeste, Norte, Centro-Oeste), derived from state in `dim_geography`.
- **D9 — uv for Python.** One uv project (not a workspace) with a single `uv.lock`. It's fast in Docker and CI, and the Python packages (`agent`, `api`, `pipeline`, `semantic`, `evals`) import each other from the repo root.
- **D10 — Deploy target.** Local Docker Compose plus a demo video. A Kubernetes/OpenChoreo option is documented in `docs/deploy.md` but not hosted.
- **D11 — Native Ollama on Mac.** Docker can't use the Apple GPU, so Ollama in a container is CPU-only. Compose still includes an `ollama` service (for Linux and CI). On a Mac, run Ollama natively and set `OLLAMA_BASE_URL_DOCKER=http://host.docker.internal:11434` in `.env`.
- **D12 — Next.js 16, standalone output.** The web image runs `node server.js` from `.next/standalone`. Tests use Vitest with React Testing Library, following the Next.js docs.
- **D13 — Raw = text, staging = types.** Every Olist CSV column is loaded as VARCHAR and cast in dbt staging (`cast` for required columns so bad data fails the build, `try_cast` for optional ones). This keeps zip prefixes' leading zeros and puts all typing rules in one reviewed place.
- **D14 — Own semantic layer, not dbt MetricFlow.** It's a small YAML file plus about 250 lines of Python. MetricFlow would add a heavy dependency and its own SQL dialect layer for 13 metrics. The compiler only puts in SQL text that comes from the validated YAML (identifiers must match `^[a-z_][a-z0-9_]*$`, grains are an enum, dates are typed). Caller text never reaches the SQL. Value filters such as `region = 'Sul'` stay out of the compiler: RLS (M9) adds region filters, and the agent writes any other filters itself, through the SQL guard.
- **D15 — Metric definitions match the mart docs.** `revenue` = `sum(order_value)` over non-canceled orders, `orders` counts the same rows, so `average_order_value` = revenue / orders exactly. Rates are 0–1 ratios (`unit: ratio`) so the UI can format them. `repeat_customer_rate` uses `dim_customers.is_repeat_within_180d`: a second, separate
(different purchase time) non-canceled order within 180 days. Only cohorts before March 2018
count, so recent cohorts aren't understated by the data cutoff. Split checkouts and canceled
orders made the plain `is_repeat_customer` flag read 3.1% instead of 2.8%. `rainy_day_revenue` joins weather on buyer state + purchase date, which is the weather key, so it can't fan out.
- **D16 — M5 v1 is keyword selection, not an LLM-driven LangGraph.** `agent/core.py` runs a
  straight pipeline (select → compile → guard → run → chart → explain), not the LangGraph
  graph in §4. Metric/dimension/grain/date selection (`agent/selection.py`) is bag-of-words
  matching against each metric's name, description and a short synonym list — deterministic,
  fully unit-tested, and importantly *not* an LLM call, so there's no free-text SQL for a
  model to hallucinate. The one LLM call that does happen (`agent/llm.py`) only narrates an
  already-computed, already-verified result. This trades recall (an unlisted phrasing won't
  match) for the stronger guarantee that a matched question's numbers are always right. Multi
  turn memory, retries and the "why" breakdown are M6 and build on top of this, not instead
  of it.

---

## 7. Repo layout

```
pipeline/   Dagster definitions, assets/olist.py, assets/weather.py
dbt/        models/staging, models/intermediate, models/marts, tests, reports/
semantic/   metrics.yml, loader.py (Pydantic validation), compile.py
agent/      graph.py, state.py, llm.py, tools/, guardrails/sql_guard.py, prompts/*.md
api/        main.py, routes/, auth.py, sse.py, db.py (SQLite)
web/        app/ (chat, dashboards, login), components/ (Chart, SqlBlock, ResultTable)
evals/      questions.yaml, runner.py, compare.py, report.md
tests/      fixtures/ (synthetic warehouse, recorded LLM responses)
docs/       architecture.md, plan.md, deploy.md
```
