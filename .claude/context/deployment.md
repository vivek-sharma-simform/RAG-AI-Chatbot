# Deployment, CI/CD and operations

## Pipeline
```
PR -> ruff/mypy/pytest -> integration (docker compose) -> EVAL GATE -> DeepTeam red team
merge to main -> Streamlit Community Cloud redeploys the app from main (it watches the branch)
gate fails -> PR blocked
```

## Environments
| Env | Hosting | Langfuse project |
| --- | --- | --- |
| local | docker compose (Qdrant, Postgres) + self-hosted Langfuse (`infra/docker/langfuse.yml`) | finsight-local |
| production | Streamlit Community Cloud (free, no card; runs `streamlit run ui/app.py` from GitHub). With `FINSIGHT_EMBEDDED=1`, `ui/cloud.py` starts the models, Qdrant (pinned binary, restored from the snapshot in the public HF dataset `finsight-reports`) and the API on the same machine. Neon Postgres (read-only role); Langfuse Cloud | production |

Why this host: HF Spaces stopped running Docker/Gradio Spaces on free accounts (about July 2026;
our Space was refused with 402), Cloud Run and Oracle need a card, and free 512 MB hosts are too
small (the app needs ~1.2 GB). Visitors bring their own LLM keys (`REQUIRE_USER_KEYS`), so the
demo spends no quota of ours. The Docker image (`infra/docker/app.Dockerfile`) still runs the
same app on any container host.

## Workflows (`.github/workflows/`)
`ci.yml` (PRs and merges; branch protection keeps main green, and Streamlit deploys main); planned: `eval-gate.yml`, `ingest-cron.yml`. Run the full eval suite nightly and a subset per PR to save free-tier quota.

## Operations
- **First deploy:** `uv run python -m scripts.publish_tables` (Neon tables + read-only role); upload the PDFs and the `scripts/qdrant_snapshot.py export` output to the dataset; on share.streamlit.io create the app (repo, branch `main`, file `ui/app.py`, Python 3.12) and paste the secrets (see `infra/README.md`).
- **New reports:** re-ingest locally, export a new snapshot, upload it to the dataset, update `QDRANT_SNAPSHOT_SHA256` in the app's secrets, rerun `scripts.publish_tables`, reboot the app.
- **Dependencies:** Streamlit installs `ui/requirements.txt` (`uv export`, checked against `uv.lock` by a unit test).
- **Rollback:** revert the commit on main; Streamlit redeploys it.
- **Health:** `GET /health` (liveness), `GET /ready` (dependencies reachable).
- **Logs:** structured JSON with a request ID.
- **Runbooks:** `docs/runbooks/`, one per failure mode.
- **ADRs:** `docs/adr/`, one per major decision.
