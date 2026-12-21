# Live demo script (`scripts/demo.py`)

An interactive, menu-driven script for demoing the deployed service. It calls the live API, prints **the whole API call before it is sent** (method, URL, headers, body and the equivalent `curl`), then the response (HTTP status, time, JSON), and finally a readable result. Standard library only: nothing to install.

## Run it

```bash
az postgres flexible-server start -g noc-rg -n <your-postgres-server>   # if the database is stopped
python scripts/demo.py            # uses APP_URL and AZ_TOKEN from .azure.env
python scripts/demo.py --local    # uses http://localhost:8000 and the TOKEN environment variable
```

Press **1** first: the app scales to zero, so the first call may take 10–30 seconds.

## Menu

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

## Example output (real session against Azure)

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

## Safety

- The token is read from `.azure.env` (git-ignored) and is **always masked**; the `curl` line uses `$AZ_TOKEN`, never the value.
- The script only calls the public API, with the same permissions as any client holding that token.
- Actions are simulated by the service; nothing is sent to real devices.

[← Back to README](../README.md)
