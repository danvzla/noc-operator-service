"""Deterministic policy gate rules: the LLM proposes, this code decides.

Kept free of I/O (no database, no model calls) so it can be unit-tested in isolation.
"""

ALLOWED_ACTIONS = ["open_ticket", "run_diagnostics", "escalate_to_human_team", "apply_bounded_mitigation"]
AUTO_APPROVE = {"open_ticket", "run_diagnostics", "escalate_to_human_team"}


def route(state: dict) -> str:
    """Return 'reject', 'execute' or 'approval' for a proposal, given the run's evidence and triage."""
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
