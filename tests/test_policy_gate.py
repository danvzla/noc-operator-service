"""Unit tests for the deterministic policy gate (no database, no model calls)."""
import pytest

from app.graph.policy import ALLOWED_ACTIONS, AUTO_APPROVE, route

EVIDENCE = [{"chunk_id": 9}, {"chunk_id": 10}, {"chunk_id": 13}]


def run(action="run_diagnostics", citations=(9,), severity="high", requires_approval=False):
    return route({
        "triage": {"severity": severity},
        "evidence": EVIDENCE,
        "proposal": {"action": action, "citations": list(citations),
                     "runbook_requires_approval": requires_approval},
    })


@pytest.mark.parametrize("action", sorted(AUTO_APPROVE))
def test_safe_action_on_non_critical_incident_runs_automatically(action):
    assert run(action=action, severity="high") == "execute"


def test_critical_incident_always_pauses_for_a_human():
    assert run(action="run_diagnostics", severity="critical") == "approval"


def test_bounded_mitigation_always_needs_approval():
    assert run(action="apply_bounded_mitigation", severity="low") == "approval"


def test_runbook_can_require_approval():
    assert run(action="open_ticket", severity="low", requires_approval=True) == "approval"


def test_unknown_action_is_rejected():
    assert run(action="reboot_core_router") == "reject"


def test_missing_citations_are_rejected():
    assert run(citations=()) == "reject"


def test_invented_citation_is_rejected():
    assert run(citations=(9, 999)) == "reject"


def test_mitigation_is_the_only_action_never_auto_approved():
    assert set(ALLOWED_ACTIONS) - AUTO_APPROVE == {"apply_bounded_mitigation"}
