"""Cache and skip logic for ingestion step 1. Docling's models are never loaded: the
converter is faked, but it returns a real DoclingDocument so save/load is exercised."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from docling_core.types.doc.base import BoundingBox, Size
from docling_core.types.doc.common.reference import ProvenanceItem
from docling_core.types.doc.document import DoclingDocument
from docling_core.types.doc.labels import DocItemLabel

from ingestion.parse import main, parse_page_range, select_pdfs
from ingestion.parsers.pdf_parser import (
    ParseOptions,
    cache_paths,
    is_cached,
    load_parsed,
    parse_pdf,
    read_meta,
)


def _doc() -> DoclingDocument:
    doc = DoclingDocument(name="tcs_annual-report_fy2025")
    doc.add_page(page_no=1, size=Size(width=600, height=800))
    doc.add_page(page_no=2, size=Size(width=600, height=800))
    prov = ProvenanceItem(page_no=2, bbox=BoundingBox(l=0, t=0, r=10, b=10), charspan=(0, 7))
    doc.add_text(label=DocItemLabel.TEXT, text="Revenue", prov=prov)
    return doc


@dataclass
class FakeResult:
    status: str = "success"
    document: DoclingDocument = field(default_factory=_doc)
    errors: list[Any] = field(default_factory=list)


class FakeConverter:
    def __init__(self, status: str = "success") -> None:
        self.calls: list[tuple[Path, ParseOptions]] = []
        self.status = status

    def __call__(self, path: Path, options: ParseOptions) -> FakeResult:
        self.calls.append((path, options))
        return FakeResult(status=self.status)


@pytest.fixture
def pdf(tmp_path: Path) -> Path:
    raw = tmp_path / "raw"
    raw.mkdir()
    path = raw / "tcs_annual-report_fy2025.pdf"
    path.write_bytes(b"%PDF-1.7 fake %%EOF")
    return path


def test_parses_then_uses_cache(pdf: Path, tmp_path: Path) -> None:
    out, fake = tmp_path / "processed", FakeConverter()
    assert parse_pdf(pdf, out, converter=fake) == "parsed"
    assert parse_pdf(pdf, out, converter=fake) == "cached"
    assert len(fake.calls) == 1


def test_cache_keeps_page_numbers(pdf: Path, tmp_path: Path) -> None:
    out = tmp_path / "processed"
    parse_pdf(pdf, out, converter=FakeConverter())
    doc = load_parsed(pdf.stem, out)
    assert len(doc.pages) == 2
    assert doc.texts[0].prov[0].page_no == 2
    meta = read_meta(cache_paths(pdf, out)[1])
    assert meta is not None
    assert meta.num_pages == 2
    assert meta.status == "success"


def test_changed_pdf_is_reparsed(pdf: Path, tmp_path: Path) -> None:
    out, fake = tmp_path / "processed", FakeConverter()
    parse_pdf(pdf, out, converter=fake)
    pdf.write_bytes(b"%PDF-1.7 revised filing %%EOF")
    assert parse_pdf(pdf, out, converter=fake) == "parsed"


def test_changed_options_are_reparsed(pdf: Path, tmp_path: Path) -> None:
    out, fake = tmp_path / "processed", FakeConverter()
    parse_pdf(pdf, out, converter=fake)
    assert not is_cached(pdf, out, ParseOptions(page_range=(1, 5)))
    assert parse_pdf(pdf, out, ParseOptions(table_mode="fast"), converter=fake) == "parsed"


def test_force_reparses(pdf: Path, tmp_path: Path) -> None:
    out, fake = tmp_path / "processed", FakeConverter()
    parse_pdf(pdf, out, converter=fake)
    assert parse_pdf(pdf, out, force=True, converter=fake) == "parsed"
    assert len(fake.calls) == 2


def test_failure_leaves_no_complete_looking_cache(pdf: Path, tmp_path: Path) -> None:
    out = tmp_path / "processed"
    parse_pdf(pdf, out, converter=FakeConverter())
    pdf.write_bytes(b"%PDF-1.7 changed %%EOF")
    with pytest.raises(RuntimeError, match="docling failed"):
        parse_pdf(pdf, out, converter=FakeConverter(status="failure"))
    assert not cache_paths(pdf, out)[1].exists()  # stale meta removed
    assert not is_cached(pdf, out, ParseOptions())


def test_corrupt_meta_counts_as_not_cached(pdf: Path, tmp_path: Path) -> None:
    out = tmp_path / "processed"
    parse_pdf(pdf, out, converter=FakeConverter())
    cache_paths(pdf, out)[1].write_text("{not json")
    assert not is_cached(pdf, out, ParseOptions())


def test_select_pdfs_filters_and_skips_bad_names(tmp_path: Path) -> None:
    for name in [
        "tcs_annual-report_fy2025.pdf",
        "tcs_annual-report_fy2024.pdf",
        "infosys_annual-report_fy2025.pdf",
        "random.pdf",
    ]:
        (tmp_path / name).write_bytes(b"%PDF")
    assert [p.name for p in select_pdfs(tmp_path, company="tcs", fy="FY2025")] == [
        "tcs_annual-report_fy2025.pdf"
    ]
    assert len(select_pdfs(tmp_path)) == 3


def test_refuses_test_corpus() -> None:
    from ingestion.parse import TEST_CORPUS

    with pytest.raises(ValueError, match="test_corpus"):
        select_pdfs(TEST_CORPUS)


@pytest.mark.parametrize(("value", "expected"), [("1-20", (1, 20)), ("7", (7, 7))])
def test_page_range_parsing(value: str, expected: tuple[int, int]) -> None:
    assert parse_page_range(value) == expected


@pytest.mark.parametrize("value", ["0-5", "9-3", "a-b"])
def test_page_range_rejects_bad_input(value: str) -> None:
    import argparse

    with pytest.raises(argparse.ArgumentTypeError):
        parse_page_range(value)


def test_cli_returns_error_when_nothing_matches(tmp_path: Path) -> None:
    assert main(["--raw-dir", str(tmp_path), "--processed-dir", str(tmp_path / "p")]) == 1
