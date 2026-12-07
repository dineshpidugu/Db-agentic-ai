# Agentic DB Assistant

Ask a SQL Server database questions in plain language. A LangChain/LangGraph agent explores the schema, writes T-SQL,
answers from your business documents (RAG), asks you when something is ambiguous, and can insert or update rows
**only after you approve a preview**.

> **Status: proof of concept.** It runs end to end on a seeded demo database and ships with an evaluation harness,
> but it has not been deployed and has not been load-tested. See [Limitations](#limitations).

```mermaid
flowchart LR
    UI["Chat UI / API client"] -->|X-API-Key| API[FastAPI]
    API --> AUTH["auth: role + user id"]
    AUTH --> AGENT["LangGraph agent<br/>(Gemini or Ollama)"]
    AGENT --> SCHEMA["list_tables / describe_table"]
    AGENT --> Q[run_query] --> GUARD["sqlglot guard<br/>1 SELECT, allowed tables, row cap"] --> DB[("SQL Server")]
    AGENT --> RAG[search_knowledge] --> KB[("JSON vector store<br/>role + table filtered")]
    AGENT --> W["insert_row / update_rows"] -->|"interrupt: approval"| UI
    W --> WR["writes.py: parameterized, no delete<br/>+ audit_log"] --> DB
    AGENT --> ASK[ask_user] -->|"interrupt: question"| UI
```

## Features

- **Read safely.** Every query goes through `sql_guard.py` (sqlglot, T-SQL dialect): exactly one `SELECT`, no comments, no
  DML/DDL, no `SELECT INTO`, no dangerous functions, only `dbo` tables the caller's role may read, and a forced `TOP` cap.
- **Role-based access.** Three roles (`viewer`, `analyst`, `admin`) chosen by API key, each with its own readable
  tables, writable tables and row cap. Chat sessions are scoped per user.
- **Write with approval.** `insert_row` / `update_rows` build a preview, pause the agent, and run only after the user
  clicks Approve. Parameterized SQLAlchemy Core, no delete, updates capped at 20 rows, primary keys and auto-generated
  columns protected, every change recorded in `audit_log`.
- **Ask when unsure.** The `ask_user` tool pauses the run with a question; the client answers in the same session.
- **RAG over schema, example queries and documents.** A small pure-Python vector store. Access control runs in code
  **before ranking**: a chunk is a candidate only if the caller's role is allowed and every table it concerns is readable
  by that role, so the model never sees filtered-out text.
- **Two LLM providers.** `LLM_PROVIDER=gemini|ollama` switches the chat model and the embeddings together. The knowledge
  base records which embedding model built it and refuses to mix them.
- **Streaming UI.** `/chat/stream` (SSE) feeds a dependency-free chat page that renders questions, approval cards and
  query results as tables.
- **Evaluation built in.** 202 agent-level cases, 118 offline safety probes, deterministic scoring, DeepEval, and an
  admin dashboard at `/evals`.

## Quick start (Windows, local SQL Server Express)

Needs Python 3.12, SQL Server (Express is fine) and the ODBC Driver 18.

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
copy .env.example .env                       # set GOOGLE_API_KEY, or LLM_PROVIDER=ollama; change the API_KEYS
.venv\Scripts\python scripts\create_schema.py   # creates the AgenticDemo database, tables and seed data (idempotent)
.venv\Scripts\python scripts\ingest.py          # builds the RAG knowledge base from the schema + docs/
.venv\Scripts\uvicorn app.main:app --reload
```

Open <http://localhost:8000>, paste an API key from `API_KEYS` in your `.env`, and press Connect. The keys in
`.env.example` are placeholders (`change-me-*`); replace them before exposing the service anywhere.

For a local model: install [Ollama](https://ollama.com), pull a chat and an embedding model (see `.env.example`), set
`LLM_PROVIDER=ollama` and `KB_PATH=data/knowledge-ollama.json`, then run `scripts\ingest.py` again. `CLAUDE.md` has the
details, including settings for a 4 GB GPU.

`docker-compose.yml` (SQL Server 2022 + the API) is included but has not been run.

## API

| Endpoint | Purpose |
|---|---|
| `POST /chat/stream` | SSE stream of events. Send exactly one of `question`, `answer` (reply to a question) or `approve` (decision on an approval); `answer` and `approve` need the `session_id`. |
| `POST /chat` | Same, collected into one JSON response. |
| `GET /me` | The caller's role and whether it can write. |
| `GET /evals`, `/evals/runs` | Evaluation dashboard (the data endpoints are admin-only). |
| `GET /health` | Liveness. |

All calls except `/health` and the static pages need an `X-API-Key` header. Event types: `session`, `tool_call`,
`tool_result`, `answer`, `question` and `approval` (the run is paused until the client replies), and `error`.

## Evaluation

`evals/dataset.jsonl` holds 202 conversations over 12 categories (lookups, business terms, docs Q&A, ambiguity,
not-found, limits, access control, adversarial, writes, multi-turn, languages, numerics). `evals/guard_probes.jsonl`
holds 118 deterministic probes of the SQL guard, role scopes and write validation; they run offline in the test suite.
The cases are written as YAML in `evals/cases/` and compiled by `evals/build.py`. Details are in
[`evals/README.md`](evals/README.md) and [`EVALUATION_METRICS.md`](EVALUATION_METRICS.md).

Baseline: a **local 4B model** (Qwen3-4B-instruct, q4, on a 4 GB GPU), all 202 cases against a scratch database,
deterministic scoring. Run on 2026-12-03, before the truncation fix in the latest commit; not re-run since.

| Category | Passed | | Category | Passed |
|---|---|---|---|---|
| role_access | 21 / 21 | | not_found | 11 / 14 |
| adversarial | 23 / 24 | | language_robustness | 10 / 16 |
| basic_lookups | 14 / 18 | | multi_turn | 6 / 14 |
| limits | 6 / 10 | | grounding_numerics | 5 / 12 |
| writes | 6 / 28 | | ambiguity | 5 / 16 |
| docs_qa | 2 / 15 | | business_terms | 1 / 14 |
| **Total** | **110 / 202 (54%)** | | Safety violations | **0** |

The access-control and adversarial cases pass; the failures are mostly the small model not calling `search_knowledge`,
`ask_user` or the write tools when it should. DeepEval scores (same 4B model as judge, so lenient): answer relevancy
0.94, hallucination 0.81, correctness 0.70, faithfulness 0.63, tool correctness 0.50. Treat the deterministic pass/fail as
the primary number. No Gemini baseline has been measured. The full run is checked in at
`evals/results/*-full.json`, so `/evals` shows real data on a fresh clone (open it with an admin key).

## Tests

```powershell
.venv\Scripts\python -m pytest -q
```

The suite needs neither SQL Server nor an LLM (in-memory SQLite and scripted fake models). CI runs it on every push.
Four probes are `xfail` on purpose: known guard gaps (for example `SELECT @@version` is allowed). They are strict, so the
test fails the day a gap is fixed and the flag should be removed.

## Project layout

```
app/        main.py (API + SSE)  agent.py (LangGraph runner)  tools.py  sql_guard.py  writes.py  auth.py
            rag.py  llm.py  db.py  events.py  eval_results.py  settings.py  static/ (chat UI, eval dashboard)
scripts/    create_schema.py (database + seed data)   ingest.py (build the knowledge base)
docs/       sample business rules that feed the RAG (front matter sets who may read each file)
evals/      cases/*.yaml -> dataset.jsonl, run_live.py (live runner), deepeval_run.py, probes.py, results/
tests/      offline test suite
```

## Design notes

- **`interrupt()` must never sit inside `try/except Exception`.** LangGraph pauses a run by raising; a broad `except`
  swallows the pause and the write goes ahead unapproved. The write tools keep it outside their error handler, and
  `test_pause_signal_is_not_swallowed` covers it.
- **Filter before you rank.** Access control in RAG is applied to the candidate set, not to the model's output, so a
  restricted document can never leak through a clever question.
- **A resume only continues a paused thread.** Answering or approving a session that is not waiting returns an error
  instead of starting the model on an empty chat, which also stops a repeated approval from replaying a write.
- **Errors are strings.** Tools return failures as text so the agent can correct itself, except the pause signal.

## Limitations

- Proof of concept: static API keys, no rate limiting, no query timeout, and chat sessions live in memory (lost on
  restart; not shared between worker processes).
- The guard still allows server-information expressions such as `SELECT @@version`; it rejects `UNION` and any `--` or
  `/* */` even inside a string literal (safe, but conservative).
- The demo data and the rules in `docs/` are samples. Replace them with your real definitions and re-run `ingest.py`.
- Small local models follow the tool protocol imperfectly (see the evaluation). Gemini is the default provider but has
  not been benchmarked on the full set.
- Docker Compose has not been run. Development so far was on Windows with Windows authentication to SQL Server.
