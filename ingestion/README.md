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

`ingestion/parsers/pdf_parser.py` turns each PDF in `data/raw/` into `data/processed/<name>.json`, a Docling document holding text, headings and tables with their page numbers. A PDF whose JSON file already exists is skipped; `--force` parses it again.

Run these from the repo root:

```bash
uv run python -m ingestion.parsers.pdf_parser                              # all PDFs
uv run python -m ingestion.parsers.pdf_parser --company tcs --fy fy2025    # one report
uv run python -m ingestion.parsers.pdf_parser --company ofss --pages 1-10 --out-dir /tmp/trial   # quick trial
```

Point `--pages` trials at a separate `--out-dir`. A partial file in `data/processed/` would otherwise be skipped by the full run.

Parsing takes about 1-2 s per page on CPU, so all 30 reports (11,241 pages) take roughly 4-8 hours. Run it once (overnight works) and re-run it if it stops; finished reports are skipped. The next steps read the results with `load_parsed("<name>")`.

## Rules

- **Idempotent:** hash each document; skip hashes already loaded. Re-running must add zero duplicates.
- **Metadata on every chunk:** `company`, `fiscal_year`, `section`, `page`, `doc_hash`, `source_url`.
- **Admin-only:** end users never upload documents, which keeps the corpus trusted.
- Never ingest `data/test_corpus/` (poisoned fixtures) into a real environment.
