# .github/workflows/

| Workflow | Trigger | Steps |
| --- | --- | --- |
| `ci.yml` | pull request | ruff, mypy, unit tests, integration tests, gitleaks |
| `eval-gate.yml` | pull request | golden set + LLM judges; fail if any gate fails or any metric drops more than 3% vs `main`; promptfoo red team |
| `deploy.yml` | push to `main` | build image -> GHCR -> Cloud Run staging -> smoke tests -> manual approval -> production |
| `ingest-cron.yml` | schedule | idempotent ingestion of new reports |

Run the full eval suite nightly and a smaller subset on each PR, to stay inside free-tier rate limits.
