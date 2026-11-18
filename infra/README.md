# infra/

| Folder | Contents |
| --- | --- |
| `docker/` | `Dockerfile` for the API, and `docker-compose.yml` for the local stack (Qdrant, Postgres; Langfuse is added in Phase 5, use Langfuse Cloud until then) |
| `terraform/` | Optional: Cloud Run services, secrets and service accounts |

## Environments

| Env | Hosting | Trigger |
| --- | --- | --- |
| local | docker compose | manual |
| staging | Cloud Run (scale to zero) | every merge to `main` |
| production | Cloud Run (scale to zero) | manual approval after staging smoke tests |

Roll back by shifting Cloud Run traffic to the previous revision.
