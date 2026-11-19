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

## Step 1: parse (built)

```bash
uv run python -m ingestion.parse --company ofss --fy fy2025 --pages 1-10   # quick trial
uv run python -m ingestion.parse                                          # all of data/raw/
uv run python -m ingestion.parse --status                                 # what is cached
```

Each PDF becomes `data/processed/<stem>.docling.json` (the full DoclingDocument with page numbers and tables) and `<stem>.meta.json` (hash, Docling version, options, timing). A PDF is parsed again only when its sha256, the Docling version or the options change, or with `--force`. OCR is off because the reports are digital PDFs, and tables use TableFormer's accurate mode.

On CPU, parsing runs at about 1.2–1.7 s per page, so the full corpus (about 11,000 pages) takes several hours. Run it once (overnight works) and let the cache carry the later steps. Load a cached document with `ingestion.parsers.pdf_parser.load_parsed(stem, dir)`.

## Rules

- **Idempotent:** hash each document; skip hashes already loaded. Re-running must add zero duplicates.
- **Metadata on every chunk:** `company`, `fiscal_year`, `section`, `page`, `doc_hash`, `source_url`.
- **Admin-only:** end users never upload documents, which keeps the corpus trusted.
- Never ingest `data/test_corpus/` (poisoned fixtures) into a real environment.
