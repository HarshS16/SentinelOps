# SentinelOps

AI-powered production incident investigation platform (see `SRD.md`). Multi-agent
root-cause analysis over logs, metrics, deployments and traces, with human-in-the-loop
remediation approval.

## Layout

```
backend/            FastAPI backend + agent orchestration
  app/
    agents/         CrewAI agent defs, tools, telemetry source, deterministic analysis
    routers/        REST API (incidents, investigations, remediations, webhooks, health)
    services/       Investigation orchestrator + audit log
    models.py       SQLAlchemy models (SRD section 10)
    schemas.py      Pydantic contracts
docker-compose.yml  PostgreSQL + Redis
tests/              API/integration tests
```

## Quick start

Requires **Python 3.12** (CrewAI does not yet support 3.13+).

```bash
# 1. Infra (optional — SQLite works out of the box for dev)
docker compose up -d

# 2. Backend (Python 3.12 venv)
cd backend
uv venv --python 3.12 .venv        # or: py -3.12 -m venv .venv
uv pip install --python .venv/Scripts/python.exe -r requirements.txt
cp ../.env.example ../.env         # LLM_PROVIDER=mock works without keys
.venv/Scripts/python.exe -m uvicorn app.main:app --reload --port 8000
# Windows PowerShell: .venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

API docs: http://localhost:8000/docs

## Try an investigation

```bash
# create an incident
curl -X POST localhost:8000/api/v1/incidents \
  -H 'content-type: application/json' \
  -d '{"title":"Checkout 500s","severity":"high","affected_service":"order-service","error_category":"payment_timeout"}'

# start investigation
curl -X POST localhost:8000/api/v1/incidents/<id>/investigations

# poll
curl localhost:8000/api/v1/investigations/<investigation_id>
curl localhost:8000/api/v1/investigations/<investigation_id>/evidence
```

## LLM providers

`LLM_PROVIDER=mock` (default) runs a deterministic rule-based analysis path so the
full pipeline works without API keys.

With `LLM_PROVIDER=openai` + `OPENAI_API_KEY` (or `anthropic`), each investigation
stage runs a real CrewAI agent (`app/agents/llm_investigator.py`):

- **Domain agents** (log_investigator, deployment_analyst, infrastructure_analyst)
  each analyze their evidence slice → structured `AgentFinding`.
- **root_cause_analyst** → structured `RCAOutput` (ranked hypotheses, calibrated
  confidence, missing evidence).
- **remediation_agent** → structured `RemediationDraft` (risk, verification,
  rollback).

Every LLM stage falls back to the deterministic analyzer on failure, and all
evidence is wrapped in untrusted-data markers (prompt-injection guard).

### Dashboard (Phase 7)

`frontend/` is a React + TypeScript (Vite) dashboard:

```bash
cd frontend && npm install && npm run dev   # http://localhost:5173
```

- **Incidents**: filterable/paginated list, create-incident form.
- **Incident detail**: investigation list, live polling while running,
  timeline / evidence / hypotheses / remediation / similar-incidents tabs,
  and human approve/reject on remediation proposals.
- Vite proxies `/api` and `/health` to the backend on :8000.

### CrewAI Flow orchestration (Phase 5)

`app/agents/investigation_flow.py` implements `SentinelOpsFlow` — a real
CrewAI Flow (`@start`/`@listen`/`@router`) that runs when `crewai` is
installed:

```
intake -> collect_findings   (3 domain agents in parallel via ThreadPoolExecutor)
       -> analyze_root_causes (bounded extra-evidence cycles, FR-08)
       -> route -> propose_remediation
```

- Agent executions are recorded through a per-call DB session (`tracked`), so
  parallel agents don't share a SQLAlchemy session.
- Extra cycles re-collect live evidence (counter deltas surface new activity),
  dedupe it, persist new `Evidence` rows, and re-run domain analysis — capped
  by `MAX_INVESTIGATION_CYCLES`.
- Without `crewai`, the service falls back to the inline deterministic
  pipeline with identical persistence semantics.

### Evaluation benchmark (Phase 8)

`backend/eval/` contains a labeled dataset of **60 scenarios** (8 fault
categories × canonical/alias/keyword-fallback variants + unclassified
incidents) and a runner that scores the deterministic analysis pipeline:

```bash
cd backend && python eval/runner.py   # writes eval/results/latest.json
```

Metrics: top-1/top-3 cause accuracy, unclassified-incident calibration,
remediation coverage. `tests/test_eval.py` gates CI at ≥90% top-1 accuracy.
The benchmark already caught a real bug (case-sensitive rule patterns never
matching `AttributeError`/`HTTP 500 spike` evidence) — fixed in
`analysis._score_rule`.

### Database migrations (Alembic)

```bash
cd backend
alembic upgrade head     # apply migrations (DATABASE_URL driven)
alembic revision --autogenerate -m "describe change"
alembic downgrade base
alembic stamp head       # adopt an existing DB created via create_all
```

`alembic/env.py` reads `DATABASE_URL` from settings. Fresh databases should
run `alembic upgrade head` instead of relying on `create_all` at startup.

### Semantic memory / pgvector

`incident_embeddings` stores one embedding per incident. `VectorType`
(`app/models.py`) maps to a real pgvector `vector(1536)` column on Postgres
(`CREATE EXTENSION vector` runs in the initial migration; compose uses the
`pgvector/pgvector:pg16` image) and to JSON + Python-side cosine similarity
on SQLite — identical API either way.

- Provider: `EMBEDDING_PROVIDER=mock` (default, deterministic hashing, no key)
  or `openai` (`EMBEDDING_MODEL`, `OPENAI_EMBEDDING_API_KEY` or reuse
  `OPENAI_API_KEY`).
- Investigations embed the incident on completion; backfill existing rows
  with `python -m app.services.embeddings`.
- `find_similar_incidents` blends rule-based scoring with cosine similarity
  (bounded +3 boost), still gated on completed investigations.

### LLM observability (optional)

Set `LANGFUSE_PUBLIC_KEY`/`LANGFUSE_SECRET_KEY` (+ `pip install langfuse`) to
trace every Crew stage as a Langfuse span (`app/agents/observability.py`).
No-op otherwise.

### Investigation memory (FR-13)

`app/services/memory.py` scores past incidents by affected service, error
category and keyword overlap. Matches with a completed investigation are
strong context; the rest are weak context only. Similar incidents are:

- injected into the RCA stage as `similar_historical_incidents` (supporting
  context, explicitly not proof — SRD 2.3),
- exposed via `GET /api/v1/incidents/{id}/similar` for the dashboard.

## ShopFlow test environment (Phase 2)

Controlled e-commerce microservices used to generate real incidents:

| Service | Port | Role |
|---|---|---|
| api-gateway | 8001 | Request routing, caching, checkout entrypoint |
| order-service | 8002 | Order orchestration (inventory + payment) |
| payment-service | 8003 | Payment charging (simulated processor) |
| inventory-service | 8004 | Stock reservation |

Run locally (from repo root, one per terminal):

```bash
cd shopflow
PYTHONPATH=. uvicorn services.gateway.main:app --port 8001
PYTHONPATH=. uvicorn services.order.main:app  --port 8002
PYTHONPATH=. uvicorn services.payment.main:app --port 8003
PYTHONPATH=. uvicorn services.inventory.main:app --port 8004
```

Or with Docker: `docker compose -f shopflow/docker-compose.yml up --build`

### Fault injection (FI-01..FI-08)

```bash
python scripts/inject_fault.py FI-08 enable --service inventory-service
python scripts/inject_fault.py list --service api-gateway
python scripts/inject_fault.py clear --service order-service
```

| ID | Scenario | Effect |
|---|---|---|
| FI-01 | slow_db_query | order-service sleeps 4s on order creation |
| FI-02 | db_connection_exhaustion | order-service returns 503 pool-exhausted |
| FI-03 | payment_timeout | payment-service hangs 10s per charge |
| FI-04 | redis_unavailable | gateway cache raises ConnectionError, slow fallback |
| FI-05 | high_cpu | gateway busy-loops 2s per checkout |
| FI-06 | memory_growth | gateway allocates 64MB per checkout |
| FI-07 | deploy_regression | order validation raises AttributeError (500s) |
| FI-08 | inventory_failure | inventory returns 503 on reserve |

Each service emits structured JSON logs on stdout and exposes:

| Endpoint | Contents |
|---|---|
| `/health` | status + active fault flags |
| `/metrics` | Prometheus text (counters, gauges, latency summaries) |
| `/metrics.json` | same data as JSON |
| `/logs?min_level=&limit=` | ring-buffer log store (WARNING+ queryable) |
| `/traces?errors_only=` | distributed trace spans (x-trace-id propagated order→payment/inventory) |
| `/deployments` | per-service deploy ledger (sqlite); FI-07 registers a bad deploy |
| `/admin/faults`, `/admin/deploy` | fault injection + manual deploy recording |

Structured log records carry `event=<scenario>` tags (e.g. `inventory_failure`,
`deploy_regression`) that the Log Investigator picks up as evidence.

### Observability stack (Phase 3)

`shopflow/docker-compose.yml` also runs Prometheus (`:9090`) and Grafana
(`:3000`, admin/`sentinel`) scraping all four services every 5s. Configs live
in `shopflow/observability/`.

### Live evidence in investigations

When ShopFlow services are reachable, SentinelOps investigations collect
**real** evidence — active fault/change state from `/health` and counters,
gauges and latency observations from `/metrics.json` — instead of the
simulated scenario data. Control with `SHOPFLOW_LIVE=auto|on|off` and
`SHOPFLOW_SERVICES=name=url,...` / `SHOPFLOW_BASE_URL`.

## Webhook alerts

`POST /api/v1/webhooks/alerts` requires an `X-Sentinel-Signature` header:
`sha256=<hmac-sha256 hex of raw body using WEBHOOK_SECRET>`.

## Tests

```bash
cd backend && python -m pytest tests -q
```
