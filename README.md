# NOC Operator Service

An AI operations service that triages network alarms, retrieves the relevant runbook guidance with hybrid RAG, proposes a cited remediation, and routes it through a deterministic policy gate with human approval — deployed on Azure.

## Architecture

```mermaid
flowchart LR
    C[Client / operator] -->|Bearer token| API[FastAPI on Azure Container Apps]
    API --> G[LangGraph incident flow]
    G --> T[Triage - Claude Haiku]
    T --> R[Hybrid retrieval]
    R --> P[Propose action - Claude Haiku<br/>allowlisted actions, must cite chunks]
    P --> GATE{Deterministic policy gate}
    GATE -->|low risk + runbook allows| X[Execute - simulated]
    GATE -->|high risk / critical / runbook requires| H[Pause: human approval<br/>interrupt + PostgresSaver]
    GATE -->|unknown action or uncited| REJ[Reject]
    H -->|approved| X
    H -->|declined| D[Record decline]
    R <--> DB[(Azure PostgreSQL 16<br/>pgvector + full-text)]
    G <--> DB
```

**Retrieval:** runbooks are split by section, embedded with `text-embedding-3-small` (1536 dims) and stored in pgvector (HNSW index). Queries combine vector similarity and Postgres full-text search, fused with Reciprocal Rank Fusion (k=60).

**Agent control:** the LLM proposes; code decides. Actions are limited to an allowlist, proposals must cite chunk IDs from the retrieved evidence, and the approval decision is made by a deterministic gate — not by the model. Paused runs are checkpointed in Postgres, so approval can arrive later and survive restarts. The approver is taken from the authenticated token.

## Measured results

Retrieval on a 35-question golden set (5 per runbook) over 7 runbooks / 48 chunks:

| Metric | Score |
|---|---|
| Recall@5 | 1.000 |
| Hit@1 | 0.971 |
| MRR | 0.986 |

Identical scores locally, on Azure PostgreSQL, and in CI on a fresh database. The one miss (`fiber-3`, VPN flaps) ranks the SASE runbook first and the correct fiber runbook second — a genuine overlap between domains.

**CI gate:** every push runs ingestion and the golden set in GitHub Actions against a fresh pgvector container, and fails the build if Recall@5 drops below 0.95.

## Observability

Every run is traced in Langfuse: a root span per phase (`incident-run/start`, `incident-run/approval`), grouped into one session per run ID and tagged with the authenticated user. Each LLM call is a generation (model, prompt, output, tokens); retrieval and the policy gate are spans. Per-step latency, tokens and cost are also stored with the run (`result.metrics`, `runs.cost_usd`).

Measured: about $0.002 in LLM cost and about 4 seconds of processing per incident (two Claude Haiku calls; cost uses list prices configured in code). Tracing turns on only when Langfuse keys are configured, so CI runs without it.

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/healthz` | Liveness + database check |
| POST | `/v1/search` | Hybrid retrieval over runbooks |
| POST | `/v1/runs` | Start an incident run from alarms |
| GET | `/v1/runs/{id}` | Status, triage, evidence, proposal, outcome |
| POST | `/v1/runs/{id}/approve` | Approve or decline a paused run (409 if not awaiting approval) |

## Stack

Python 3.14 · FastAPI · LangGraph + PostgresSaver · PostgreSQL 16 + pgvector · OpenAI embeddings · Anthropic Claude Haiku · Langfuse · Docker · Azure Container Apps · Azure Database for PostgreSQL Flexible Server · Azure Container Registry · GitHub Actions

## Run locally

```bash
docker run -d --name nocdb -p 5432:5432 -e POSTGRES_PASSWORD=dev -e POSTGRES_DB=noc pgvector/pgvector:pg16
python -m venv .venv && source .venv/bin/activate && pip install -r requirements.lock
cp .env.example .env   # add your API keys
docker exec -i nocdb psql -U postgres -d noc < sql/schema.sql
python -m app.rag.ingest
python -m evals.run_evals
uvicorn app.main:app --reload --port 8000
```

## Known limitations

- Runbooks and alarms are synthetic; the corpus is small (7 runbooks), so retrieval scores mainly show the pipeline works and serve as a regression gate, not as proof of quality at scale.
- The golden set was written by the author with knowledge of the runbooks.
- Remediation actions are simulated (recorded, not sent to devices); the control flow, policy gate and approvals are real.
- Runs execute as in-process background tasks; a production version would use a queue/worker. Graph state itself is durable (Postgres checkpoints).
- Registry access uses admin credentials for simplicity; production would use a managed identity with AcrPull.
- Traces go to Langfuse Cloud (third-party SaaS); acceptable here because all data is synthetic.
