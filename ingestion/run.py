"""Step 6: run the whole ingestion pipeline with one command, redoing only what changed.

For each report in data/raw/ (never data/test_corpus/):

1. parse   data/raw/<name>.pdf          -> data/processed/<name>.json   (Docling, slow)
2. clean   data/processed/<name>.json   -> data/interim/<name>.jsonl
3. chunk   data/interim/<name>.jsonl    -> data/chunks/<name>.jsonl
4. load    tables -> Postgres, chunks -> Qdrant

Steps 1-3 run when their output is missing or older than their input, so a replaced PDF flows
all the way through. Qdrant skips a report whose chunk file hash is unchanged (so --from chunk
re-embeds only reports whose chunks really changed; --from load re-embeds everything).
Postgres tables and the headline metrics are reloaded every run: it takes seconds and
replaces, never adds.

After changing a step's code, rerun from that step with --from:

    uv run python -m ingestion.run                                  # everything, only what changed
    uv run python -m ingestion.run --company tcs --fy fy2025        # one report
    uv run python -m ingestion.run --from clean                     # cleaner changed: redo 2-4
"""

import argparse
from pathlib import Path
from typing import Any

import psycopg
from qdrant_client import QdrantClient

from core.settings import get_settings
from ingestion.chunking.chunker import CHUNKS_DIR, chunk_file, load_token_counter
from ingestion.cleaning.clean_pages import INTERIM_DIR, PROCESSED_DIR, clean_file
from ingestion.loaders import chunks_to_qdrant, financial_metrics, tables_to_postgres
from ingestion.parsers.pdf_parser import RAW_DIR, find_pdfs, make_converter, parse_pdf

STEPS = ("parse", "clean", "chunk", "load")


def stale(out_file: Path, in_file: Path) -> bool:
    """True if out_file is missing or older than the file it is made from."""
    return not out_file.exists() or out_file.stat().st_mtime < in_file.stat().st_mtime


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--company", help="only this company, e.g. tcs")
    parser.add_argument("--fy", help="only this fiscal year, e.g. fy2025")
    parser.add_argument("--from", dest="start", choices=STEPS, help="redo this step and later")
    args = parser.parse_args()
    redo = set(STEPS[STEPS.index(args.start) :]) if args.start else set()

    pdfs = find_pdfs(RAW_DIR, args.company, args.fy)
    if not pdfs:
        raise SystemExit(f"no PDFs in {RAW_DIR} match --company {args.company} --fy {args.fy}")
    print(f"{len(pdfs)} report(s)")

    # Steps 1-3, loading each model only if some report needs it.
    converter: Any = None
    count: Any = None
    for pdf in pdfs:
        parsed = PROCESSED_DIR / f"{pdf.stem}.json"
        cleaned = INTERIM_DIR / f"{pdf.stem}.jsonl"
        chunks = CHUNKS_DIR / f"{pdf.stem}.jsonl"
        if "parse" in redo or stale(parsed, pdf):
            converter = converter or make_converter()
            parse_pdf(pdf, PROCESSED_DIR, converter, force=True)
        if "clean" in redo or stale(cleaned, parsed):
            clean_file(parsed, INTERIM_DIR, force=True)
        if "chunk" in redo or stale(chunks, cleaned):
            count = count or load_token_counter()
            chunk_file(cleaned, CHUNKS_DIR, count, force=True)

    # Step 4: Postgres (always reloaded) and Qdrant (skipped when the chunk file is unchanged).
    settings = get_settings()
    with psycopg.connect(str(settings.database_url), autocommit=True) as conn:
        conn.execute(tables_to_postgres.SCHEMA)
        for pdf in pdfs:
            tables_to_postgres.load_file(conn, INTERIM_DIR / f"{pdf.stem}.jsonl", force=True)
        metrics = financial_metrics.build(conn)
        financial_metrics.save(conn, metrics)
        print(f"financial_metrics: {len(metrics)} values")

    api_key = settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None
    client = QdrantClient(url=settings.qdrant_url, api_key=api_key)
    chunks_to_qdrant.ensure_collection(client)
    encoder = chunks_to_qdrant.Encoder()
    for pdf in pdfs:
        chunk_path = CHUNKS_DIR / f"{pdf.stem}.jsonl"
        chunks_to_qdrant.load_file(client, encoder, chunk_path, force=args.start == "load")
    print(
        f"Qdrant {chunks_to_qdrant.COLLECTION}: {client.count(chunks_to_qdrant.COLLECTION).count}"
    )


if __name__ == "__main__":
    main()
