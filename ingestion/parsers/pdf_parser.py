"""Step 1 of ingestion: parse annual-report PDFs with Docling and cache the result.

Parsing is by far the slowest step (layout + table models on CPU), so each PDF is parsed
once and stored in data/processed/:

    <stem>.docling.json   the full DoclingDocument (text, headings, tables, page numbers)
    <stem>.meta.json      ParseMeta: source hash, Docling version, options, timing, status

A PDF is re-parsed only if its sha256, the Docling version or the parse options change,
or if --force is given. The meta file is written last, so its presence means "complete".
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from collections.abc import Callable
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from docling_core.types.doc.document import DoclingDocument

log = logging.getLogger(__name__)

DOC_SUFFIX = ".docling.json"
META_SUFFIX = ".meta.json"


class ParseOptions(BaseModel, frozen=True):
    """Options that change the parsed output. Any change invalidates the cache."""

    do_ocr: bool = False  # the reports are digital PDFs with a text layer; OCR is slow
    table_mode: Literal["accurate", "fast"] = "accurate"  # numbers matter: favour accuracy
    page_range: tuple[int, int] | None = None  # (first, last), 1-based; None = whole file

    def fingerprint(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()[:16]


class ParseMeta(BaseModel):
    source_file: str
    source_sha256: str
    docling_version: str
    options: ParseOptions
    options_fingerprint: str
    status: Literal["success", "partial_success"]
    num_pages: int
    seconds: float
    parsed_at: datetime
    errors: list[str] = Field(default_factory=list)


ParseOutcome = Literal["parsed", "cached"]


class ConversionLike(Protocol):
    """The slice of docling's ConversionResult we use (lets tests fake the converter)."""

    @property
    def status(self) -> Any: ...
    @property
    def document(self) -> DoclingDocument: ...
    @property
    def errors(self) -> list[Any]: ...


Converter = Callable[[Path, ParseOptions], ConversionLike]


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(chunk), b""):
            digest.update(block)
    return digest.hexdigest()


def cache_paths(pdf: Path, processed_dir: Path) -> tuple[Path, Path]:
    return processed_dir / f"{pdf.stem}{DOC_SUFFIX}", processed_dir / f"{pdf.stem}{META_SUFFIX}"


def docling_version() -> str:
    return version("docling")


def read_meta(meta_path: Path) -> ParseMeta | None:
    try:
        return ParseMeta.model_validate_json(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None  # missing or corrupt: treat as not cached


def is_cached(
    pdf: Path, processed_dir: Path, options: ParseOptions, sha: str | None = None
) -> bool:
    doc_path, meta_path = cache_paths(pdf, processed_dir)
    meta = read_meta(meta_path)
    if meta is None or not doc_path.is_file():
        return False
    return (
        meta.source_sha256 == (sha or sha256_file(pdf))
        and meta.docling_version == docling_version()
        and meta.options_fingerprint == options.fingerprint()
    )


def _atomic_write_text(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def docling_converter(path: Path, options: ParseOptions) -> ConversionLike:
    """The real converter. Imported lazily: loading docling pulls in torch and the models."""
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import (
        PdfPipelineOptions,
        TableFormerMode,
        TableStructureOptions,
    )
    from docling.document_converter import DocumentConverter, PdfFormatOption

    mode = TableFormerMode.ACCURATE if options.table_mode == "accurate" else TableFormerMode.FAST
    pipeline = PdfPipelineOptions(
        do_ocr=options.do_ocr,
        do_table_structure=True,
        table_structure_options=TableStructureOptions(mode=mode),
    )
    converter = DocumentConverter(
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline)}
    )
    kwargs: dict[str, Any] = {"raises_on_error": False}
    if options.page_range:
        kwargs["page_range"] = options.page_range
    return converter.convert(path, **kwargs)


def parse_pdf(
    pdf: Path,
    processed_dir: Path,
    options: ParseOptions | None = None,
    *,
    force: bool = False,
    converter: Converter = docling_converter,
) -> ParseOutcome:
    """Parse one PDF into processed_dir, or skip it if an up-to-date cache exists."""
    options = options or ParseOptions()
    processed_dir.mkdir(parents=True, exist_ok=True)
    sha = sha256_file(pdf)
    if not force and is_cached(pdf, processed_dir, options, sha):
        log.info("cached  %s", pdf.name)
        return "cached"

    doc_path, meta_path = cache_paths(pdf, processed_dir)
    meta_path.unlink(missing_ok=True)  # invalidate first: a crash below must not look complete

    log.info("parsing %s ...", pdf.name)
    started = time.perf_counter()
    result = converter(pdf, options)
    seconds = round(time.perf_counter() - started, 1)

    status = str(getattr(result.status, "value", result.status))
    errors = [str(getattr(e, "error_message", e)) for e in result.errors]
    if status not in ("success", "partial_success"):
        raise RuntimeError(f"docling failed on {pdf.name} ({status}): {errors[:3]}")
    if status == "partial_success":
        log.warning("partial parse of %s: %s", pdf.name, errors[:3])

    from docling_core.types.doc.base import ImageRefMode

    tmp_doc = doc_path.with_name(f".{doc_path.name}.tmp")
    # Placeholders instead of embedded page images keep each file to a few MB.
    result.document.save_as_json(tmp_doc, image_mode=ImageRefMode.PLACEHOLDER)
    os.replace(tmp_doc, doc_path)

    meta = ParseMeta(
        source_file=pdf.name,
        source_sha256=sha,
        docling_version=docling_version(),
        options=options,
        options_fingerprint=options.fingerprint(),
        status=status,
        num_pages=len(result.document.pages),
        seconds=seconds,
        parsed_at=datetime.now(UTC),
        errors=errors,
    )
    _atomic_write_text(meta_path, meta.model_dump_json(indent=2))
    log.info("parsed  %s: %d pages in %.0fs", pdf.name, meta.num_pages, seconds)
    return "parsed"


def load_parsed(pdf_stem: str, processed_dir: Path) -> DoclingDocument:
    """Load a cached DoclingDocument (used by the later ingestion steps)."""
    from docling_core.types.doc.document import DoclingDocument

    return DoclingDocument.load_from_json(processed_dir / f"{pdf_stem}{DOC_SUFFIX}")


def summarise(processed_dir: Path) -> list[dict[str, Any]]:
    """One row per cached document, for a quick look at what has been parsed."""
    rows = []
    for meta_path in sorted(processed_dir.glob(f"*{META_SUFFIX}")):
        meta = read_meta(meta_path)
        if meta:
            rows.append(
                json.loads(
                    meta.model_dump_json(include={"source_file", "status", "num_pages", "seconds"})
                )
            )
    return rows
