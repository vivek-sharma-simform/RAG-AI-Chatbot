# Deployment, CI/CD and operations

## Pipeline
```
PR -> ruff/mypy/pytest -> integration (docker compose) -> EVAL GATE -> DeepTeam red team
merge to main -> checks -> scripts/deploy_space.py --code -> the HF Space rebuilds the image
      -> "production" GitHub environment (add required reviewers there for manual approval)
gate fails -> PR blocked
```

## Environments
| Env | Hosting | Langfuse project |
| --- | --- | --- |
| local | docker compose (Qdrant, Postgres) + self-hosted Langfuse (`infra/docker/langfuse.yml`) | finsight-local |
| production | Hugging Face Space `finsight` (Docker, free CPU, sleeps when idle); Qdrant inside the container, restored from the snapshot in the public dataset `finsight-reports`; Neon Postgres (read-only role); Langfuse Cloud | production |

Why not Cloud Run: it needs a billing account, and hosted Qdrant asks for a card; HF Spaces and a
container-local Qdrant stay free (memory: deploy target, 2026-12-15). Visitors bring their own LLM
keys (`REQUIRE_USER_KEYS`), so the demo spends no quota of ours.

## Workflows (`.github/workflows/`)
`ci.yml` (PRs), `deploy.yml` (merge to main -> Space); planned: `eval-gate.yml`, `ingest-cron.yml`. Run the full eval suite nightly and a subset per PR to save free-tier quota.

## Operations
- **First deploy / settings change:** `uv run python -m scripts.publish_tables` (Neon tables + read-only role), upload the PDFs and `scripts/qdrant_snapshot.py export` output to the dataset, then `uv run python -m scripts.deploy_space`.
- **New reports:** re-ingest locally, export a new snapshot, upload it to the dataset, rerun `scripts.deploy_space` (it reads the new checksum) and `scripts.publish_tables`.
- **Rollback:** revert the commit on main (the workflow redeploys), or in the Space's Files tab restore an earlier commit.
- **Health:** `GET /health` (liveness), `GET /ready` (dependencies reachable).
- **Logs:** structured JSON with a request ID.
- **Runbooks:** `docs/runbooks/`, one per failure mode.
- **ADRs:** `docs/adr/`, one per major decision.
