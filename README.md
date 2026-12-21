# NOC Operator Service

An AI operations service that triages network alarms, retrieves the relevant runbook guidance with hybrid RAG, proposes a cited remediation, and routes it through a deterministic policy gate with human approval — deployed on Azure.

**Built by [Daniel Mazzini](#about-the-author)**: Principal Architect, Applied AI & Enterprise Architecture · [soltelco.com](https://www.soltelco.com)

📄 **[Project overview deck (PDF, 9 slides)](docs/NOC_Operator_Service_Overview.pdf)**: problem, solution, architecture, safety, quality, tools, delivery and security.

## 1 · How it works: video walkthrough (2 min)

[![NOC Operator Service: 2-minute walkthrough](docs/media/walkthrough-poster.jpg)](docs/media/noc-operator-service-walkthrough.mp4)

Click the image to play: problem, high-level design, request flow, hybrid search, policy gate, tools and why they were chosen, delivery and security, and results. Narration is AI-generated (synthetic voice).

## 2 · Live demo on Azure (3 min)

[![NOC Operator Service: live demo with scripts/demo.py](docs/media/live-demo-poster.jpg)](docs/media/noc-operator-service-live-demo.mp4)

A real session of [`scripts/demo.py`](scripts/demo.py) against the deployed API on Azure: health check, a request without a token (401), a DDoS-style incident that pauses for human approval, the approval, a replayed approval (409), runbook search, and per-step cost and timing. Every API call is printed before it is sent; the token is masked. Narration is AI-generated (synthetic voice).

Run it yourself: see [Live demo script](#live-demo-script-scriptsdemopy) below.

## 3 · Whiteboard: architecture and decisions (6.5 min)

[![NOC Operator Service: whiteboard walkthrough of architecture and design decisions](docs/media/whiteboard-poster.jpg)](docs/media/noc-operator-service-whiteboard.mp4)

The whole system drawn step by step on a whiteboard: the problem, the architecture, the knowledge base, one DDoS incident from alarm to approval, the policy gate, human approval and saved state, quality and cost, delivery to Azure, and the five architecture decisions behind the design. Narration is AI-generated (synthetic voice).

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

## Live demo script (`scripts/demo.py`)

An interactive, menu-driven script for demoing the deployed service. It calls the live API, prints **the whole API call before it is sent** (method, URL, headers, body and the equivalent `curl`), then the response (HTTP status, time, JSON), and finally a readable result. Standard library only: nothing to install.

### Run it

```bash
az postgres flexible-server start -g noc-rg -n <your-postgres-server>   # if the database is stopped
python scripts/demo.py            # uses APP_URL and AZ_TOKEN from .azure.env
python scripts/demo.py --local    # uses http://localhost:8000 and the TOKEN environment variable
```

Press **1** first: the app scales to zero, so the first call may take 10–30 seconds.

### Menu

| Key | Option | API call | What it proves |
|---|---|---|---|
| 1 | Check health | `GET /healthz` | The app is up and can reach its database |
| 2 | Security check | `POST /v1/runs` without a token | Requests without a token are refused (401) |
| 3 | Run an incident | `POST /v1/runs`, then polls `GET /v1/runs/{id}` | Triage → hybrid search → cited proposal → policy gate (DDoS, DNS, PTP or SASE scenario) |
| 4 | Approve the paused run | `POST /v1/runs/{id}/approve` | Human-in-the-loop: the run resumes from its checkpoint; the approver comes from the token |
| 5 | Decline the paused run | `POST /v1/runs/{id}/approve` (`approved: false`) | A declined action is recorded, not executed |
| 6 | Try approving twice | `POST /v1/runs/{id}/approve` | A decision cannot be replayed (409) |
| 7 | Search the runbooks | `POST /v1/search` | Hybrid retrieval with your own question |
| 8 | Cost and timing | (last run's metrics) | Per-step latency, tokens and LLM cost |
| 9 | Run status | `GET /v1/runs/{id}` | Shows the current run again |
| L | Links | — | API docs, GitHub, CI, Langfuse session (run ID) |
| J | Toggle JSON | — | Full JSON for technical audiences; readable results only for business audiences |

### Example output (real session against Azure)

```text
▶ Executing API call ...
  POST https://<app>.azurecontainerapps.io/v1/runs
  headers: Authorization: Bearer ••••••••, Content-Type: application/json
  body: {"alarms": [{"source": "edge-fw-02", "type": "connection_table_exhaustion", "value": "98%"}, ...]}
  as curl: curl -X POST "https://<app>/v1/runs" -H "Authorization: Bearer $AZ_TOKEN" ...
  sending... received
┌─ API RESPONSE ─────────────────────────────────────────
│ POST /v1/runs   HTTP 200   139 ms
│   { "run_id": "f36f5f27-…", "status": "queued" }
└────────────────────────────────────────────────────────
  (polled GET /v1/runs/{id} 4× while the agent worked, 5.1 s)

  RESULT  ● AWAITING_APPROVAL
  1. Triage      severity critical · Edge firewall connection table at 98% with API rate limiting at 12x baseline…
  2. Evidence    chunk 9 RB-DDOS-011 / Trigger pattern · chunk 8 Domain · chunk 10 Correlation guidance · …
  3. Proposal    run_diagnostics on edge-fw-02, api-gw-01 · cites [9, 10]
  4. Policy gate ⏸ paused for a human: rules in code require approval
```

After approval (option 4) the same run shows `● DONE`, `approved by a human (daniel)`, `executed_simulated`, and option 8 shows the cost and timing (in this session: 3.9 s of processing and $0.0019 of LLM cost).

### Safety

- The token is read from `.azure.env` (git-ignored) and is **always masked**; the `curl` line uses `$AZ_TOKEN`, never the value.
- The script only calls the public API, with the same permissions as any client holding that token.
- Actions are simulated by the service; nothing is sent to real devices.

## Known limitations

- Runbooks and alarms are synthetic; the corpus is small (7 runbooks), so retrieval scores mainly show the pipeline works and serve as a regression gate, not as proof of quality at scale.
- The golden set was written by the author with knowledge of the runbooks.
- Remediation actions are simulated (recorded, not sent to devices); the control flow, policy gate and approvals are real.
- Runs execute as in-process background tasks; a production version would use a queue/worker. Graph state itself is durable (Postgres checkpoints).
- Registry access uses admin credentials for simplicity; production would use a managed identity with AcrPull.
- Traces go to Langfuse Cloud (third-party SaaS); acceptable here because all data is synthetic.

## About the author

**Daniel Mazzini**: Principal Solutions Architect and Senior Technical Program Manager, focused on applied AI and enterprise architecture.

- 20+ years across **Broadcom/VMware, Dell EMC, Juniper Networks and Lemcon Networks** (Nokia and Ericsson programs), in cloud infrastructure, networking and security, and telco/CSP.
- Hands-on NOC background: 50,000+ sites deployed through NOCs in 6 countries (Nokia/Ericsson programs).
- This project turns his browser-based [AI NOC Operator](https://danvzla.github.io/ai-noc-operator-rag/) prototype into a production-style service: backend, durable agent state, evals as a release gate, observability, and cloud deployment.

Portfolio and services: [soltelco.com](https://www.soltelco.com) · [Portfolio](https://www.soltelco.com/portfolio.html) · [LinkedIn](https://www.linkedin.com/in/daniel-mazzini-22059734/) · [GitHub profile](https://github.com/danvzla)

Start / Stop / Check Azure DB
==============================

source .azure.env
az login --service-principal -u "$AZ_APP_ID" -p "$AZ_APP_SECRET" --tenant "$AZ_TENANT" -o none

Start
az postgres flexible-server start -g noc-rg -n noc-pg-116458658

Stop
az postgres flexible-server stop -g noc-rg -n noc-pg-116458658

Check status
az postgres flexible-server show -g noc-rg -n noc-pg-116458658 --query state -o tsv



