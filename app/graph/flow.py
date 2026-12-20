"""Incident flow: triage -> retrieve -> propose -> policy gate -> (human approval) -> execute."""
import json
import operator
import re
import time
from typing import Annotated, TypedDict

import anthropic
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app import tracing
from app.config import ANTHROPIC_API_KEY, LLM_MODEL
from app.db import pool
from app.rag.search import hybrid_search

ALLOWED_ACTIONS = ["open_ticket", "run_diagnostics", "escalate_to_human_team", "apply_bounded_mitigation"]
AUTO_APPROVE = {"open_ticket", "run_diagnostics", "escalate_to_human_team"}

# USD per million tokens for LLM_MODEL. Verify against current Anthropic pricing before quoting.
PRICE_IN_PER_M = 1.00
PRICE_OUT_PER_M = 5.00

_llm = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)


class IncidentState(TypedDict, total=False):
    alarms: list[dict]
    triage: dict
    evidence: list[dict]
    proposal: dict
    decision: dict
    outcome: dict
    metrics: Annotated[list[dict], operator.add]  # appended by each step, kept across pause/resume


def _ms(t0: float) -> int:
    return round((time.perf_counter() - t0) * 1000)


def _ask_json(step: str, system: str, user: str) -> tuple[dict, dict]:
    t0 = time.perf_counter()
    with tracing.span(step, as_type="generation", model=LLM_MODEL,
                      input={"system": system, "user": user}) as gen:
        resp = _llm.messages.create(model=LLM_MODEL, max_tokens=700, system=system,
                                    messages=[{"role": "user", "content": user}])
        text = "".join(b.text for b in resp.content if b.type == "text")
        usage = {"input_tokens": resp.usage.input_tokens, "output_tokens": resp.usage.output_tokens}
        gen.update(output=text, usage_details=usage)
    cost = (usage["input_tokens"] * PRICE_IN_PER_M + usage["output_tokens"] * PRICE_OUT_PER_M) / 1_000_000
    metric = {"step": step, "ms": _ms(t0), **usage, "cost_usd": round(cost, 6)}
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        raise ValueError(f"LLM did not return JSON: {text[:200]}")
    return json.loads(match.group(0)), metric


def triage(state: IncidentState) -> dict:
    out, metric = _ask_json(
        "triage",
        "You are a NOC triage assistant. Reply with JSON only: "
        '{"summary": str, "severity": "low|medium|high|critical", "search_query": str}',
        "Alarms:\n" + json.dumps(state["alarms"], indent=2))
    return {"triage": out, "metrics": [metric]}


def retrieve(state: IncidentState) -> dict:
    t0 = time.perf_counter()
    query = state["triage"]["search_query"]
    with tracing.span("retrieve", input={"query": query}) as sp:
        rows = hybrid_search(query, 5)
        ids = [r["chunk_id"] for r in rows]
        with pool.connection() as conn:
            full = {r["id"]: r["content"] for r in
                    conn.execute("SELECT id, content FROM chunks WHERE id = ANY(%s)", (ids,)).fetchall()}
        evidence = [{"chunk_id": r["chunk_id"], "doc_id": r["doc_id"], "section": r["section"],
                     "text": full[r["chunk_id"]]} for r in rows]
        sp.update(output=[f"{e['chunk_id']}:{e['doc_id']}/{e['section']}" for e in evidence])
    return {"evidence": evidence, "metrics": [{"step": "retrieve", "ms": _ms(t0)}]}


def propose(state: IncidentState) -> dict:
    evidence = "\n\n".join(f"[chunk {e['chunk_id']}] {e['doc_id']} / {e['section']}\n{e['text']}"
                           for e in state["evidence"])
    out, metric = _ask_json(
        "propose",
        "You are a NOC operator assistant. Use ONLY the runbook evidence provided. "
        f"Choose exactly one action from: {', '.join(ALLOWED_ACTIONS)}. Reply with JSON only: "
        '{"action": str, "target": str, "rationale": str, "citations": [chunk_id integers], '
        '"runbook_requires_approval": bool}',
        f"Triage: {json.dumps(state['triage'])}\n\nRunbook evidence:\n{evidence}")
    return {"proposal": out, "metrics": [metric]}


def _route(state: IncidentState) -> str:
    p = state["proposal"]
    if p.get("action") not in ALLOWED_ACTIONS:
        return "reject"
    valid = {e["chunk_id"] for e in state["evidence"]}
    cited = set(p.get("citations") or [])
    if not cited or not cited <= valid:
        return "reject"
    if (p["action"] in AUTO_APPROVE and not p.get("runbook_requires_approval")
            and state["triage"].get("severity") != "critical"):
        return "execute"
    return "approval"


def policy_gate(state: IncidentState) -> str:
    """Deterministic routing: the LLM proposes, code decides."""
    with tracing.span("policy_gate", input={"action": state["proposal"].get("action"),
                                            "severity": state["triage"].get("severity"),
                                            "citations": state["proposal"].get("citations")}) as sp:
        route = _route(state)
        sp.update(output={"route": route})
    return route


def human_approval(state: IncidentState) -> dict:
    decision = interrupt({"triage": state["triage"], "proposal": state["proposal"]})
    return {"decision": decision}


def after_approval(state: IncidentState) -> str:
    return "execute" if state["decision"].get("approved") else "declined"


def execute(state: IncidentState) -> dict:
    p = state["proposal"]
    return {"outcome": {"status": "executed_simulated", "action": p["action"], "target": p.get("target"),
                        "approved_by": state.get("decision", {}).get("approver", "policy:auto")}}


def declined(state: IncidentState) -> dict:
    return {"outcome": {"status": "declined_by_human", "note": state["decision"].get("note")}}


def reject(state: IncidentState) -> dict:
    return {"outcome": {"status": "rejected_by_policy", "proposal": state["proposal"]}}


def build_graph():
    g = StateGraph(IncidentState)
    for name, fn in [("triage", triage), ("retrieve", retrieve), ("propose", propose),
                     ("human_approval", human_approval), ("execute", execute),
                     ("declined", declined), ("reject", reject)]:
        g.add_node(name, fn)
    g.add_edge(START, "triage")
    g.add_edge("triage", "retrieve")
    g.add_edge("retrieve", "propose")
    g.add_conditional_edges("propose", policy_gate,
                            {"execute": "execute", "approval": "human_approval", "reject": "reject"})
    g.add_conditional_edges("human_approval", after_approval,
                            {"execute": "execute", "declined": "declined"})
    for node in ("execute", "declined", "reject"):
        g.add_edge(node, END)
    saver = PostgresSaver(pool)
    saver.setup()
    return g.compile(checkpointer=saver)


graph = build_graph()
