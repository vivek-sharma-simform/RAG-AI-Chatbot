"""Ingestion step 3: group the cleaned blocks of each report into chunks ready to embed.

Reads data/interim/<name>.jsonl (from step 2) and writes data/chunks/<name>.jsonl,
one chunk per line:

    {"id": "6f1c...", "doc": "infosys_annual-report_fy2025", "company": "infosys",
     "fiscal_year": "FY2025", "section": "mdna", "heading": "Risks and concerns",
     "kind": "text", "page_start": 87, "page_end": 88, "tokens": 341,
     "text": "Infosys FY2025 | Management Discussion and Analysis | Risks and concerns\n..."}

    uv run python -m ingestion.chunking.chunker                             # all reports
    uv run python -m ingestion.chunking.chunker --company tcs --fy fy2025   # one report

How chunks are made:
- Text blocks are packed in reading order until a chunk reaches about TARGET_TOKENS.
- A section change always starts a new chunk, so a chunk has one section. A heading starts
  one too, unless the current chunk is still under MIN_TOKENS (minor headings stay inline).
- The last short block of a chunk is repeated at the start of the next (overlap).
- Each table is its own chunk; a big table is split by rows, repeating its header row.
- Every chunk starts with a context line (company, year, section, heading), so a paragraph
  that never names the company still matches "Infosys risks".
"""

import argparse
import json
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

INTERIM_DIR = Path("data/interim")
CHUNKS_DIR = Path("data/chunks")
TOKENIZER = "BAAI/bge-small-en-v1.5"  # same model that embeds the chunks in step 5

TARGET_TOKENS = 350  # aim for this many tokens of body text per chunk
MAX_TOKENS = 480  # bge-small reads 512 tokens; keep room for the context line
MIN_TOKENS = 100  # below this, a heading does not start a new chunk
OVERLAP_MAX_TOKENS = 80  # repeat the previous chunk's last block only if it is this short

ID_NAMESPACE = uuid.UUID("2f0c6a52-8a39-4a8e-9a43-5a3b1c0e7d11")  # fixed, so IDs never change

COMPANY_NAMES = {
    "coforge": "Coforge",
    "hcltech": "HCLTech",
    "infosys": "Infosys",
    "ltimindtree": "LTIMindtree",
    "mphasis": "Mphasis",
    "ofss": "Oracle Financial Services Software",
    "persistent": "Persistent Systems",
    "tcs": "TCS",
    "techmahindra": "Tech Mahindra",
    "wipro": "Wipro",
}
SECTION_NAMES = {
    "intro": "Introduction",
    "notice": "AGM Notice",
    "board_report": "Board's Report",
    "mdna": "Management Discussion and Analysis",
    "governance": "Corporate Governance Report",
    "brsr": "Business Responsibility and Sustainability Report",
    "fin_standalone": "Standalone Financial Statements",
    "fin_consolidated": "Consolidated Financial Statements",
}

CountTokens = Callable[[str], int]


def context_line(block: dict[str, Any], heading: str) -> str:
    company = COMPANY_NAMES.get(block["company"], block["company"])
    parts = [f"{company} {block['fiscal_year']}", SECTION_NAMES.get(block["section"], "")]
    if heading:
        parts.append(heading)
    return " | ".join(p for p in parts if p)


def compact_table(markdown: str) -> str:
    """Drop the padding Docling adds to line columns up: '| Revenue    |' -> '| Revenue |'.

    The long '|---------|' separator rows matter most: every '-' costs the model a token.
    """
    lines = []
    for line in markdown.splitlines():
        cells = [" ".join(cell.split()) for cell in line.strip().strip("|").split("|")]
        if all(set(cell) <= set("-:") for cell in cells):
            cells = ["---"] * len(cells)
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def split_table(markdown: str, count: CountTokens, reserve: int = 0) -> list[str]:
    """Split a markdown table into pieces under MAX_TOKENS, each repeating the header row.

    reserve: tokens already taken by the context line that will be put in front.
    """
    markdown = compact_table(markdown)
    if count(markdown) <= MAX_TOKENS - reserve:
        return [markdown]
    lines = markdown.splitlines()
    header, rows = lines[:2], lines[2:]  # header row + "|---|" separator, then data rows
    budget = MAX_TOKENS - reserve - count("\n".join(header))
    pieces: list[str] = []
    current: list[str] = []
    used = 0
    for row in rows:
        size = count(row)
        if current and used + size > budget:
            pieces.append("\n".join(header + current))
            current, used = [], 0
        current.append(row)  # a single huge row still goes in; the model truncates it
        used += size
    if current:
        pieces.append("\n".join(header + current))
    return pieces


def chunk_blocks(blocks: list[dict[str, Any]], count: CountTokens) -> list[dict[str, Any]]:
    """Turn one report's blocks into chunks (see the module docstring for the rules)."""
    chunks: list[dict[str, Any]] = []
    heading = ""  # the latest heading seen
    chunk_heading = ""  # the heading in force when the current chunk started
    current: list[dict[str, Any]] = []  # text blocks waiting to become a chunk
    used = 0

    def add(block: dict[str, Any]) -> None:
        nonlocal used, chunk_heading
        if not current:
            chunk_heading = heading
        current.append(block)
        used += count(block["text"])

    def emit(body: str, first: dict[str, Any], last: dict[str, Any], kind: str, title: str) -> None:
        text = f"{context_line(first, title)}\n{body}"
        doc = first["doc"]
        chunks.append(
            {
                "id": str(uuid.uuid5(ID_NAMESPACE, f"{doc}|{len(chunks)}|{text}")),
                "doc": doc,
                "company": first["company"],
                "fiscal_year": first["fiscal_year"],
                "section": first["section"],
                "heading": title,
                "kind": kind,
                "page_start": first["page"],
                "page_end": last["page"],
                "tokens": count(text),
                "text": text,
            }
        )

    def flush(keep_overlap: bool = False) -> None:
        nonlocal used
        if current:
            body = "\n".join(b["text"] for b in current)
            emit(body, current[0], current[-1], "text", chunk_heading)
        last = current[-1] if current else None
        current.clear()
        used = 0
        if keep_overlap and last and count(last["text"]) <= OVERLAP_MAX_TOKENS:
            add(last)

    for block in blocks:
        if current and block["section"] != current[-1]["section"]:
            flush()
        if block["kind"] == "heading":
            # A heading starts a new chunk, unless the current one is still tiny:
            # then the heading stays inline as a line of text (reports have many minor headings).
            if used >= MIN_TOKENS:
                flush()
            elif current:
                add(block)
            heading = block["text"]
        elif block["kind"] == "table":
            flush()
            reserve = count(context_line(block, heading)) + 1
            for piece in split_table(block["text"], count, reserve):
                emit(piece, block, block, "table", heading)
        else:
            if current and used + count(block["text"]) > TARGET_TOKENS:
                flush(keep_overlap=True)
            add(block)
    flush()
    return chunks


def chunk_file(in_file: Path, out_dir: Path, count: CountTokens, force: bool = False) -> bool:
    """Chunk one cleaned report into out_dir/<name>.jsonl. Returns False if it was skipped."""
    out_file = out_dir / f"{in_file.stem}.jsonl"
    if out_file.exists() and not force:
        print(f"skip   {in_file.stem} (already chunked)")
        return False

    with in_file.open(encoding="utf-8") as f:
        blocks = [json.loads(line) for line in f]
    chunks = chunk_blocks(blocks, count)

    out_dir.mkdir(parents=True, exist_ok=True)
    tmp_file = out_file.with_suffix(".tmp")
    with tmp_file.open("w", encoding="utf-8") as f:
        for chunk in chunks:
            f.write(json.dumps(chunk, ensure_ascii=False) + "\n")
    tmp_file.replace(out_file)

    tables = sum(c["kind"] == "table" for c in chunks)
    too_long = sum(c["tokens"] > 512 for c in chunks)
    print(
        f"done   {in_file.stem}: {len(blocks)} blocks -> {len(chunks)} chunks "
        f"({tables} table, {too_long} over 512 tokens)",
        flush=True,
    )
    return True


def find_cleaned(in_dir: Path, company: str | None = None, fy: str | None = None) -> list[Path]:
    """Cleaned reports named <company>_<doctype>_<fy>.jsonl, optionally filtered."""
    files = []
    for f in sorted(in_dir.glob("*.jsonl")):
        parts = f.stem.split("_")
        if company and parts[0] != company.lower():
            continue
        if fy and parts[-1] != fy.lower():
            continue
        files.append(f)
    return files


def load_token_counter() -> CountTokens:
    """Count tokens the way the embedding model will (downloads the tokenizer once)."""
    from transformers import AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(TOKENIZER)
    tokenizer.model_max_length = 1_000_000  # we only count; silence the "too long" warning
    return lambda text: len(tokenizer.encode(text, add_special_tokens=False))


def main() -> None:
    parser = argparse.ArgumentParser(description="Chunk cleaned reports for embedding.")
    parser.add_argument("--company", help="company slug, e.g. tcs")
    parser.add_argument("--fy", help="fiscal year, e.g. fy2025")
    parser.add_argument("--force", action="store_true", help="chunk again even if done")
    parser.add_argument("--out-dir", type=Path, default=CHUNKS_DIR)
    args = parser.parse_args()

    files = find_cleaned(INTERIM_DIR, args.company, args.fy)
    print(f"{len(files)} report(s) to check")
    count = load_token_counter()
    for f in files:
        chunk_file(f, args.out_dir, count, args.force)


if __name__ == "__main__":
    main()
