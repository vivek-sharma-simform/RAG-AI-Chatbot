"""GET /sources/{doc}.pdf: the cited annual report, so a citation can open its page
(the UI links to /sources/<doc>.pdf#page=N; browsers' PDF viewers honour #page).

Only the reports listed in data/manifest.csv are served, by exact name, so no path in the URL
can reach any other file. The PDFs are not in git: this serves whatever data/raw holds.
"""

import csv
from functools import cache
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

router = APIRouter(tags=["sources"])

MANIFEST = Path("data/manifest.csv")
RAW = Path("data/raw")


@cache
def known_docs() -> frozenset[str]:
    if not MANIFEST.exists():
        return frozenset()
    with MANIFEST.open(encoding="utf-8") as f:
        return frozenset(Path(row["filename"]).stem for row in csv.DictReader(f))


@router.get("/sources/{doc}.pdf")
async def source(doc: str) -> FileResponse:
    path = RAW / f"{doc}.pdf"
    if doc not in known_docs() or not path.is_file():
        raise HTTPException(404, f"No source document named {doc!r}.")
    inline = {"Content-Disposition": f'inline; filename="{doc}.pdf"'}  # open, don't download
    return FileResponse(path, media_type="application/pdf", headers=inline)
