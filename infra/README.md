# infra/

| Folder | Contents |
| --- | --- |
| `docker/` | `docker-compose.yml` for the local stack (Qdrant, Postgres; the app with `--profile app`), `app.Dockerfile` for the serving image (API + UI), `start.sh` to run both in one container, and `langfuse.yml` for self-hosted Langfuse (its own compose project; secrets from `langfuse-secrets.sh`) |
| `terraform/` | Optional, unused by the current deploy (Streamlit Community Cloud): Cloud Run services, secrets and service accounts |

## Environments

| Env | Hosting | Trigger |
| --- | --- | --- |
| local | docker compose | manual |
| production | Streamlit Community Cloud (`ui/cloud.py` starts the back end), Neon, Langfuse Cloud | every merge to `main` (Streamlit watches the branch) |

Roll back by reverting on `main`; see `.claude/context/deployment.md` for the runbook.

## The serving image

`infra/docker/app.Dockerfile` builds one image for the API and the UI:

- Only the `[project]` dependencies: the `ingest` (docling, torch), `eval` (ragas) and `dev` groups stay out, and Presidio is told to skip its GPU probe (`PRESIDIO_DEVICE=cpu`), so there is no torch in the image.
- The models (embeddings, BM25, reranker, spaCy) are downloaded at build time by `scripts/prefetch_models.py`; then `HF_HUB_OFFLINE=1` stops any download at runtime.
- Runs as uid 1000 (what most container hosts expect). The default command starts both processes (`start.sh`: API on localhost, UI on `$PORT`, default 7860); compose runs them as two containers.

```bash
docker compose -f infra/docker/docker-compose.yml --profile app up -d --build
# UI http://localhost:8510, API http://localhost:8010/docs
```

Inside containers the API reaches Qdrant and Postgres by service name and Langfuse at `host.docker.internal`; `PUBLIC_API_URL` (source PDF links; `SOURCES_URL` overrides the PDF base, e.g. a public dataset) and `LANGFUSE_UI_URL` (trace links) give the addresses a browser can open.

## Streamlit Community Cloud (production)

Streamlit runs `streamlit run ui/app.py` from the GitHub repo, installing `ui/requirements.txt` (it takes precedence over the root `uv.lock`, so no torch or eval packages). With `FINSIGHT_EMBEDDED=1`, the first page load after a start or a nap runs `ui/cloud.py` once, behind a "waking up" spinner:

1. downloads the models (`scripts/prefetch_models.py`, in a child process);
2. downloads Qdrant v1.19.2 (static binary, checksum pinned), runs it on localhost and restores the index from the snapshot (`scripts/qdrant_snapshot.py restore`: downloaded in Python, SHA-256 checked);
3. starts the API on localhost; the UI talks to it as anywhere else.

| Piece | Where | Set by |
| --- | --- | --- |
| App | share.streamlit.io: repo, branch `main`, file `ui/app.py`, Python 3.12 | redeploys on every push to `main` |
| PDFs + Qdrant snapshot | public HF dataset `<user>/finsight-reports` (`pdfs/`, `snapshots/`) | upload once; again after re-ingesting |
| Financial tables | Neon Postgres; the app connects as `finsight_ro` (read-only) | `scripts/publish_tables.py` |
| Traces | Langfuse Cloud | app secrets |
| LLM keys | each visitor's own (`REQUIRE_USER_KEYS=true`) | the UI sidebar |

App secrets (Streamlit's Settings -> Secrets, TOML; root keys become environment variables): `FINSIGHT_EMBEDDED = "1"`, `REQUIRE_USER_KEYS = "true"`, `DATABASE_URL_READONLY` (Neon, read-only role), `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST`, `QDRANT_SNAPSHOT_URL`, `QDRANT_SNAPSHOT_SHA256`, `SOURCES_URL` (the dataset's `pdfs/` folder).

```bash
uv run python -m scripts.qdrant_snapshot export   # local Qdrant -> data/snapshots/, prints the SHA-256
uv run python -m scripts.publish_tables           # tables -> Neon, read-only role -> .env
uv export --no-default-groups --no-hashes --no-emit-project --no-header \
  --format requirements-txt -o ui/requirements.txt   # after changing dependencies
```

The same back end also runs as one container (`start.sh`, for container hosts). Locally, with host networking where Docker's default network has no internet, move its internal ports so they don't clash with the local stack:

```bash
docker run --rm --network host -e PORT=7861 -e API_PORT=8011 \
  -e QDRANT__SERVICE__HTTP_PORT=6343 -e QDRANT__SERVICE__GRPC_PORT=6344 \
  --env-file cloud.env finsight-app:dev     # cloud.env: the same settings as the app secrets
```
