# NOC Operator Service

An AI operations service that triages network alarms, retrieves the relevant runbook guidance with hybrid RAG, proposes a cited remediation, and routes it through a deterministic policy gate with human approval — deployed on Azure.

## 1 · How it works: video walkthrough (2 min)

[![NOC Operator Service: 2-minute walkthrough](docs/media/walkthrough-poster.jpg)](docs/media/noc-operator-service-walkthrough.mp4)

Click the image to play: problem, high-level design, request flow, hybrid search, policy gate, tools and why they were chosen, delivery and security, and results. Narration is AI-generated (synthetic voice).

## 2 · Live demo on Azure (3 min)

[![NOC Operator Service: live demo with scripts/demo.py](docs/media/live-demo-poster.jpg)](docs/media/noc-operator-service-live-demo.mp4)

A real session of [`scripts/demo.py`](scripts/demo.py) against the deployed API on Azure: health check, a request without a token (401), a DDoS-style incident that pauses for human approval, the approval, a replayed approval (409), runbook search, and per-step cost and timing. Every API call is printed before it is sent; the token is masked. Narration is AI-generated (synthetic voice).

Run it yourself: `python scripts/demo.py` (reads `APP_URL` and `AZ_TOKEN` from `.azure.env`).

## Architecture

![Architecture: FastAPI and LangGraph agent on Azure Container Apps, PostgreSQL with pgvector, Claude Haiku, OpenAI embeddings, Langfuse, GitHub Actions eval gate](docs/media/architecture.jpg)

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

## Request flow: five steps

| # | Step | What happens |
|---|---|---|
| 1 | **Triage** | Claude Haiku reads the alarms and returns JSON: a summary, a severity and a search query. |
| 2 | **Search** | Hybrid retrieval over 48 runbook sections returns the top 5, each with its chunk ID. |
| 3 | **Propose** | The model picks one of 4 allowlisted actions and must cite the chunks it used. |
| 4 | **Policy gate** | Python rules choose the path: execute (low risk, runbook allows it), pause for a human (risky or critical), or reject (uncited or unknown action). |
| 5 | **Record** | Status, approver, latency, tokens and cost are saved in Postgres and traced in Langfuse. |

**Hybrid search:** vector search (pgvector, HNSW) finds sections with similar meaning; Postgres full-text search catches exact terms such as SERVFAIL or PTP. Each returns its top 20, and the two rankings are fused with Reciprocal Rank Fusion: `score = Σ 1 / (60 + rank)`.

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

## Why these tools

| Layer | Tool | Why it was chosen |
|---|---|---|
| API | FastAPI | Typed requests and automatic OpenAPI docs (`/docs`) |
| Agent | LangGraph + PostgresSaver | Explicit steps, built-in human approval (`interrupt`), durable checkpoints |
| Reasoning | Claude Haiku | Fast, low-cost structured JSON for triage and proposals |
| Embeddings | OpenAI `text-embedding-3-small` | Good retrieval quality for the price |
| Data | PostgreSQL 16 + pgvector | Vectors, full-text index, runs, tokens and checkpoints in one database |
| Runtime | Azure Container Apps | Serverless containers with HTTPS, revisions, secrets and scale to zero; no cluster to manage |
| Quality | GitHub Actions | Runs the 35-question golden set on every push and blocks a release if Recall@5 < 0.95 |
| Observability | Langfuse | Every prompt, token and second, grouped per run |

**Trade-offs:** pgvector instead of a separate vector database keeps one system to secure and back up; at millions of chunks a dedicated search service would be considered. Container Apps instead of Kubernetes fits a single API container; AKS makes sense with many services.

## Delivery and security

- **Quality lane (every push):** GitHub Actions starts a fresh pgvector database, ingests the runbooks, runs the golden set, and fails the build below Recall@5 0.95.
- **Release lane:** `docker build` with pinned packages → Azure Container Registry (versioned images) → Container Apps revision → smoke test (health, run, approve).
- **Security controls:** bearer-token auth with SHA-256-hashed tokens; runs scoped to their owner; allowlisted actions with required citations; rule-based gate; approver recorded from the token, double approval returns 409; secrets kept in `.env` (git-ignored), Container Apps secrets and GitHub secrets, never in code or the image.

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
