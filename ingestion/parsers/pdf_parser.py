"""Ingestion step 1: turn each PDF in data/raw/ into a Docling JSON file in data/processed/.

Parsing is slow (about 1-2 s per page on CPU), so each PDF is parsed once. If the JSON
file already exists, the PDF is skipped. Use --force to parse it again.

    uv run python -m ingestion.parsers.pdf_parser                               # all PDFs
    uv run python -m ingestion.parsers.pdf_parser --company tcs --fy fy2025     # one report
    uv run python -m ingestion.parsers.pdf_parser --company ofss --pages 1-10 --out-dir /tmp/trial

Keep --pages trials in a separate --out-dir, or the full run will skip that report.
"""

import argparse
import sys
import time
from pathlib import Path
from typing import Any

from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import (
    PdfPipelineOptions,
    TableFormerMode,
    TableStructureOptions,
)
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling_core.types.doc.base import ImageRefMode
from docling_core.types.doc.document import DoclingDocument

RAW_DIR = Path("data/raw")
PROCESSED_DIR = Path("data/processed")
ALL_PAGES = (1, sys.maxsize)  # Docling's own default page range


def make_converter() -> DocumentConverter:
    """Create the Docling converter once; it loads the layout and table models."""
    options = PdfPipelineOptions(
        do_ocr=False,  # the reports are digital PDFs with real text, so OCR is not needed
        do_table_structure=True,  # rebuild table rows and columns
        table_structure_options=TableStructureOptions(mode=TableFormerMode.ACCURATE),
    )
    return DocumentConverter(
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)}
    )


def parse_pdf(
    pdf: Path,
    out_dir: Path,
    converter: Any,
    pages: tuple[int, int] | None = None,
    force: bool = False,
) -> bool:
    """Parse one PDF into out_dir/<name>.json. Returns False if it was skipped."""
    out_file = out_dir / f"{pdf.stem}.json"
    if out_file.exists() and not force:
        print(f"skip   {pdf.name} (already parsed)")
        return False

    print(f"parse  {pdf.name} ...", flush=True)
    start = time.time()
    result = converter.convert(pdf, page_range=pages or ALL_PAGES)

    # Write to a temp file first so a crash never leaves a half-written JSON behind.
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp_file = out_file.with_suffix(".tmp")
    result.document.save_as_json(tmp_file, image_mode=ImageRefMode.PLACEHOLDER)
    tmp_file.replace(out_file)

    pages_done = len(result.document.pages)
    print(f"done   {pdf.name}: {pages_done} pages in {time.time() - start:.0f}s")
    return True


def load_parsed(pdf_stem: str, out_dir: Path = PROCESSED_DIR) -> DoclingDocument:
    """Read a parsed document back (the next ingestion steps start here)."""
    return DoclingDocument.load_from_json(out_dir / f"{pdf_stem}.json")


def find_pdfs(raw_dir: Path, company: str | None = None, fy: str | None = None) -> list[Path]:
    """PDFs named <company>_<doctype>_<fy>.pdf, optionally filtered by company and year."""
    pdfs = []
    for pdf in sorted(raw_dir.glob("*.pdf")):
        parts = pdf.stem.split("_")  # e.g. ["tcs", "annual-report", "fy2025"]
        if company and parts[0] != company.lower():
            continue
        if fy and parts[-1] != fy.lower():
            continue
        pdfs.append(pdf)
    return pdfs


def main() -> None:
    parser = argparse.ArgumentParser(description="Parse annual-report PDFs with Docling.")
    parser.add_argument("--company", help="company slug, e.g. tcs")
    parser.add_argument("--fy", help="fiscal year, e.g. fy2025")
    parser.add_argument("--pages", help="only these pages, e.g. 1-10 (for quick trials)")
    parser.add_argument("--force", action="store_true", help="parse again even if done")
    parser.add_argument("--out-dir", type=Path, default=PROCESSED_DIR)
    args = parser.parse_args()

    pages = None
    if args.pages:
        first, _, last = args.pages.partition("-")
        pages = (int(first), int(last or first))

    pdfs = find_pdfs(RAW_DIR, args.company, args.fy)
    print(f"{len(pdfs)} PDF(s) to check")

    converter = make_converter()
    for pdf in pdfs:
        parse_pdf(pdf, args.out_dir, converter, pages, args.force)


if __name__ == "__main__":
    main()
