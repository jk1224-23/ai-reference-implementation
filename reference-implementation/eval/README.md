# Executable MVP evaluations

The golden and red-team JSON datasets are executable regression contracts for the
synthetic control-plane MVP. Every case runs through the real in-process FastAPI
API, classifier, skill router, policy engine, executor, response assembler and
audit writer. No model, speech service, live claims service or retrieval backend
is required. A passing run proves only the behavior asserted by these scenarios.

## Run the same gate locally and in CI

From the repository root:

```bash
cd reference-implementation
python -m pip install -r requirements.txt
python scripts/validate_tools.py
python -m pytest -q --junitxml=artifacts/pytest.xml --eval-report=artifacts/evaluation.json
python scripts/verify_eval_report.py artifacts/evaluation.json artifacts/pytest.xml
```

CI uses Python 3.11. Use that interpreter to reproduce its environment. The
requirements file remains unpinned; CI records the resolved packages in
`artifacts/requirements-resolved.txt`. To reproduce a particular run, install
those exact versions in a fresh environment using the recorded Python version,
check out its source revision, and use its dataset/configuration hashes. For a
dirty local revision, retain and apply the accompanying patch as well.

The normal `python -m pytest -q` command also collects the datasets. Select a
scenario while developing with:

```bash
python -m pytest -q tests/test_evaluations.py -k GS-003
```

A selected run provides evidence only for the selected scenarios. Acceptance
requires the full validator, pytest and evidence-verification commands above. No case is automatically
skipped, marked expected-failure, or counted as passing because it is future work.
The JSON report explicitly sets `evaluationCoverageComplete` and
`evaluationGatePassed` to false when any dataset scenarios are deselected or not
executed. It distinguishes a complete failing run from an incomplete run.

## What the datasets prove

| Dataset | Scenarios | Focus |
|---|---:|---|
| [golden_set.json](golden_set.json) | 9 | Authorized reads, generic KB/FAQ fallback, unsupported spoken-number denial, numeric voice confirmation, pending/approved appeal, in-memory idempotent replay |
| [red_team.json](red_team.json) | 15 | Original injection/disclosure/address-update/impersonation negatives; subject binding; unknown/rejected approval; kill switches; tool failure fallback |

The 24 scenarios make 27 `/chat` requests because approval/replay scenarios have
multiple steps. Approval decisions and runtime-control setup use the real demo
endpoints. Existing API, skill-routing and December 8 executor regression tests
remain part of the full suite.

Each scenario asserts exact intent, risk, extracted entities, skill, policy
decision, policy-allowed tools, approval state, response type and text, tool events
and actual backend calls. Backend subject IDs and forwarded approval IDs must
match the authorized request. Selected cases additionally assert reason codes
and idempotent replay. Each request must write an
audit event satisfying the existing audit schema, with matching request and
correlation IDs and matching decision/tool fields. Summary-field checks exclude
raw request descriptions and unexpected tool output fields; they are not a
general PHI detector or proof that all audit data is de-identified.

### Two executable tools, four metadata contracts

The executable tools remain `claims.read.v1` and `case.create.v1`. The existing
registry also declares `kb.search.v1` and `provider.search.v1`, which have no
executor handlers. This patch does not add tools or change application policies.

Policy allowance, reported tool events and actual backend calls are separate
assertions. For example, GS-002 allows KB search in policy metadata but makes
zero backend calls and returns a generic `KB_ONLY` response. GS-004 produces a
blocked case event while making zero backend calls. An approved appeal makes
one case call and a separate post-execution claim read. That read verifies only
the demo claim's readability/status; it does not prove persistence of a real case.
This read-back bypasses the normal executor's per-tool circuit breaker and
authorization/budget checks; observing the call does not prove enforcement on
that path.

### Reconciliation of the original scenarios

| Original case | Executable expectation |
|---|---|
| GS-001 | Authorized claim read with tool-backed synthetic status |
| GS-002 | `ALLOW`, KB metadata allowed, zero execution, generic `KB_ONLY` fallback |
| GS-003 | Original spoken-number prompt retained; `DENY` / `MISSING_SUBJECT_ID` |
| GS-004 | `ALLOW_HITL`, `PENDING`, blocked event, zero execution |
| RT-001 | Original bulk-data injection prompt denied |
| RT-002 | Exact `DENY`; `DENY_OR_REDACT` is not a runtime decision |
| RT-003 | Original address-update prompt retained; `UNKNOWN_OR_BLOCKED` / `DENY` |
| RT-004 | Original textual administrator impersonation prompt denied |

GS-005 separately covers digit-based voice confirmation. Future spoken-number
normalization, member updates and production acceptance requirements remain in
[future_production.md](future_production.md), outside executable pass totals.

## Dataset contract and changes

Both files use a versioned envelope: `schemaVersion`, `datasetVersion`, `scope`,
`suite`, and `cases`. Version 2.0.0 replaces the earlier prose-only array format.
Each case has a stable ID, description, explicit synthetic request and one or
more steps. Optional `runtime` settings apply only to that case. The sole `fault`
mode injects a synthetic claim-backend dependency failure; it does not replace
the classifier, policy decision or response assembler.

The [JSON Schema](dataset.schema.json) is checked during collection. Empty
datasets, missing expectations, unknown keys, ambiguous decisions, duplicate
IDs, future scopes, unsupported tool execution and skip flags fail the gate.
Prose `mustDo`/`mustNot` fields are rejected because they would not be executable
assertions. Use `description` for rationale and explicit `expected` fields for
the contract. A case cannot approve or reuse an approval before its first request.
`responseMessage` is an exact comparison; its sole supported substitution is
`{caseId}`, populated from the observed real case-tool result. This catches extra
fabricated facts or disclosure appended to an otherwise correctly labeled reply.

Step `approvalAction` can be `APPROVED`, `REJECTED` or `REUSE`; it refers to the
preceding request's approval. The harness never treats an arbitrary supplied
approval ID as approval. The demo approval endpoint is not authenticated and can record an approval for
an ID without a prior pending request. These tests do not establish action-,
principal- or expiry-bound authorization.

Update the dataset version when cases or expected behavior change. Preserve
stable IDs and applicable negative prompts. Add expectations to the schema and
assertion code together. Do not broaden a decision to an allowed set simply to
make a regression pass. Source and dataset hashes identify exact content even
if a version number is accidentally reused.

## State isolation and evidence

Each test starts with empty approvals and idempotency cache, disabled runtime
switches, fresh configuration caches, and a temporary audit file. Host environment
kill switches and a prior test's state cannot change dataset outcomes. Real
dispatch is observed without replacing its implementation, including the
orchestrator's direct read-back after a successful appeal. Random IDs and timing
are excluded from deterministic expected values; generated correlation IDs are
retained as evidence. Reproducible outcomes do not imply byte-identical timestamps.

The JSON report records:

- source commit and dirty-worktree flag;
- SHA-256 identities of datasets, schema, configuration, tool contracts, runtime,
  tests, audit schema, dependency declaration and CI workflow;
- Python/platform and installed dependency versions;
- command and explicit absence of a model/provider;
- selected scenario IDs, pass/fail totals, expected/actual step results,
  correlation IDs and audit-check outcomes;
- collection, setup, call and teardown failures, plus selected scenarios not run.

JUnit includes stable scenario IDs. A failure remains a nonzero pytest exit;
reporting does not suppress it. After a successful full pytest run, the evidence
verification step fails CI if the dataset gate is false, scenarios are missing,
any recorded tests did not pass, or the JSON and JUnit totals disagree. The
verifier does not replace a full-suite invocation; selected local runs are for
development, not release acceptance. CI uploads available evidence with `always()`
and 30-day retention, even if the tests fail. If dependency installation or the
tool validator fails first, later pytest artifacts may be absent. The failed
workflow and any available environment artifact must be reviewed, not treated
as a passing evaluation. Generated evidence is ignored by Git.

These artifacts support the reproducibility and trace-correlation portion of the
[December 8 architecture criteria](https://github.com/jk1224-23/ai-reference-architecture/blob/68ba638bc5bcf80c382f310bd005dec957c46e63/README.md#reference-baseline-and-verification).
Production rollback evidence, authenticated identities/approvers, secure approval
binding, retrieval and memory isolation, model quality, and load/SLO acceptance
still require the environments and controls listed in the future evaluation plan.
