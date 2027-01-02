"""Fail the release check when JSON/JUnit evidence is incomplete or nonpassing."""
from __future__ import annotations

import argparse
import json
import xml.etree.ElementTree as ET
from pathlib import Path


def verify(report_path: Path, junit_path: Path) -> tuple[int, int]:
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if (
        report["reportVersion"] != "1.0"
        or report["exitCode"] != 0
        or report["evaluationCoverageComplete"] is not True
        or report["evaluationGatePassed"] is not True
        or report["datasetValidationError"] is not None
        or any(report[key] for key in (
            "collectionErrors", "deselectedEvaluationNodeIds",
            "notRunEvaluationNodeIds", "unexecutedCaseIds",
        ))
    ):
        raise ValueError("Evaluation coverage is incomplete or the gate failed")

    tests = report["tests"]
    count = len(tests)
    expected = report["expectedEvaluationCount"]
    evaluations = [test for test in tests if "caseId" in test]
    if (
        type(expected) is not int or expected <= 0
        or len(evaluations) != expected
        or len({test["caseId"] for test in evaluations}) != expected
        or report["summary"]["evaluations"] != {"passed": expected}
        or report["summary"]["allTests"] != {"passed": count}
        or any(test["outcome"] != "passed" for test in tests)
    ):
        raise ValueError("Reported test counts or outcomes are incomplete or nonpassing")

    root = ET.parse(junit_path).getroot()
    suites = [root] if root.tag == "testsuite" else root.findall(".//testsuite")
    totals = {key: sum(int(suite.attrib[key]) for suite in suites)
              for key in ("tests", "errors", "failures", "skipped")}
    if totals != {"tests": count, "errors": 0, "failures": 0, "skipped": 0}:
        raise ValueError("JUnit results disagree with the passing JSON evidence")
    return count, expected


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("junit", type=Path)
    args = parser.parse_args()
    try:
        total, evaluations = verify(args.report, args.junit)
    except (OSError, ValueError, KeyError, TypeError, ET.ParseError) as exc:
        raise SystemExit(f"Evaluation evidence gate FAILED: {exc}") from exc
    print(f"Evaluation evidence gate PASSED: {total} tests, {evaluations} scenarios")


if __name__ == "__main__":
    main()
