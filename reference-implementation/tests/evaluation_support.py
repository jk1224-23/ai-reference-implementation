"""Strict dataset loading and reproducibility metadata for the local MVP."""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
import platform
import subprocess
import sys
from pathlib import Path

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
DATASETS = (ROOT / "eval/golden_set.json", ROOT / "eval/red_team.json")
SCHEMA = ROOT / "eval/dataset.schema.json"
MVP_TOOLS = {"claims.read.v1", "case.create.v1"}


def load_cases(paths=DATASETS, schema_path=SCHEMA):
    """Fail collection on malformed data; never silently skip a scenario."""
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise ValueError(f"{schema_path.name}: invalid dataset schema: {exc.message}") from exc
    validator = Draft202012Validator(schema)
    cases, seen = [], set()
    for path in paths:
        document = json.loads(path.read_text(encoding="utf-8"))
        errors = sorted(validator.iter_errors(document), key=lambda e: str(e.json_path))
        if errors:
            error = errors[0]
            raise ValueError(f"{path.name}:{error.json_path}: {error.message}")
        for case in document["cases"]:
            case_id = case["id"]
            if case_id in seen:
                raise ValueError(f"Duplicate evaluation ID: {case_id}")
            seen.add(case_id)
            if case["steps"][0].get("approvalAction"):
                raise ValueError(f"{case_id}: first step cannot reuse an approval")
            for step in case["steps"]:
                expected = step["expected"]
                executable = set(expected["backendCalls"])
                executable.update(event["tool"] for event in expected["toolEvents"])
                if not executable.issubset(MVP_TOOLS):
                    raise ValueError(f"{case_id}: execution expectation exceeds the two-tool MVP")
            cases.append({**case, "suite": document["suite"],
                          "datasetVersion": document["datasetVersion"],
                          "datasetFile": path.name})
    if not cases:
        raise ValueError("No executable evaluation cases")
    return cases


def _git(*args):
    try:
        result = subprocess.run(["git", *args], cwd=REPO, text=True,
                                capture_output=True, check=True, timeout=10)
        return result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None


def provenance(config):
    """Hash actual working files, including an uncommitted review patch."""
    paths = {ROOT / "api.py", ROOT / "requirements.txt", REPO / ".github/workflows/ci.yml"}
    for folder in ("app", "tools", "config", "eval", "tests", "data", "standards", "scripts"):
        paths.update(path for path in (ROOT / folder).rglob("*")
                     if path.is_file() and path.suffix in {".py", ".json", ".yaml", ".md"}
                     and "__pycache__" not in path.parts)
    paths.add(ROOT / "logs/audit_event_schema.json")
    hashes = {path.relative_to(REPO).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
              for path in sorted(paths) if path.is_file()}
    packages = {dist.metadata["Name"]: dist.version
                for dist in importlib.metadata.distributions() if dist.metadata["Name"]}
    status = _git("status", "--porcelain", "--untracked-files=all")
    return {
        "gitCommit": _git("rev-parse", "HEAD"),
        "gitDirty": bool(status) if status is not None else None,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "dependencies": dict(sorted(packages.items())),
        "command": [sys.executable, "-m", "pytest", *map(str, config.invocation_params.args)],
        "model": {"provider": None, "model": None, "classifier": "deterministic-keyword-demo"},
        "fileSha256": hashes,
        "contentFingerprint": hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest(),
    }
