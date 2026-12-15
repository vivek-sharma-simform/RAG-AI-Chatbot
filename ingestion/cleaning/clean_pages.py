"""Ingestion step 2: clean each parsed report and tag every block with its section.

Reads data/processed/<name>.json (from step 1) and writes data/interim/<name>.jsonl,
one block per line:

    {"doc": "tcs_annual-report_fy2025", "company": "tcs", "fiscal_year": "FY2025",
     "page": 87, "section": "mdna", "kind": "text", "text": "Revenue grew ..."}

    uv run python -m ingestion.cleaning.clean_pages                             # all reports
    uv run python -m ingestion.cleaning.clean_pages --company tcs --fy fy2025   # one report

The rules come from surveying all 30 reports; see "Known report quirks" in ingestion/README.md.
"""

import argparse
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from docling_core.types.doc.document import DoclingDocument
from docling_core.types.doc.items.table.table import TableItem
from docling_core.types.doc.items.text import TextItem
from docling_core.types.doc.labels import DocItemLabel

PROCESSED_DIR = Path("data/processed")
INTERIM_DIR = Path("data/interim")

# Allowed in front of "standalone"/"consolidated" in a financial-statement heading, e.g.
# "Notes to the ...", "Notes annexed to and forming part of ...", and the auditor's
# "Report on the Audit of the ..." that opens each set of statements.
FIN_PREFIX = r"^(notes\b.{0,40}|report on the audit of (the )?)?"

# A section heading matching one of these starts that section. First match wins.
# "risk" and "auditor" are left out on purpose: those headings also appear inside other sections.
SECTIONS = [
    ("notice", r"^notice\b|notice of the .{0,30}annual general meeting|notice is hereby given"),
    ("board_report", r"board.{0,3}s report|directors.{0,3} report|report of the directors"),
    ("mdna", r"management.{0,3}s? discussion"),
    ("governance", r"corporate governance"),
    ("brsr", r"business responsibility"),
    # Financial headings must START with the title, so "1. Adoption of Audited Standalone
    # Financial Statements" (an AGM notice item) does not count. Real financial pages repeat
    # "Notes to the ... Financial Statements" headings, which keeps the section on track.
    ("fin_standalone", rf"{FIN_PREFIX}standalone (notes|financial statement|balance sheet)"),
    ("fin_consolidated", rf"{FIN_PREFIX}consolidated (notes|financial statement|balance sheet)"),
]

CONTENTS = re.compile(r"\s*(table of )?contents?\s*", re.IGNORECASE)
COVER_LETTER = re.compile(
    r"dear sir|dear madam|scrip code|listing department|corporate relationship department"
    r"|yours faithfully|thanking you",
    re.IGNORECASE,
)
NOISE = re.compile(r".*\(CIN: ?[LU]\d.*|for the year ended \w+ \d+, \d{4}", re.IGNORECASE)
GARBLED_CHARS = set("¨ÉÀ¼ÆÄÁ±æªÃ")  # what the Kannada newspaper notice turns into

KEEP_LABELS = {
    DocItemLabel.TEXT: "text",
    DocItemLabel.PARAGRAPH: "text",
    DocItemLabel.LIST_ITEM: "list",
    DocItemLabel.SECTION_HEADER: "heading",
    DocItemLabel.TITLE: "heading",
    DocItemLabel.CAPTION: "caption",
    DocItemLabel.FOOTNOTE: "footnote",
}


def match_section(heading: str) -> str | None:
    for name, pattern in SECTIONS:
        if re.search(pattern, heading, re.IGNORECASE):
            return name
    return None


def is_noise(text: str) -> bool:
    if len(text) < 3 or text.replace(" ", "").isdigit():
        return True  # page numbers and stray characters
    if NOISE.fullmatch(text):
        return True  # repeated CIN lines and "For the year ended ..." lines
    garbled = sum(ch in GARBLED_CHARS for ch in text)
    return len(text) > 20 and garbled / len(text) > 0.15


def page_of(item: Any) -> int:
    return int(item.prov[0].page_no) if item.prov else 0


def find_special_pages(doc: DoclingDocument) -> tuple[set[int], set[int]]:
    """Pages that are a contents page, and pages 1-2 that are a stock-exchange cover letter."""
    contents, cover = set(), set()
    for item in doc.texts:
        page = page_of(item)
        if CONTENTS.fullmatch(item.text):
            contents.add(page)
        if page <= 2 and COVER_LETTER.search(item.text):
            cover.add(page)
    return contents, cover


def clean_document(doc: DoclingDocument, stem: str) -> list[dict[str, Any]]:
    """Turn one parsed report into a list of clean, section-tagged blocks."""
    company, fy = stem.split("_")[0], stem.split("_")[-1].upper()
    contents_pages, cover_pages = find_special_pages(doc)

    section = "intro"
    blocks: list[dict[str, Any]] = []
    for item, _level in doc.iterate_items():  # body only: page headers and footers are skipped
        page = page_of(item)
        if page in cover_pages:
            continue

        # The main report's contents page ends an AGM notice printed before the report.
        if page in contents_pages and section == "notice":
            section = "intro"

        if isinstance(item, TableItem):
            kind, text = "table", item.export_to_markdown(doc=doc)
        elif isinstance(item, TextItem) and item.label in KEEP_LABELS:
            kind, text = KEEP_LABELS[item.label], " ".join(item.text.split())
            if is_noise(text):
                continue
            new = match_section(text) if kind == "heading" else None
            if new and page not in contents_pages:
                section = new
        else:
            continue  # pictures, form fields and other non-text items

        blocks.append(
            {
                "doc": stem,
                "company": company,
                "fiscal_year": fy,
                "page": page,
                "section": section,
                "kind": kind,
                "text": text,
            }
        )
    return blocks


def clean_file(json_file: Path, out_dir: Path, force: bool = False) -> bool:
    """Clean one parsed report into out_dir/<name>.jsonl. Returns False if it was skipped."""
    out_file = out_dir / f"{json_file.stem}.jsonl"
    if out_file.exists() and not force:
        print(f"skip   {json_file.stem} (already cleaned)")
        return False

    doc = DoclingDocument.load_from_json(json_file)
    blocks = clean_document(doc, json_file.stem)

    out_dir.mkdir(parents=True, exist_ok=True)
    tmp_file = out_file.with_suffix(".tmp")
    with tmp_file.open("w", encoding="utf-8") as f:
        for block in blocks:
            f.write(json.dumps(block, ensure_ascii=False) + "\n")
    tmp_file.replace(out_file)

    counts = Counter(b["section"] for b in blocks)
    print(f"done   {json_file.stem}: {len(blocks)} blocks  {dict(counts)}", flush=True)
    return True


def find_parsed(in_dir: Path, company: str | None = None, fy: str | None = None) -> list[Path]:
    """Parsed reports named <company>_<doctype>_<fy>.json, optionally filtered."""
    files = []
    for f in sorted(in_dir.glob("*.json")):
        parts = f.stem.split("_")
        if company and parts[0] != company.lower():
            continue
        if fy and parts[-1] != fy.lower():
            continue
        files.append(f)
    return files


def main() -> None:
    parser = argparse.ArgumentParser(description="Clean parsed reports and tag sections.")
    parser.add_argument("--company", help="company slug, e.g. tcs")
    parser.add_argument("--fy", help="fiscal year, e.g. fy2025")
    parser.add_argument("--force", action="store_true", help="clean again even if done")
    parser.add_argument("--out-dir", type=Path, default=INTERIM_DIR)
    args = parser.parse_args()

    files = find_parsed(PROCESSED_DIR, args.company, args.fy)
    print(f"{len(files)} report(s) to check")
    for f in files:
        clean_file(f, args.out_dir, args.force)


if __name__ == "__main__":
    main()
