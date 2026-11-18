"""Download the annual-report corpus listed in data/manifest.csv into data/raw/.

Idempotent: files already present with the right sha256 are skipped. Downloads resume
after a dropped connection, and every file is hash-checked before it lands in data/raw/.

    python scripts/download_reports.py                 # everything missing
    python scripts/download_reports.py --company tcs   # one company
    python scripts/download_reports.py --verify-only   # just check what is on disk
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import sys
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MANIFEST = REPO_ROOT / "data" / "manifest.csv"
DEFAULT_RAW_DIR = REPO_ROOT / "data" / "raw"

# NSE's archive refuses obvious bots; a browser-like UA plus a Referer is enough.
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0 Safari/537.36"
    ),
    "Referer": "https://www.nseindia.com/",
    "Accept": "application/pdf,application/zip,*/*",
}
CHUNK = 256 * 1024


@dataclass(frozen=True)
class Report:
    company: str
    fiscal_year: str
    filename: str
    source_url: str
    sha256: str


def read_manifest(path: Path) -> list[Report]:
    with path.open(newline="", encoding="utf-8") as f:
        return [
            Report(
                company=row["company"],
                fiscal_year=row["fiscal_year"],
                filename=row["filename"],
                source_url=row["source_url"],
                sha256=row["sha256"].lower(),
            )
            for row in csv.DictReader(f)
            if row["filename"]  # rows for unobtainable reports have no filename
        ]


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def is_valid(path: Path, expected_sha256: str) -> bool:
    return path.is_file() and sha256_of(path) == expected_sha256


def extract_single_pdf(zip_bytes: bytes) -> bytes:
    """NSE sometimes serves a .zip holding exactly one PDF; return that PDF."""
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        pdfs = [n for n in zf.namelist() if n.lower().endswith(".pdf")]
        if len(pdfs) != 1:
            raise ValueError(f"expected one PDF in zip, found {len(pdfs)}: {pdfs}")
        return zf.read(pdfs[0])


def fetch_resumable(url: str, dest: Path, *, attempts: int = 20, timeout: int = 120) -> None:
    """Download url to dest, resuming from dest's current size after each failure."""
    for attempt in range(1, attempts + 1):
        have = dest.stat().st_size if dest.exists() else 0
        headers = dict(HEADERS)
        if have:
            headers["Range"] = f"bytes={have}-"
        request = urllib.request.Request(url, headers=headers)  # noqa: S310 (URLs come from the reviewed manifest)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as resp:  # noqa: S310
                # 206 = server honoured the Range; 200 = it sent the whole file again.
                mode = "ab" if have and resp.status == 206 else "wb"
                with dest.open(mode) as out:
                    while block := resp.read(CHUNK):
                        out.write(block)
            return
        except urllib.error.HTTPError as exc:
            if exc.code == 416:  # range not satisfiable: we already have it all
                return
            if exc.code in (403, 404, 410):
                raise
            print(f"    attempt {attempt}: HTTP {exc.code}, retrying", file=sys.stderr)
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            print(f"    attempt {attempt}: {exc}, retrying", file=sys.stderr)
        time.sleep(min(30, 2 * attempt))
    raise RuntimeError(f"gave up on {url} after {attempts} attempts")


Fetcher = Callable[[str, Path], None]


def download_report(report: Report, raw_dir: Path, fetch: Fetcher = fetch_resumable) -> str:
    """Make raw_dir/report.filename exist with the manifest hash. Returns a status word."""
    target = raw_dir / report.filename
    if is_valid(target, report.sha256):
        return "present"

    is_zip = report.source_url.lower().split("?")[0].endswith(".zip")
    part = raw_dir / f".{report.filename}.{'zip' if is_zip else 'pdf'}.part"
    fetch(report.source_url, part)

    data = part.read_bytes()
    if is_zip:
        data = extract_single_pdf(data)
    if hashlib.sha256(data).hexdigest() != report.sha256:
        part.unlink(missing_ok=True)  # a bad partial would poison the next resume
        raise ValueError(f"sha256 mismatch for {report.filename}; source may have changed")

    target.write_bytes(data)
    part.unlink(missing_ok=True)
    return "downloaded"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--raw-dir", type=Path, default=DEFAULT_RAW_DIR)
    parser.add_argument("--company", help="only this company slug, e.g. tcs")
    parser.add_argument("--verify-only", action="store_true", help="check hashes, download nothing")
    args = parser.parse_args(argv)

    reports = read_manifest(args.manifest)
    if args.company:
        reports = [r for r in reports if r.company == args.company]
        if not reports:
            parser.error(f"no reports for company {args.company!r} in {args.manifest}")
    args.raw_dir.mkdir(parents=True, exist_ok=True)

    failures = 0
    for i, report in enumerate(reports, 1):
        label = f"[{i}/{len(reports)}] {report.filename}"
        if args.verify_only:
            ok = is_valid(args.raw_dir / report.filename, report.sha256)
            print(f"{label}: {'ok' if ok else 'MISSING or CHANGED'}")
            failures += not ok
            continue
        print(f"{label}: ...", flush=True)
        try:
            print(f"{label}: {download_report(report, args.raw_dir)}")
        except Exception as exc:  # report every failure, keep going with the rest
            failures += 1
            print(f"{label}: FAILED ({exc})", file=sys.stderr)

    print(f"\n{len(reports) - failures}/{len(reports)} OK")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
