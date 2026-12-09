"""Tests for ingestion step 2, on a tiny hand-built document (no real reports needed)."""

import json
from pathlib import Path

from docling_core.types.doc.base import BoundingBox, Size
from docling_core.types.doc.common.reference import ProvenanceItem
from docling_core.types.doc.document import DoclingDocument
from docling_core.types.doc.labels import DocItemLabel

from ingestion.cleaning.clean_pages import clean_document, clean_file, is_noise, match_section


def prov(page: int) -> ProvenanceItem:
    return ProvenanceItem(page_no=page, bbox=BoundingBox(l=0, t=10, r=10, b=0), charspan=(0, 1))


def make_doc(pages: list[list[tuple[str, str]]]) -> DoclingDocument:
    """pages[i] is a list of (kind, text) for page i + 1; kind is 'heading' or 'text'."""
    doc = DoclingDocument(name="fake")
    for page_no, items in enumerate(pages, start=1):
        doc.add_page(page_no=page_no, size=Size(width=600, height=800))
        for kind, text in items:
            if kind == "heading":
                doc.add_heading(text=text, prov=prov(page_no))
            else:
                doc.add_text(label=DocItemLabel.TEXT, text=text, prov=prov(page_no))
    return doc


def sections_by_page(doc: DoclingDocument) -> dict[int, str]:
    return {b["page"]: b["section"] for b in clean_document(doc, "tcs_annual-report_fy2025")}


def test_cover_letter_is_dropped_and_metadata_is_set() -> None:
    doc = make_doc(
        [
            [("text", "Dear Sir/Madam, please find the annual report attached.")],
            [("text", "About the company and its year.")],
        ]
    )
    blocks = clean_document(doc, "tcs_annual-report_fy2025")

    assert [b["page"] for b in blocks] == [2]
    assert blocks[0]["company"] == "tcs"
    assert blocks[0]["fiscal_year"] == "FY2025"
    assert blocks[0]["section"] == "intro"


def test_heading_starts_section_and_later_pages_inherit_it() -> None:
    doc = make_doc(
        [
            [("heading", "Management Discussion and Analysis"), ("text", "Revenue grew 6%.")],
            [("text", "Margins held steady this year.")],
        ]
    )
    assert sections_by_page(doc) == {1: "mdna", 2: "mdna"}


def test_contents_page_does_not_switch_section_and_ends_front_notice() -> None:
    doc = make_doc(
        [
            [("heading", "Notice of the 30th Annual General Meeting"), ("text", "Item 1 ...")],
            [("heading", "Contents"), ("heading", "Consolidated Financial Statements")],
            [("text", "Our year in review, told in pictures.")],
        ]
    )
    assert sections_by_page(doc) == {1: "notice", 2: "intro", 3: "intro"}


def test_financial_section_needs_a_heading_that_starts_with_the_title() -> None:
    doc = make_doc(
        [
            [("heading", "Notice of the 30th Annual General Meeting")],
            [("heading", "1. Adoption of Audited Standalone Financial Statements")],
            [("heading", "Notes to the Consolidated Financial Statements"), ("text", "Note 1")],
        ]
    )
    assert sections_by_page(doc) == {1: "notice", 2: "notice", 3: "fin_consolidated"}


def test_financial_heading_wordings_from_real_reports() -> None:
    for heading, expected in [
        ("Report on the Audit of the Standalone Financial Statements", "fin_standalone"),
        (
            "Notes annexed to and forming part of consolidated financial statements",
            "fin_consolidated",
        ),
        ("Consolidated Notes to the Financial Statements", "fin_consolidated"),
        ("Standalone Balance Sheet as at March 31, 2025", "fin_standalone"),
        ("1. Adoption of Audited Standalone Financial Statements", None),
    ]:
        assert match_section(heading) == expected, heading


def test_noise_rules() -> None:
    assert is_noise("12")
    assert is_noise("Coforge Limited (CIN: L72100HR1992PLC128382)")
    assert is_noise("For the year ended March 31, 2025")
    assert is_noise("¨ÉAUÀ¼ÀÆgÀÄ ¨ÉAUÀ¼ÀÆgÀÄ ±ÀÄPÀæªÁgÀ")
    assert not is_noise("Revenue for the year ended March 31, 2025 grew 6%.")


def test_clean_file_writes_jsonl_and_skips_when_done(tmp_path: Path) -> None:
    src = tmp_path / "tcs_annual-report_fy2025.json"
    make_doc([[("text", "Revenue grew 6% in constant currency.")]]).save_as_json(src)
    out = tmp_path / "interim"

    assert clean_file(src, out) is True
    lines = (out / "tcs_annual-report_fy2025.jsonl").read_text().splitlines()
    assert json.loads(lines[0])["text"] == "Revenue grew 6% in constant currency."
    assert clean_file(src, out) is False
