# ingestion/

Offline pipeline that turns annual-report PDFs into searchable data. Runs on demand and as a GitHub Actions cron job.

```
data/raw/*.pdf -> parsers/ (Docling) -> chunking/ -> embed -> loaders/
                                                         ├── text chunks -> Qdrant (vectors + metadata)
                                                         └── tables      -> Postgres (structured rows)
```

| Folder | Responsibility |
| --- | --- |
| `parsers/` | Layout-aware PDF parsing with Docling; separate text sections from tables |
| `chunking/` | Fixed, recursive, semantic and parent-document strategies (compare them with evals) |
| `loaders/` | Write chunks to Qdrant and tables to Postgres |

## Rules

- **Idempotent:** hash each document; skip hashes already loaded. Re-running must add zero duplicates.
- **Metadata on every chunk:** `company`, `fiscal_year`, `section`, `page`, `doc_hash`, `source_url`.
- **Admin-only:** end users never upload documents, which keeps the corpus trusted.
- Never ingest `data/test_corpus/` (poisoned fixtures) into a real environment.
