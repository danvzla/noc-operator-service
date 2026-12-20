import uuid

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from app.auth import require_user
from app.db import pool

app = FastAPI(title="NOC Operator Service")


class RunRequest(BaseModel):
    scenario_id: str | None = None
    alarms: list[dict] = []


@app.get("/healthz")
def healthz():
    with pool.connection() as conn:
        conn.execute("SELECT 1")
    return {"ok": True}


def execute_run(run_id: uuid.UUID, payload: dict) -> None:
    # Placeholder job. Step 7 replaces this with the NOC triage logic,
    # and Sunday replaces it with the LangGraph flow.
    with pool.connection() as conn:
        conn.execute("UPDATE runs SET status = 'running' WHERE id = %s", (run_id,))
        result = {"message": "placeholder run complete",
                  "alarm_count": len(payload.get("alarms", []))}
        conn.execute(
            "UPDATE runs SET status = 'done', result = %s WHERE id = %s",
            (Jsonb(result), run_id),
        )


@app.post("/v1/runs")
def start_run(req: RunRequest, background: BackgroundTasks,
              user: str = Depends(require_user)):
    run_id = uuid.uuid4()
    payload = req.model_dump()
    with pool.connection() as conn:
        conn.execute(
            "INSERT INTO runs (id, user_id, status, input) VALUES (%s, %s, 'queued', %s)",
            (run_id, user, Jsonb(payload)),
        )
    background.add_task(execute_run, run_id, payload)
    return {"run_id": str(run_id), "status": "queued"}


@app.get("/v1/runs/{run_id}")
def get_run(run_id: uuid.UUID, user: str = Depends(require_user)):
    with pool.connection() as conn:
        row = conn.execute(
            "SELECT id, status, result, created_at FROM runs WHERE id = %s AND user_id = %s",
            (run_id, user),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Run not found")
    return row


# ---- Retrieval (Step 8) ----
from app.rag.search import hybrid_search  # noqa: E402


class SearchRequest(BaseModel):
    query: str
    k: int = 5


@app.post("/v1/search")
def search(req: SearchRequest, user: str = Depends(require_user)):
    return {"query": req.query, "results": hybrid_search(req.query, req.k)}
