"""Deterministic tests for scripts/download_reports.py: no network, fetch is faked."""

import hashlib
import io
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest

from scripts.download_reports import (
    Report,
    download_report,
    extract_single_pdf,
    main,
    read_manifest,
)

PDF = b"%PDF-1.7 fake report body %%EOF"
PDF_SHA = hashlib.sha256(PDF).hexdigest()


def _zip_of(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _fake_fetch(payload: bytes, calls: list[str] | None = None) -> Callable[[str, Path], None]:
    def fetch(url: str, dest: Path) -> None:
        if calls is not None:
            calls.append(url)
        dest.write_bytes(payload)

    return fetch


def _report(url: str = "https://example.com/r.pdf", sha: str = PDF_SHA) -> Report:
    return Report("tcs", "FY2025", "tcs_annual-report_fy2025.pdf", url, sha)


def test_read_manifest_skips_rows_without_filename(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.csv"
    manifest.write_text(
        "company,fiscal_year,filename,source_url,pages,size_bytes,sha256,notes\n"
        'tcs,FY2025,tcs_annual-report_fy2025.pdf,https://x/a.pdf,1,2,ABC,"note, with comma"\n'
        "wipro,FY2025,,,,,,not published\n"
    )
    reports = read_manifest(manifest)
    assert [r.filename for r in reports] == ["tcs_annual-report_fy2025.pdf"]
    assert reports[0].sha256 == "abc"


def test_downloads_and_verifies(tmp_path: Path) -> None:
    status = download_report(_report(), tmp_path, fetch=_fake_fetch(PDF))
    assert status == "downloaded"
    assert (tmp_path / "tcs_annual-report_fy2025.pdf").read_bytes() == PDF
    assert not list(tmp_path.glob(".*.part"))


def test_skips_file_already_present(tmp_path: Path) -> None:
    (tmp_path / "tcs_annual-report_fy2025.pdf").write_bytes(PDF)
    calls: list[str] = []
    assert download_report(_report(), tmp_path, fetch=_fake_fetch(PDF, calls)) == "present"
    assert calls == []


def test_hash_mismatch_is_rejected_and_partial_removed(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="sha256 mismatch"):
        download_report(_report(), tmp_path, fetch=_fake_fetch(b"tampered"))
    assert not (tmp_path / "tcs_annual-report_fy2025.pdf").exists()
    assert not list(tmp_path.glob(".*.part"))


def test_zip_source_is_extracted(tmp_path: Path) -> None:
    payload = _zip_of({"AR_TCS.pdf": PDF})
    report = _report(url="https://example.com/AR_TCS.zip")
    assert download_report(report, tmp_path, fetch=_fake_fetch(payload)) == "downloaded"
    assert (tmp_path / report.filename).read_bytes() == PDF


def test_zip_with_several_pdfs_is_rejected() -> None:
    with pytest.raises(ValueError, match="expected one PDF"):
        extract_single_pdf(_zip_of({"a.pdf": PDF, "b.pdf": PDF}))


def test_verify_only_reports_missing(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.csv"
    manifest.write_text(
        "company,fiscal_year,filename,source_url,pages,size_bytes,sha256,notes\n"
        f"tcs,FY2025,tcs_annual-report_fy2025.pdf,https://x/a.pdf,1,2,{PDF_SHA},\n"
    )
    raw = tmp_path / "raw"
    raw.mkdir()
    assert main(["--manifest", str(manifest), "--raw-dir", str(raw), "--verify-only"]) == 1
    (raw / "tcs_annual-report_fy2025.pdf").write_bytes(PDF)
    assert main(["--manifest", str(manifest), "--raw-dir", str(raw), "--verify-only"]) == 0
