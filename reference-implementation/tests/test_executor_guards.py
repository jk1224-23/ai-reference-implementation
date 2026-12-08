"""Regression tests for fail-closed execution and approval gates."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import executor


@pytest.fixture
def dispatches(monkeypatch):
    calls = []
    monkeypatch.setattr(executor, "load_tool_registry", lambda: {
        "tools": [
            {"name": "claims.read.v1", "type": "READ_ONLY"},
            {"name": "case.create.v1", "type": "TRANSACTIONAL"},
        ]
    })

    def dispatch(name, payload):
        calls.append((name, payload))
        return {"status": "OK"}

    monkeypatch.setattr(executor, "_dispatch", dispatch)
    return calls


def run(name="claims.read.v1", decision="ALLOW", status=None,
        approval_id=None, kill_switch=None, payload=None):
    return executor.execute_tools(
        policy={"decision": decision, "allowedTools": [name]},
        intent={},
        tool_requests=[{"name": name, "input": payload or {}}],
        approval_id=approval_id,
        approval_status=status,
        kill_switch_state=kill_switch,
    )


@pytest.mark.parametrize("decision", [None, "UNRECOGNIZED", "DENY", "ALLOW_WITH_CONFIRMATION", "DEGRADED_KB_ONLY"])
def test_unknown_or_nonexecuting_decisions_do_not_dispatch(dispatches, decision):
    assert run(decision=decision) == []
    assert dispatches == []


@pytest.mark.parametrize("status", [None, "INVALID", "PENDING", "UNKNOWN", "MISSING", "REJECTED"])
def test_transaction_requires_explicit_approved_status(dispatches, status):
    events = run(name="case.create.v1", status=status, approval_id="apr-1")
    assert events[0]["result"] == "BLOCKED"
    assert dispatches == []


def test_hitl_read_only_tool_waits_for_approval(dispatches):
    events = run(decision="ALLOW_HITL", status="PENDING", approval_id="apr-1")
    assert events[0]["result"] == "BLOCKED"
    assert dispatches == []


def test_approved_hitl_read_only_tool_dispatches(dispatches):
    events = run(decision="ALLOW_HITL", status="APPROVED", approval_id="apr-1")
    assert events[0]["result"] == "SUCCESS"
    assert len(dispatches) == 1


def test_kb_only_switch_blocks_even_with_allow_policy(dispatches):
    assert run(kill_switch={"kb_only_mode": True}) == []
    assert dispatches == []


def test_hitl_first_switch_blocks_read_without_approval(dispatches):
    events = run(kill_switch={"hitl_first_mode": True})
    assert events[0]["result"] == "BLOCKED"
    assert dispatches == []


def test_transaction_uses_verified_approval_identifier(dispatches):
    events = run(name="case.create.v1", status="APPROVED",
                 approval_id="apr-verified", payload={"approvalId": "apr-untrusted"})
    assert events[0]["result"] == "SUCCESS"
    assert dispatches[0][1]["approvalId"] == "apr-verified"
