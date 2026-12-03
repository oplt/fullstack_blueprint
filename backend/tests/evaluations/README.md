# Deterministic AI evaluation suites

These suites are contract and fixture evaluations. They run offline without
provider credentials and verify security, reconciliation and capability
eligibility. They **do not** measure live model accuracy.

## Assistant

`assistant/cases.json` describes capability cases from the release dataset:
direct answers, document retrieval, project reads, mutations requiring
approval, mixed requests and destructive operations that must be blocked.

`assistant/evaluation.py` verifies:

- Every expected capability is registered.
- Mutating capabilities have the required side-effect and approval policy.
- Destructive administration/delete capabilities are not exposed.

Run:

```bash
backend/.venv/bin/python -m pytest backend/tests/evaluations/assistant -q
```

## Meetings

`meetings/cases.json` describes deterministic reconciliation fixtures:
superseded decisions, accepted/rejected commitments and ambiguous deadlines.

`meetings/evaluation.py` verifies decision status accuracy, action eligibility,
evidence validity and deadline review behavior against those fixtures.

Run:

```bash
backend/.venv/bin/python -m pytest backend/tests/evaluations/meetings -q
```

## Memory

`memory/cases.json` labels exact-identifier and preference retrieval in English,
Dutch, French and Turkish. `memory/evaluation.py` runs the real ranking code on
fixture candidates and reports Recall@5/10, MRR and nDCG@10. The suite does not
call a model, embedding provider or database, so its scores measure ranking
behavior on the fixture set only. Source authorization, extraction accuracy,
end-to-end latency and costs need separate integration and live evaluations.

Run:

```bash
backend/.venv/bin/python -m pytest backend/tests/evaluations/memory -q
```

## Live model metrics

Release targets such as assistant capability-selection accuracy and meeting
decision/action precision must be measured with a configured provider and
representative labeled datasets. Do not report those metrics from these
deterministic suites. Provider-independent security controls remain enforced
even when model output is inaccurate or malicious.
