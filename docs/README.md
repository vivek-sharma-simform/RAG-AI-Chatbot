# docs/

| Folder | Contents |
| --- | --- |
| `adr/` | Architecture decision records, one per major choice (`0001-qdrant-over-pgvector.md`) |
| `runbooks/` | One page per failure mode: first checks, mitigation, rollback |

## ADR template

```markdown
# NNNN: Title
Date: YYYY-MM-DD   Status: proposed | accepted | superseded
## Context
## Decision
## Consequences
```

## Runbooks to write

- LLM provider down or rate-limited
- Vector DB unreachable
- Judge score drift
- Injection attempt spike
- Cost budget exceeded
