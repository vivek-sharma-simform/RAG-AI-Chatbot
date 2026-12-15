#!/usr/bin/env bash
# Writes infra/docker/.env.langfuse with random secrets for the local Langfuse stack, once.
# The file is git-ignored (.env.*). Copy its LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY into
# the project's .env, with LANGFUSE_HOST=http://localhost:3000.
set -euo pipefail
out="$(dirname "$0")/.env.langfuse"
if [[ -e "$out" ]]; then
  echo "$out exists; not overwriting (its keys are already in Langfuse's database)" >&2
  exit 0
fi
hex() { openssl rand -hex "$1"; }
umask 077
cat > "$out" <<END
POSTGRES_PASSWORD=$(hex 16)
CLICKHOUSE_PASSWORD=$(hex 16)
MINIO_ROOT_PASSWORD=$(hex 16)
REDIS_AUTH=$(hex 16)
SALT=$(hex 16)
ENCRYPTION_KEY=$(hex 32)
NEXTAUTH_SECRET=$(hex 32)
LANGFUSE_PUBLIC_KEY=pk-lf-$(hex 16)
LANGFUSE_SECRET_KEY=sk-lf-$(hex 16)
LANGFUSE_ADMIN_PASSWORD=$(hex 12)
END
echo "wrote $out"
