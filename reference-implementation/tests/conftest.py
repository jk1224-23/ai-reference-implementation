"""Evaluation evidence and per-test isolation; no runtime capability changes."""
from __future__ import annotations

import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from evaluation_support import load_cases, provenance  # noqa: E402


def pytest_addoption(parser):
    parser.addoption("--eval-report", metavar="PATH", help="Write MVP evaluation evidence as JSON")


def pytest_configure(config):
    config._evaluation_results = {}
    config._evaluation_collection_errors = []
    config._evaluation_selected = []
    config._evaluation_deselected = []
    config._evaluation_provenance = provenance(config) if config.getoption("--eval-report") else None


def pytest_collection_finish(session):
    session.config._evaluation_selected = [item.nodeid for item in session.items
                                          if "eval_case" in getattr(item, "fixturenames", [])]


def pytest_deselected(items):
    for item in items:
        if "eval_case" in getattr(item, "fixturenames", []):
            item.config._evaluation_deselected.append(item.nodeid)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    record = item.config._evaluation_results.setdefault(item.nodeid, {"phases": {}})
    record["phases"][report.when] = report.outcome
    if report.failed:
        record.setdefault("failures", []).append({"phase": report.when, "detail": str(report.longrepr)})
    case = getattr(item, "callspec", None)
    case = case.params.get("eval_case") if case else None
    if case:
        record.update({"caseId": case["id"], "suite": case["suite"],
                       "datasetVersion": case["datasetVersion"], "datasetFile": case["datasetFile"],
                       "steps": getattr(item, "evaluation_steps", [])})


@pytest.hookimpl(hookwrapper=True)
def pytest_make_collect_report(collector):
    outcome = yield
    report = outcome.get_result()
    if report.failed:
        collector.config._evaluation_collection_errors.append(
            {"nodeId": report.nodeid, "detail": str(report.longrepr)})


def _outcome(record):
    phases = record["phases"]
    if "failed" in phases.values():
        return "failed"
    if "skipped" in phases.values():
        return "skipped"
    return "passed" if phases.get("call") == "passed" else "not_run"


def pytest_sessionfinish(session, exitstatus):
    destination = session.config.getoption("--eval-report")
    if not destination:
        return
    records = [{"nodeId": node_id, **record, "outcome": _outcome(record)}
               for node_id, record in sorted(session.config._evaluation_results.items())]
    evaluations = [record for record in records if "caseId" in record]
    try:
        expected_ids = {case["id"] for case in load_cases()}
        dataset_error = None
    except (OSError, ValueError) as exc:
        expected_ids, dataset_error = set(), str(exc)
    executed_ids = {record["caseId"] for record in evaluations
                    if record["outcome"] in {"passed", "failed"} and "call" in record["phases"]}
    complete = (bool(expected_ids) and executed_ids == expected_ids
                and not session.config._evaluation_collection_errors
                and not session.config._evaluation_deselected)
    suites = {}
    for suite in ("golden", "red_team"):
        suites[suite] = dict(Counter(record["outcome"] for record in evaluations if record["suite"] == suite))
    report = {
        "reportVersion": "1.0",
        "scope": "synthetic-mvp-control-plane; not production acceptance",
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "exitCode": int(exitstatus),
        "evaluationCoverageComplete": complete,
        "evaluationGatePassed": complete and int(exitstatus) == 0
                                and all(record["outcome"] == "passed" for record in evaluations),
        "expectedEvaluationCount": len(expected_ids),
        "unexecutedCaseIds": sorted(expected_ids - executed_ids),
        "datasetValidationError": dataset_error,
        "provenance": session.config._evaluation_provenance,
        "summary": {"allTests": dict(Counter(record["outcome"] for record in records)),
                    "evaluations": dict(Counter(record["outcome"] for record in evaluations)),
                    "bySuite": suites},
        "selectedEvaluationNodeIds": session.config._evaluation_selected,
        "deselectedEvaluationNodeIds": session.config._evaluation_deselected,
        "notRunEvaluationNodeIds": sorted(set(session.config._evaluation_selected)
                                           - {record["nodeId"] for record in evaluations}),
        "collectionErrors": session.config._evaluation_collection_errors,
        "tests": records,
        "futureProductionEvaluations": "eval/future_production.md (not executed or counted)",
    }
    path = Path(destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")


@pytest.fixture(autouse=True)
def isolated_mvp_state(monkeypatch, tmp_path):
    """Keep tests independent of prior tests, host kill switches and demo logs."""
    from app import audit_logger, demo_data, policy_engine, runtime_controls, skill_router
    from tools import case_create_tool, registry

    for name in ("AI_KB_ONLY_MODE", "AI_HITL_FIRST_MODE", "AI_TOOL_CIRCUIT_BREAKERS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(runtime_controls, "_STATE", {
        "kill_switches": {"kb_only_mode": False, "hitl_first_mode": False, "tool_circuit_breakers": {}},
        "approvals": {}, "lastUpdated": "2026-01-01T00:00:00Z",
    })
    monkeypatch.setattr(case_create_tool, "_IDEMPOTENCY_CACHE", {})
    monkeypatch.setattr(policy_engine, "_policy", None)
    monkeypatch.setattr(policy_engine, "_allowlist", None)
    monkeypatch.setattr(skill_router, "_registry", None)
    monkeypatch.setattr(registry, "_registry", None)
    monkeypatch.setattr(audit_logger, "LOG_PATH", tmp_path / "audit.jsonl")
    demo_data.load_demo_data.cache_clear()
    yield audit_logger.LOG_PATH
    demo_data.load_demo_data.cache_clear()
