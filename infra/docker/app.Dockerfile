# FinSight serving image: the API and the UI (no ingestion or eval packages, no torch).
#   docker build -f infra/docker/app.Dockerfile -t finsight-app .
#   (behind a TLS-inspecting network add: --secret id=host_ca,src=/etc/ssl/certs/ca-certificates.crt)
# Run both in one container (default CMD), or one per container with an explicit command
# (infra/docker/docker-compose.yml, profile "app").
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /usr/local/bin/uv

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    FASTEMBED_CACHE_PATH=/models/fastembed \
    HF_HOME=/models/huggingface \
    PRESIDIO_DEVICE=cpu \
    LITELLM_LOCAL_MODEL_COST_MAP=True

# Hugging Face Spaces runs containers as uid 1000; use the same user everywhere.
RUN useradd --create-home --uid 1000 app && mkdir -p /app /models /opt/venv \
    && chown -R app:app /app /models /opt/venv
USER app
WORKDIR /app

# Dependencies first, so code changes don't reinstall them. Only [project] dependencies:
# the ingest, eval and dev groups stay out of the image.
COPY --chown=app:app pyproject.toml uv.lock ./
RUN uv sync --locked --no-default-groups --no-install-project && rm -rf /home/app/.cache/uv

# Bake the models in before copying the code, so code changes don't re-download ~1 GB.
COPY --chown=app:app scripts/prefetch_models.py /tmp/prefetch_models.py
# HF_HUB_DISABLE_XET: plain HTTPS downloads; the Xet transfer service fails behind some networks.
# host_ca (optional build secret): the build machine's CA bundle, for networks that inspect
# TLS with their own certificate authority. Used for this download only, never stored.
RUN --mount=type=secret,id=host_ca,uid=1000,required=false \
    if [ -s /run/secrets/host_ca ]; then \
      export SSL_CERT_FILE=/run/secrets/host_ca REQUESTS_CA_BUNDLE=/run/secrets/host_ca; fi; \
    HF_HUB_DISABLE_XET=1 python /tmp/prefetch_models.py
# Qdrant itself, for hosts without a Qdrant service (Hugging Face Spaces): the same version as
# local, started by start.sh when QDRANT_SNAPSHOT_URL is set, loading the collection from it.
COPY --from=qdrant/qdrant:v1.19.2 /qdrant/qdrant /usr/local/bin/qdrant
COPY --from=qdrant/qdrant:v1.19.2 /lib/x86_64-linux-gnu/libunwind* /lib/x86_64-linux-gnu/
ENV QDRANT__SERVICE__HOST=127.0.0.1 \
    QDRANT__STORAGE__STORAGE_PATH=/tmp/qdrant/storage \
    QDRANT__STORAGE__SNAPSHOTS_PATH=/tmp/qdrant/snapshots \
    QDRANT__TELEMETRY_DISABLED=true

COPY --chown=app:app . .

# A running server never downloads anything.
ENV HF_HUB_OFFLINE=1 \
    REQUIRE_USER_KEYS=true \
    API_URL=http://127.0.0.1:8000

EXPOSE 7860 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"API_PORT\", 8000)}/health')"
CMD ["infra/docker/start.sh"]
