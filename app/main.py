"""NOC Operator Service API."""
import uuid

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException
from langgraph.types import Command
from psycopg.types.json import Jsonb
from pydantic import BaseModel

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


def _set_result(run_id: uuid.UUID, status: str, result: dict) -> None:
    with pool.connection() as conn:
        conn.execute("UPDATE runs SET status = %s, result = %s WHERE id = %s", (status, Jsonb(result), run_id))


def _advance(run_id: uuid.UUID, graph_input) -> None:
    """Run the graph until it finishes or pauses for approval, then record the state."""
    cfg = {"configurable": {"thread_id": str(run_id)}}
    try:
        state = graph.invoke(graph_input, cfg)
        paused = bool(graph.get_state(cfg).next)
        view = {k: state[k] for k in ("triage", "evidence", "proposal", "decision", "outcome") if k in state}
        _set_result(run_id, "awaiting_approval" if paused else "done", view)
    except Exception as exc:  # record failures instead of losing them
        _set_result(run_id, "failed", {"error": f"{type(exc).__name__}: {exc}"[:500]})


def execute_run(run_id: uuid.UUID, alarms: list[dict]) -> None:
    _set_status(run_id, "running")
    _advance(run_id, {"alarms": alarms})


@app.post("/v1/runs")
def create_run(req: RunRequest, background_tasks: BackgroundTasks, user: str = Depends(require_user)):
    if not req.alarms:
        raise HTTPException(422, "alarms must not be empty")
    run_id = uuid.uuid4()
    with pool.connection() as conn:
        conn.execute("INSERT INTO runs (id, user_id, status, input) VALUES (%s, %s, 'queued', %s)",
                     (run_id, user, Jsonb(req.model_dump())))
    background_tasks.add_task(execute_run, run_id, req.alarms)
    return {"run_id": str(run_id), "status": "queued"}


@app.get("/v1/runs/{run_id}")
def get_run(run_id: uuid.UUID, user: str = Depends(require_user)):
    with pool.connection() as conn:
        row = conn.execute("SELECT id, status, input, result, created_at FROM runs WHERE id = %s AND user_id = %s",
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
    background_tasks.add_task(_advance, run_id, Command(resume=decision))
    return {"run_id": str(run_id), "status": "running", "decision": decision}


@app.post("/v1/search")
def search(req: SearchRequest, user: str = Depends(require_user)):
    return {"query": req.query, "results": hybrid_search(req.query, req.k)}
