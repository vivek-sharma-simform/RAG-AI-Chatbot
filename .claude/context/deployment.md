# Deployment, CI/CD and operations

## Pipeline
```
PR -> ruff/mypy/pytest -> integration (docker compose) -> EVAL GATE -> promptfoo red team
merge -> build Docker image -> push GHCR -> Cloud Run staging -> smoke tests
      -> MANUAL APPROVAL -> Cloud Run production -> monitor
gate fails -> PR blocked
```

## Environments
| Env | Hosting | Langfuse project |
| --- | --- | --- |
| local | docker compose (Qdrant, Postgres) + self-hosted Langfuse (`infra/docker/langfuse.yml`) | finsight-local |
| staging | Cloud Run, scale to zero | staging |
| production | Cloud Run, scale to zero | production |

## Workflows (`.github/workflows/`)
`ci.yml`, `eval-gate.yml`, `deploy.yml`, `ingest-cron.yml`. Run the full eval suite nightly and a subset per PR to save free-tier quota.

## Operations
- **Rollback:** shift Cloud Run traffic to the previous revision.
- **Health:** `GET /health` (liveness), `GET /ready` (dependencies reachable).
- **Logs:** structured JSON with a request ID.
- **Runbooks:** `docs/runbooks/`, one per failure mode.
- **ADRs:** `docs/adr/`, one per major decision.
