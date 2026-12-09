"""Tests for ingestion step 3. Tokens are counted as words, so no tokenizer download is needed."""

import json
from pathlib import Path
from typing import Any

from ingestion.chunking import chunker
from ingestion.chunking.chunker import chunk_blocks, chunk_file, compact_table, split_table


def words(text: str) -> int:
    return len(text.split())


def block(text: str, kind: str = "text", section: str = "mdna", page: int = 1) -> dict[str, Any]:
    return {
        "doc": "infosys_annual-report_fy2025",
        "company": "infosys",
        "fiscal_year": "FY2025",
        "page": page,
        "section": section,
        "kind": kind,
        "text": text,
    }


def test_chunk_has_context_line_and_metadata() -> None:
    blocks = [
        block("Risks and concerns", kind="heading", page=87),
        block("Currency moves can hurt margins.", page=87),
        block("Client budgets may shrink.", page=88),
    ]
    [chunk] = chunk_blocks(blocks, words)

    assert chunk["text"].splitlines()[0] == (
        "Infosys FY2025 | Management Discussion and Analysis | Risks and concerns"
    )
    assert chunk["heading"] == "Risks and concerns"
    assert (chunk["page_start"], chunk["page_end"]) == (87, 88)
    assert chunk["section"] == "mdna"


def test_long_text_is_split_near_target_with_overlap(monkeypatch: Any) -> None:
    monkeypatch.setattr(chunker, "TARGET_TOKENS", 10)
    monkeypatch.setattr(chunker, "OVERLAP_MAX_TOKENS", 5)
    blocks = [block("one two three four"), block("five six seven eight"), block("nine ten eleven")]
    first, second = chunk_blocks(blocks, words)

    assert "one two three four" in first["text"] and "five six" in first["text"]
    assert "nine" not in first["text"]
    assert second["text"].endswith("five six seven eight\nnine ten eleven")  # overlap + new block


def test_section_change_starts_new_chunk() -> None:
    blocks = [block("MD&A text."), block("Governance text.", section="governance")]
    assert [c["section"] for c in chunk_blocks(blocks, words)] == ["mdna", "governance"]


def test_minor_heading_stays_inline_in_small_chunk() -> None:
    blocks = [block("Short intro."), block("71%", kind="heading"), block("Of revenue.")]
    [chunk] = chunk_blocks(blocks, words)
    assert "Short intro.\n71%\nOf revenue." in chunk["text"]


def test_table_is_compacted_and_split_by_rows_with_header(monkeypatch: Any) -> None:
    monkeypatch.setattr(chunker, "MAX_TOKENS", 40)
    table = "| Year     | Revenue   |\n|----------|-----------|\n" + "\n".join(
        f"| FY{n}   | {n} crore |" for n in range(2000, 2030)
    )
    assert compact_table(table).splitlines()[:2] == ["| Year | Revenue |", "| --- | --- |"]

    pieces = split_table(table, words)
    assert len(pieces) > 1
    assert all(p.startswith("| Year | Revenue |\n| --- | --- |") for p in pieces)
    assert all(words(p) <= chunker.MAX_TOKENS for p in pieces)


def test_ids_are_stable_and_unique(tmp_path: Path) -> None:
    src = tmp_path / "infosys_annual-report_fy2025.jsonl"
    rows = [block("Same text."), block("Other", kind="heading"), block("Same text.")]
    src.write_text("\n".join(json.dumps(b) for b in rows))

    chunk_file(src, tmp_path / "a", words)
    chunk_file(src, tmp_path / "b", words)
    ids_a = [json.loads(line)["id"] for line in (tmp_path / "a" / src.name).open()]
    ids_b = [json.loads(line)["id"] for line in (tmp_path / "b" / src.name).open()]

    assert ids_a == ids_b  # rerunning gives the same IDs, so loading never duplicates
    assert len(set(ids_a)) == len(ids_a)
    assert chunk_file(src, tmp_path / "a", words) is False  # already chunked
