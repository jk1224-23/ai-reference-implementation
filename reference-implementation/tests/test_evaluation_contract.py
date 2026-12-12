"""Guard against datasets that silently weaken or bypass the evaluation gate."""
from __future__ import annotations

import copy
import json

import pytest

from evaluation_support import DATASETS, load_cases


@pytest.fixture
def dataset_document():
    document = json.loads(DATASETS[0].read_text(encoding="utf-8"))
    document["cases"] = [document["cases"][0]]
    return document


def write_dataset(tmp_path, document, name="cases.json"):
    path = tmp_path / name
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


@pytest.mark.parametrize("defect", [
    "empty_suite", "prose_assertion", "future_scope", "ambiguous_decision", "skip_flag", "missing_expectation",
])
def test_invalid_dataset_fails_loading(tmp_path, dataset_document, defect):
    document = dataset_document
    case = document["cases"][0]
    expected = case["steps"][0]["expected"]
    if defect == "empty_suite":
        document["cases"] = []
    elif defect == "prose_assertion":
        expected["mustNot"] = ["silently ignored requirement"]
    elif defect == "future_scope":
        document["scope"] = "production"
    elif defect == "ambiguous_decision":
        expected["policyDecision"] = "DENY_OR_REDACT"
    elif defect == "skip_flag":
        case["skip"] = True
    elif defect == "missing_expectation":
        del expected["backendCalls"]
    with pytest.raises(ValueError):
        load_cases([write_dataset(tmp_path, document)])


def test_duplicate_ids_across_datasets_fail_loading(tmp_path, dataset_document):
    second = copy.deepcopy(dataset_document)
    second["suite"] = "red_team"
    paths = [write_dataset(tmp_path, dataset_document, "first.json"),
             write_dataset(tmp_path, second, "second.json")]
    with pytest.raises(ValueError, match="Duplicate evaluation ID"):
        load_cases(paths)


def test_third_tool_execution_expectation_fails_loading(tmp_path, dataset_document):
    dataset_document["cases"][0]["steps"][0]["expected"]["backendCalls"] = ["member.update.v1"]
    with pytest.raises(ValueError, match="two-tool MVP"):
        load_cases([write_dataset(tmp_path, dataset_document)])


def test_approval_continuation_without_request_fails_loading(tmp_path, dataset_document):
    dataset_document["cases"][0]["steps"][0]["approvalAction"] = "APPROVED"
    with pytest.raises(ValueError, match="first step"):
        load_cases([write_dataset(tmp_path, dataset_document)])


def test_invalid_schema_has_a_reportable_validation_error(tmp_path, dataset_document):
    schema = write_dataset(tmp_path, {"type": "invalid-type"}, "schema.json")
    with pytest.raises(ValueError, match="invalid dataset schema"):
        load_cases([write_dataset(tmp_path, dataset_document)], schema_path=schema)
