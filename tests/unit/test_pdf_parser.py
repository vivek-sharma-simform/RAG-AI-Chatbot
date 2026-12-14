"""Tests for ingestion step 1. A fake converter stands in for Docling, so no models load."""

from pathlib import Path

from docling_core.types.doc.base import Size
from docling_core.types.doc.document import DoclingDocument

from ingestion.parsers.pdf_parser import find_pdfs, load_parsed, parse_pdf


class FakeResult:
    def __init__(self) -> None:
        self.document = DoclingDocument(name="fake")
        self.document.add_page(page_no=1, size=Size(width=600, height=800))


class FakeConverter:
    def __init__(self) -> None:
        self.calls = 0

    def convert(self, pdf: Path, page_range: tuple[int, int] | None = None) -> FakeResult:
        self.calls += 1
        return FakeResult()


def make_pdf(folder: Path, name: str = "tcs_annual-report_fy2025.pdf") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    pdf = folder / name
    pdf.write_bytes(b"%PDF-1.7 fake")
    return pdf


def test_parse_writes_json_that_loads_back(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "raw")
    out = tmp_path / "processed"

    assert parse_pdf(pdf, out, FakeConverter()) is True
    assert len(load_parsed(pdf.stem, out).pages) == 1


def test_already_parsed_pdf_is_skipped(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "raw")
    out = tmp_path / "processed"
    converter = FakeConverter()

    parse_pdf(pdf, out, converter)
    assert parse_pdf(pdf, out, converter) is False
    assert converter.calls == 1


def test_force_parses_again(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "raw")
    out = tmp_path / "processed"
    converter = FakeConverter()

    parse_pdf(pdf, out, converter)
    assert parse_pdf(pdf, out, converter, force=True) is True
    assert converter.calls == 2


def test_find_pdfs_filters_by_company_and_year(tmp_path: Path) -> None:
    for name in [
        "tcs_annual-report_fy2025.pdf",
        "tcs_annual-report_fy2024.pdf",
        "infosys_annual-report_fy2025.pdf",
    ]:
        make_pdf(tmp_path, name)

    assert len(find_pdfs(tmp_path)) == 3
    assert len(find_pdfs(tmp_path, company="tcs")) == 2
    assert [p.name for p in find_pdfs(tmp_path, company="TCS", fy="FY2025")] == [
        "tcs_annual-report_fy2025.pdf"
    ]
