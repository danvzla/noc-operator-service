"""NOC Operator Service API."""
import uuid

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException
from langgraph.types import Command
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from app import tracing
from app.auth import require_user
from app.db import pool
from app.graph.flow import graph
from app.rag.search import hybrid_search

app = FastAPI(title="NOC Operator Service")


class RunRequest(BaseModel):
    scenario_id: str | None = None
    alarms: list[dict] = []


class ApprovalRequest(BaseModel):
    approved: bool
    note: str | None = None


class SearchRequest(BaseModel):
    query: str
    k: int = 5


@app.get("/healthz")
def healthz():
    with pool.connection() as conn:
        conn.execute("SELECT 1")
    return {"ok": True}


def _set_status(run_id: uuid.UUID, status: str) -> None:
    with pool.connection() as conn:
        conn.execute("UPDATE runs SET status = %s WHERE id = %s", (status, run_id))


def _set_result(run_id: uuid.UUID, status: str, result: dict, cost_usd: float | None = None) -> None:
    with pool.connection() as conn:
        conn.execute("UPDATE runs SET status = %s, result = %s, cost_usd = %s WHERE id = %s",
                     (status, Jsonb(result), cost_usd, run_id))


def _advance(run_id: uuid.UUID, graph_input, user: str, phase: str, trace_input: dict) -> None:
    """Run the graph until it finishes or pauses, record state, metrics and cost, and trace it."""
    cfg = {"configurable": {"thread_id": str(run_id)}}
    try:
        with tracing.span(f"incident-run/{phase}", input=trace_input) as root:
            with tracing.run_context(user_id=user, session_id=str(run_id)):
                state = graph.invoke(graph_input, cfg)
            paused = bool(graph.get_state(cfg).next)
            root.update(output={"paused": paused, "outcome": state.get("outcome")})
        metrics = state.get("metrics", [])
        view = {k: state[k] for k in ("triage", "evidence", "proposal", "decision", "outcome") if k in state}
        view["metrics"] = metrics
        view["totals"] = {"llm_cost_usd": round(sum(m.get("cost_usd", 0) for m in metrics), 6),
                          "processing_ms": sum(m["ms"] for m in metrics)}
        _set_result(run_id, "awaiting_approval" if paused else "done", view, view["totals"]["llm_cost_usd"])
    except Exception as exc:  # record failures instead of losing them
        _set_result(run_id, "failed", {"error": f"{type(exc).__name__}: {exc}"[:500]})
    finally:
        tracing.flush()


def execute_run(run_id: uuid.UUID, alarms: list[dict], user: str) -> None:
    _set_status(run_id, "running")
    _advance(run_id, {"alarms": alarms}, user, "start", {"alarms": alarms})


@app.post("/v1/runs")
def create_run(req: RunRequest, background_tasks: BackgroundTasks, user: str = Depends(require_user)):
    if not req.alarms:
        raise HTTPException(422, "alarms must not be empty")
    run_id = uuid.uuid4()
    with pool.connection() as conn:
        conn.execute("INSERT INTO runs (id, user_id, status, input) VALUES (%s, %s, 'queued', %s)",
                     (run_id, user, Jsonb(req.model_dump())))
    background_tasks.add_task(execute_run, run_id, req.alarms, user)
    return {"run_id": str(run_id), "status": "queued"}


@app.get("/v1/runs/{run_id}")
def get_run(run_id: uuid.UUID, user: str = Depends(require_user)):
    with pool.connection() as conn:
        row = conn.execute("SELECT id, status, input, result, cost_usd, created_at FROM runs WHERE id = %s AND user_id = %s",
                           (run_id, user)).fetchone()
    if not row:
        raise HTTPException(404, "Run not found")
    return row


@app.post("/v1/runs/{run_id}/approve")
def approve_run(run_id: uuid.UUID, req: ApprovalRequest, background_tasks: BackgroundTasks,
                user: str = Depends(require_user)):
    with pool.connection() as conn:
        row = conn.execute("SELECT status FROM runs WHERE id = %s AND user_id = %s", (run_id, user)).fetchone()
    if not row:
        raise HTTPException(404, "Run not found")
    if row["status"] != "awaiting_approval":
        raise HTTPException(409, f"Run is '{row['status']}', not awaiting approval")
    _set_status(run_id, "running")
    decision = {"approved": req.approved, "approver": user, "note": req.note}
    background_tasks.add_task(_advance, run_id, Command(resume=decision), user, "approval", {"decision": decision})
    return {"run_id": str(run_id), "status": "running", "decision": decision}


@app.post("/v1/search")
def search(req: SearchRequest, user: str = Depends(require_user)):
    return {"query": req.query, "results": hybrid_search(req.query, req.k)}
