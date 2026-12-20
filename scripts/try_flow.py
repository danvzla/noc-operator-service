"""Run one incident through the graph from the terminal, with a human approval prompt."""
import json
import uuid

from langgraph.types import Command

from app.db import pool
from app.graph.flow import graph

ALARMS = [
    {"source": "edge-fw-02", "type": "connection_table_exhaustion", "value": "98%", "region": "us-central"},
    {"source": "api-gw-01", "type": "rate_limit_triggered", "value": "12x baseline"},
    {"source": "cdn-edge", "type": "origin_saturation", "asn_cluster": "AS64500-AS64510"},
]

cfg = {"configurable": {"thread_id": str(uuid.uuid4())}}
state = graph.invoke({"alarms": ALARMS}, cfg)
print("TRIAGE:", json.dumps(state["triage"], indent=2))
print("EVIDENCE:", [f"{e['chunk_id']}:{e['doc_id']}/{e['section']}" for e in state["evidence"]])
print("PROPOSAL:", json.dumps(state["proposal"], indent=2))

if graph.get_state(cfg).next:
    print("\n>> PAUSED for human approval (state checkpointed in Postgres)")
    approved = input("Approve? [y/N] ").strip().lower() == "y"
    state = graph.invoke(Command(resume={"approved": approved, "approver": "daniel", "note": "cli test"}), cfg)

print("OUTCOME:", json.dumps(state["outcome"], indent=2))
pool.close()
