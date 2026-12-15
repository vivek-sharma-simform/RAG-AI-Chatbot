# infra/

| Folder | Contents |
| --- | --- |
| `docker/` | `docker-compose.yml` for the local stack (Qdrant, Postgres; the app with `--profile app`), `app.Dockerfile` for the serving image (API + UI), `start.sh` to run both in one container, and `langfuse.yml` for self-hosted Langfuse (its own compose project; secrets from `langfuse-secrets.sh`) |
| `terraform/` | Optional, unused by the current deploy (HF Spaces): Cloud Run services, secrets and service accounts |

## Environments

| Env | Hosting | Trigger |
| --- | --- | --- |
| local | docker compose | manual |
| production | Hugging Face Space (`scripts/deploy_space.py`), Neon, Langfuse Cloud | every merge to `main` (`.github/workflows/deploy.yml`) |

Roll back by reverting on `main`; see `.claude/context/deployment.md` for the runbook.

## The serving image

`infra/docker/app.Dockerfile` builds one image for the API and the UI:

- Only the `[project]` dependencies: the `ingest` (docling, torch), `eval` (ragas) and `dev` groups stay out, and Presidio is told to skip its GPU probe (`PRESIDIO_DEVICE=cpu`), so there is no torch in the image.
- The models (embeddings, BM25, reranker, spaCy) are downloaded at build time by `scripts/prefetch_models.py`; then `HF_HUB_OFFLINE=1` stops any download at runtime.
- Runs as uid 1000 (what Hugging Face Spaces expects). The default command starts both processes (`start.sh`: API on localhost, UI on `$PORT`, default 7860); compose runs them as two containers.

```bash
docker compose -f infra/docker/docker-compose.yml --profile app up -d --build
# UI http://localhost:8510, API http://localhost:8010/docs
```

Inside containers the API reaches Qdrant and Postgres by service name and Langfuse at `host.docker.internal`; `PUBLIC_API_URL` (source PDF links; `SOURCES_URL` overrides the PDF base, e.g. a public dataset) and `LANGFUSE_UI_URL` (trace links) give the addresses a browser can open.

## Hugging Face Space (production)

One container, one public port. With `QDRANT_SNAPSHOT_URL` set, `start.sh` also runs Qdrant inside the container: `scripts/qdrant_snapshot.py restore` downloads the snapshot (Python, so it trusts the system certificates and shows progress), checks `QDRANT_SNAPSHOT_SHA256`, and uploads it to that Qdrant (about a minute on HF's network; the Space sleeps when idle and does this again on wake-up).

| Piece | Where | Set by |
| --- | --- | --- |
| Code + Dockerfile | Space `<user>/finsight` (it builds the image) | `scripts/deploy_space.py`, then `.github/workflows/deploy.yml` on each merge to `main` |
| PDFs + Qdrant snapshot | public dataset `<user>/finsight-reports` (`pdfs/`, `snapshots/`) | upload once; again after re-ingesting |
| Financial tables | Neon Postgres; the app connects as `finsight_ro` (read-only) | `scripts/publish_tables.py` |
| Traces | Langfuse Cloud | Space secrets |
| LLM keys | each visitor's own (`REQUIRE_USER_KEYS=true`) | the UI sidebar |

```bash
uv run python -m scripts.qdrant_snapshot export   # local Qdrant -> data/snapshots/
uv run python -m scripts.publish_tables           # tables -> Neon, read-only role -> .env
uv run python -m scripts.deploy_space             # code, secrets, variables -> the Space
```

Run the same container locally (host networking where Docker's default network has no internet; the internal ports move so they don't clash with the local stack):

```bash
docker run --rm --network host -e PORT=7861 -e API_PORT=8011 \
  -e QDRANT__SERVICE__HTTP_PORT=6343 -e QDRANT__SERVICE__GRPC_PORT=6344 \
  --env-file space.env finsight-app:dev     # space.env: the Space's secrets and variables
```
