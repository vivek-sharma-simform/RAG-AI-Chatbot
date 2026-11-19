"""Parse the PDFs in data/raw/ into data/processed/ (ingestion step 1).

uv run python -m ingestion.parse                          # every PDF not yet parsed
uv run python -m ingestion.parse --company tcs --fy fy2025
uv run python -m ingestion.parse --pages 1-20 --company ofss   # quick trial on a few pages
uv run python -m ingestion.parse --force                  # re-parse even if cached
uv run python -m ingestion.parse --status                 # list what is cached
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from ingestion.parsers.pdf_parser import ParseOptions, parse_pdf, summarise

REPO_ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = REPO_ROOT / "data" / "raw"
PROCESSED_DIR = REPO_ROOT / "data" / "processed"
TEST_CORPUS = REPO_ROOT / "data" / "test_corpus"

log = logging.getLogger("ingestion.parse")


def select_pdfs(raw_dir: Path, company: str | None = None, fy: str | None = None) -> list[Path]:
    """PDFs named <company>_<doctype>_<fy>.pdf, optionally filtered by company and year."""
    if raw_dir.resolve() == TEST_CORPUS.resolve():
        raise ValueError("refusing to ingest data/test_corpus/ (poisoned fixtures)")
    pdfs = []
    for pdf in sorted(raw_dir.glob("*.pdf")):
        parts = pdf.stem.split("_")
        if len(parts) != 3:
            log.warning("skipping %s: name is not <company>_<doctype>_<fy>.pdf", pdf.name)
            continue
        if company and parts[0] != company.lower():
            continue
        if fy and parts[2] != fy.lower():
            continue
        pdfs.append(pdf)
    return pdfs


def parse_page_range(value: str) -> tuple[int, int]:
    first, _, last = value.partition("-")
    try:
        start, end = int(first), int(last or first)
    except ValueError:
        raise argparse.ArgumentTypeError("use FIRST-LAST, e.g. 1-20") from None
    if not 1 <= start <= end:
        raise argparse.ArgumentTypeError("pages are 1-based and FIRST must be <= LAST")
    return start, end


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Parse PDFs with Docling (ingestion step 1).")
    parser.add_argument("--raw-dir", type=Path, default=RAW_DIR)
    parser.add_argument("--processed-dir", type=Path, default=PROCESSED_DIR)
    parser.add_argument("--company", help="company slug, e.g. tcs")
    parser.add_argument("--fy", help="fiscal year, e.g. fy2025")
    parser.add_argument("--pages", type=parse_page_range, help="only these pages, e.g. 1-20")
    parser.add_argument("--fast-tables", action="store_true", help="TableFormer FAST mode")
    parser.add_argument("--ocr", action="store_true", help="enable OCR (only for scanned PDFs)")
    parser.add_argument("--force", action="store_true", help="re-parse even if cached")
    parser.add_argument("--status", action="store_true", help="list cached documents and exit")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    if args.status:
        rows = summarise(args.processed_dir)
        for row in rows:
            name, status = row["source_file"], row["status"]
            print(f"{name:45} {status:16} {row['num_pages']:>4} pp {row['seconds']:>7.0f}s")
        print(f"{len(rows)} parsed")
        return 0

    pdfs = select_pdfs(args.raw_dir, args.company, args.fy)
    if not pdfs:
        log.error("no PDFs matched in %s", args.raw_dir)
        return 1

    options = ParseOptions(
        do_ocr=args.ocr,
        table_mode="fast" if args.fast_tables else "accurate",
        page_range=args.pages,
    )
    counts = {"parsed": 0, "cached": 0, "failed": 0}
    for i, pdf in enumerate(pdfs, 1):
        log.info("[%d/%d] %s", i, len(pdfs), pdf.name)
        try:
            counts[parse_pdf(pdf, args.processed_dir, options, force=args.force)] += 1
        except Exception:
            counts["failed"] += 1
            log.exception("failed to parse %s", pdf.name)  # keep going with the rest

    log.info("done: %(parsed)d parsed, %(cached)d cached, %(failed)d failed", counts)
    return 1 if counts["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
