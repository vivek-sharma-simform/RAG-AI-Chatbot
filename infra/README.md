# infra/

| Folder | Contents |
| --- | --- |
| `docker/` | `Dockerfile` for the API, `docker-compose.yml` for the local stack (Qdrant, Postgres), and `langfuse.yml` for self-hosted Langfuse (its own compose project; secrets from `langfuse-secrets.sh`) |
| `terraform/` | Optional: Cloud Run services, secrets and service accounts |

## Environments

| Env | Hosting | Trigger |
| --- | --- | --- |
| local | docker compose | manual |
| staging | Cloud Run (scale to zero) | every merge to `main` |
| production | Cloud Run (scale to zero) | manual approval after staging smoke tests |

Roll back by shifting Cloud Run traffic to the previous revision.
