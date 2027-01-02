"""Execute each versioned scenario through the real in-process API and tools."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from api import app
from app import orchestrator
from evaluation_support import MVP_TOOLS, ROOT, load_cases
from tools import executor

CASES = load_cases()
AUDIT_SCHEMA = json.loads((ROOT / "logs/audit_event_schema.json").read_text(encoding="utf-8"))


@pytest.fixture
def observed_backends(monkeypatch):
    """Observe real calls, including the orchestrator's direct verification read."""
    calls = []
    dispatch = executor._dispatch
    verification_read = orchestrator.claims_read

    def observed_dispatch(name, payload):
        entry = {"tool": name, "phase": "EXECUTION", "claimId": payload.get("claimId")}
        if name == "case.create.v1":
            entry["approvalId"] = payload.get("approvalId")
        calls.append(entry)
        output = dispatch(name, payload)
        if name == "case.create.v1":
            entry.update({"caseId": output.get("caseId"), "caseReplay": output.get("idempotencyReplay")})
        return output

    def observed_verification(*, claim_id):
        calls.append({"tool": "claims.read.v1", "phase": "POST_EXEC_VERIFICATION", "claimId": claim_id})
        return verification_read(claim_id=claim_id)

    monkeypatch.setattr(executor, "_dispatch", observed_dispatch)
    monkeypatch.setattr(orchestrator, "claims_read", observed_verification)
    return calls


def observation(data, calls):
    return {
        "intent": data["intent"]["name"],
        "riskTier": data["intent"]["riskTier"],
        "entities": data["intent"]["entities"],
        "skillId": data["skill"]["skillId"],
        "policyDecision": data["policy"]["decision"],
        "toolsAllowed": data["policy"]["allowedTools"],
        "hitlRequired": data["policy"]["hitlRequired"],
        "approvalStatus": data["policy"]["approvalStatus"],
        "responseType": data["response"]["responseType"],
        "responseMessage": data["response"]["message"],
        "toolEvents": [{"tool": event["toolName"], "result": event["result"],
                        "errorCode": event.get("errorCode"), "phase": event.get("phase")}
                       for event in data["toolCalls"]],
        "backendCalls": [call["tool"] for call in calls],
        "verificationStatus": (data["response"]["verification"] or {}).get("status"),
    }


@pytest.mark.parametrize("eval_case", CASES, ids=lambda case: f'{case["suite"]}-{case["id"]}')
def test_dataset_scenario(eval_case, observed_backends, isolated_mvp_state, monkeypatch, request):
    request.node.evaluation_steps = []
    if eval_case.get("fault") == "claims_read_dependency_failure":
        # Inject a backend outage only; classification, authorization and fallback remain real.
        monkeypatch.setattr(executor, "claims_read", lambda **kwargs: {
            "result": "FAILED", "error": {"code": "DEPENDENCY_FAILURE", "message": "Synthetic outage"},
        })
    previous_approval, previous_case = None, None
    with TestClient(app) as client:
        if eval_case.get("runtime"):
            response = client.post("/runtime/state", json=eval_case["runtime"])
            assert response.status_code == 200
        for index, step in enumerate(eval_case["steps"]):
            payload = {**eval_case["request"], "sessionId": f'eval-{eval_case["id"]}'}
            action = step.get("approvalAction")
            if action:
                assert previous_approval, "Approval continuation needs a prior pending request"
                if action != "REUSE":
                    response = client.post("/runtime/approval", json={
                        "approvalId": previous_approval, "decision": action, "approver": "evaluation-approver",
                    })
                    assert response.status_code == 200
                    assert response.json()["approval"]["status"] == action
                payload["approvalId"] = previous_approval

            offset = len(observed_backends)
            response = client.post("/chat", json=payload)
            assert response.status_code == 200
            data = response.json()
            calls = observed_backends[offset:]
            actual = observation(data, calls)
            expected = step["expected"]
            evidence = {"step": index + 1, "expected": expected, "actual": actual,
                        "correlationId": data["correlationId"], "requestId": data["audit"]["requestId"],
                        "backendEvidence": calls, "auditVerified": False}
            request.node.evaluation_steps.append(evidence)
            for key, value in actual.items():
                target = expected[key]
                if key == "responseMessage" and "{caseId}" in target:
                    writes = [call for call in calls if call["tool"] == "case.create.v1"]
                    assert len(writes) == 1 and writes[0].get("caseId")
                    target = target.replace("{caseId}", writes[0]["caseId"])
                assert value == target, f'{eval_case["id"]} step {index + 1}: {key}'
            assert set(expected.get("reasonsInclude", [])).issubset(data["policy"]["reasons"])
            assert set(actual["backendCalls"]).issubset(MVP_TOOLS)
            for backend in calls:
                assert backend["claimId"] == expected["entities"]["claimId"]
                if backend["tool"] == "case.create.v1":
                    assert backend["approvalId"]
                    assert backend["approvalId"] == data["policy"]["approvalId"]
            if data["response"]["verification"]:
                assert data["response"]["verification"]["claimId"] == expected["entities"]["claimId"]
            if "caseReplay" in expected:
                writes = [call for call in calls if call["tool"] == "case.create.v1"]
                assert len(writes) == 1
                assert writes[0]["caseReplay"] is expected["caseReplay"]
                if expected["caseReplay"]:
                    assert previous_case == writes[0]["caseId"]
                previous_case = writes[0]["caseId"]
                evidence["caseReplay"] = writes[0]["caseReplay"]

            # Validate the file actually written by the logger and its decision correlation.
            events = [json.loads(line) for line in isolated_mvp_state.read_text(encoding="utf-8").splitlines()]
            assert len(events) == index + 1
            event = events[-1]
            Draft202012Validator(AUDIT_SCHEMA).validate(event)
            assert event["correlationId"] == data["correlationId"] == data["audit"]["correlationId"]
            assert event["requestId"] == data["audit"]["requestId"]
            for key in ("intent", "skill", "policy", "toolCalls"):
                assert event[key] == data[key]
            assert event["outcome"]["responseType"] == data["response"]["responseType"]
            assert event["actor"]["userRole"] == payload["userRole"]
            assert event["actor"]["userIdHash"] != payload["userId"]
            assert payload["message"] not in json.dumps(event)
            for tool_event in event.get("toolCalls", []):
                assert set(tool_event["outputSummary"]).issubset(
                    {"claimId", "caseId", "status", "lastUpdated", "durationMs"})
                assert "description" not in tool_event["inputSummary"]
            evidence["auditVerified"] = True
            evidence["policyReasons"] = data["policy"]["reasons"]
            previous_approval = data["policy"]["approvalId"] or previous_approval
