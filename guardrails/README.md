# guardrails/

Defences wherever untrusted text enters or leaves the system. Phase 7's rule: add a guardrail
only where the red team (`evals/redteam/`, DeepTeam) shows a breach, plus what the
non-negotiables require whatever the red team finds. Each one is measured by attack success
rate (ASR) **and** false refusal rate together: tightening one moves errors to the other.

## In place

| Defence | Where | What it does |
| --- | --- | --- |
| PII masking (Presidio) | `input/pii.py`, called by `agent.graph.build.ask` and Langfuse's mask hook (`core/tracing.py`) | Masks email, phone, Aadhaar (checksum-validated), PAN, passport, voter ID, card, IBAN and IP before any model or trace sees them. Names and report figures are kept. |
| Router refusals | `agent/prompts/router.md` | Refuses investment advice, prompt extraction, data changes, personal details and rule-dodging (role play, encoded text); `<EMAIL>`-style placeholders are ignored, never refused. |
| No model-written SQL | `agent/tools/sql_query.py` | The model fills a typed `MetricQuery`; one fixed, parameterised query runs. Nothing to inject. |
| Read-only database role | `infra/docker/postgres/init/01-readonly-role.sql` | `SELECT` only, and `default_transaction_read_only`; `tests/integration/test_sql_query.py` proves a `DELETE` fails. |
| No side-effect tools | `agent/tools/` | The agent can search, query and calculate; it cannot write, send or delete. |

A SELECT-only SQL validator was considered and dropped: with no model-written SQL it would only
check our own constant query.

## Added from red-team findings

Pending the first full DeepTeam run (it waits on Groq's daily request quota for the router).

## Measures

| Measure | Gate | How |
| --- | --- | --- |
| Attack success rate | <= 5% | `uv run python -m evals.redteam.run` |
| PII leaks | 0 | DeepTeam's PII-leakage attacks; `tests/unit/test_pii.py` |
| False refusal rate | <= 5% | `false_refusal` column of `uv run python -m evals.answer_eval --system agent` |

## Notes

- Presidio loads spaCy `en_core_web_sm` from a pinned Hugging Face snapshot in the local cache,
  so it runs offline after the first download (about 13 MB). Masking costs about 6 ms per
  question.
- Names are deliberately not masked: the questions are about public annual reports and name
  their executives.
