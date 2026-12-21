# NOC Operator Service

[![retrieval-evals](https://github.com/danvzla/noc-operator-service/actions/workflows/evals.yml/badge.svg)](https://github.com/danvzla/noc-operator-service/actions/workflows/evals.yml)
![License: MIT](https://img.shields.io/badge/license-MIT-green)
![Python 3.14](https://img.shields.io/badge/python-3.14-blue)
![Deployed on Azure](https://img.shields.io/badge/deployed%20on-Azure-0078D4)

An AI operations service that triages network alarms, retrieves the relevant runbook guidance with hybrid RAG, proposes a cited remediation, and routes it through a deterministic policy gate with human approval, deployed on Azure.

**Built by [Daniel Mazzini](#about-the-author)**: Principal Architect & Senior TPM, Applied AI and Enterprise Architecture · [soltelco.com](https://www.soltelco.com)

## At a glance

- **What it does:** turns a burst of network alarms into one grounded, cited action; anything risky waits for a person.
- **Core principle:** the AI suggests, code decides. Allowlisted actions, required citations, a rule-based gate and human approval.
- **Quality:** the right runbook is in the top 5 for 35 of 35 test questions and ranked first for 34. CI fails the build below 0.95; 12 unit tests cover the gate.
- **Speed and cost (measured):** about 4 seconds and $0.002 of model cost per incident.
- **Running on Azure:** Container Apps, Azure Database for PostgreSQL with pgvector, Container Registry, platform secrets, token auth.

📄 **[Project overview deck (PDF, 9 slides)](docs/NOC_Operator_Service_Overview.pdf)**: problem, solution, architecture, safety, quality, tools, delivery and security.

## Videos

### 1 · How it works (2 min)

https://github.com/user-attachments/assets/d82d2313-51d6-4ae9-98d6-2002dd5da013

Problem, high-level design, request flow, hybrid search, policy gate, tools and why they were chosen, delivery and security, and results.

### 2 · Live demo on Azure (3 min)

https://github.com/user-attachments/assets/959e94eb-b610-468b-9b8d-629921ca91d2

A real session of [`scripts/demo.py`](scripts/demo.py) against the deployed API: health check, a request without a token (401), a DDoS-style incident that pauses for human approval, the approval, a replayed approval (409), runbook search, and per-step cost and timing. The token is masked.

### 3 · Whiteboard: architecture and decisions (6.5 min)

https://github.com/user-attachments/assets/e96dc878-6232-45b1-a7ff-cd4576a783b5

The whole system drawn step by step: the problem, the architecture, the knowledge base, one incident from alarm to approval, the policy gate, human approval and saved state, quality and cost, delivery to Azure, and the five architecture decisions behind the design.

*Narration in all three videos is AI-generated (synthetic voice).*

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

**CI gate:** every push runs unit tests, then ingestion and the golden set in GitHub Actions against a fresh pgvector container, and fails the build if Recall@5 drops below 0.95.

**Unit tests:** 12 tests in `tests/` cover every route of the policy gate (auto-execute, pause for approval, reject) and token hashing. They need no database or API keys: `python -m pytest -q tests`.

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

- **Quality lane (every push):** GitHub Actions runs the unit tests, starts a fresh pgvector database, ingests the runbooks, runs the golden set, and fails the build below Recall@5 0.95.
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

## Repository layout

| Path | What it holds |
|---|---|
| `app/main.py` | FastAPI endpoints, background runs, result storage |
| `app/graph/flow.py` · `app/graph/policy.py` | LangGraph agent · deterministic policy gate rules |
| `app/rag/ingest.py` · `app/rag/search.py` | Chunking and embedding · hybrid search SQL (vector + full-text, RRF) |
| `app/auth.py` · `app/security.py` | Bearer-token check · SHA-256 token hashing |
| `app/tracing.py` | Optional Langfuse tracing (off when keys are missing) |
| `sql/schema.sql` | pgvector extension, 4 tables, HNSW and GIN indexes |
| `data/runbooks/` | 7 synthetic runbooks |
| `evals/` · `tests/` | 35-question golden set and scorer · unit tests |
| `scripts/` | `demo.py` (live demo), `create_token.py`, `try_flow.py` |
| `.github/workflows/evals.yml` · `Dockerfile` | CI quality gate · container image |

## Run locally

```bash
docker run -d --name nocdb -p 5432:5432 -e POSTGRES_PASSWORD=dev -e POSTGRES_DB=noc pgvector/pgvector:pg16
python -m venv .venv && source .venv/bin/activate && pip install -r requirements.lock
cp .env.example .env   # add your API keys
docker exec -i nocdb psql -U postgres -d noc < sql/schema.sql
python -m app.rag.ingest
python -m evals.run_evals
python -m pytest -q tests
uvicorn app.main:app --reload --port 8000
```

**Stack:** Python 3.14 · FastAPI · LangGraph + PostgresSaver · PostgreSQL 16 + pgvector · OpenAI embeddings · Anthropic Claude Haiku · Langfuse · Docker · Azure Container Apps · Azure Database for PostgreSQL Flexible Server · Azure Container Registry · GitHub Actions

## Live demo

[`scripts/demo.py`](scripts/demo.py) is a menu-driven script for demoing the deployed service. It prints every API call before sending it (method, URL, masked headers, body and the equivalent `curl`), then the response and a readable result: health, security (401), incidents with approval, replay protection (409), search, and per-step cost and timing. Standard library only.

```bash
python scripts/demo.py            # deployed API, using APP_URL and AZ_TOKEN from .azure.env
python scripts/demo.py --local    # http://localhost:8000 with the TOKEN environment variable
```

Full menu and a real example session: **[docs/DEMO.md](docs/DEMO.md)**. Starting and stopping the Azure database: **[docs/OPERATIONS.md](docs/OPERATIONS.md)**.

## Known limitations

- Runbooks and alarms are synthetic; the corpus is small (7 runbooks), so retrieval scores mainly show the pipeline works and serve as a regression gate, not as proof of quality at scale.
- The golden set was written by the author with knowledge of the runbooks.
- Remediation actions are simulated (recorded, not sent to devices); the control flow, policy gate and approvals are real.
- Runs execute as in-process background tasks; a production version would use a queue/worker. Graph state itself is durable (Postgres checkpoints).
- Registry access uses admin credentials for simplicity; production would use a managed identity with AcrPull.
- Traces go to Langfuse Cloud (third-party SaaS); acceptable here because all data is synthetic.

## About the author

**Daniel Mazzini**: Principal Architect & Senior TPM, focused on applied AI and enterprise architecture.

- 20+ years across **Broadcom/VMware, Dell EMC, Juniper Networks and Lemcon Networks** (Nokia and Ericsson programs), in cloud infrastructure, networking and security, and telco/CSP.
- Hands-on NOC background: 50,000+ sites deployed through NOCs in 6 countries (Nokia/Ericsson programs).
- This project turns his browser-based [AI NOC Operator](https://danvzla.github.io/ai-noc-operator-rag/) prototype into a production-style service: backend, durable agent state, evals as a release gate, observability, and cloud deployment.
- Designed and directed by Daniel Mazzini; implemented with AI-assisted development (Claude).

Portfolio and services: [soltelco.com](https://www.soltelco.com) · [Portfolio](https://www.soltelco.com/portfolio.html) · [LinkedIn](https://www.linkedin.com/in/daniel-mazzini-22059734/) · [GitHub profile](https://github.com/danvzla)

## License

[MIT](LICENSE): free to use, copy and modify, with attribution.
