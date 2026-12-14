"""Step 5 against the local Qdrant: reloads skip unchanged files, hybrid search filters."""

import json
from pathlib import Path

import pytest
from qdrant_client import QdrantClient

from core.settings import get_settings
from ingestion.loaders.chunks_to_qdrant import (
    COLLECTION,
    Encoder,
    doc_filter,
    ensure_collection,
    load_file,
    search,
)

pytestmark = pytest.mark.integration
DOC = "zz-test_annual-report_fy2025"


def chunk(n: int, text: str) -> dict[str, object]:
    return {"id": f"00000000-0000-4000-8000-00000000000{n}", "doc": DOC, "company": "zz-test",
            "fiscal_year": "FY2025", "section": "mdna", "heading": "", "kind": "text",
            "page_start": n, "page_end": n, "tokens": 10, "text": text}  # fmt: skip


def test_load_skip_and_search(tmp_path: Path) -> None:
    in_file = tmp_path / f"{DOC}.jsonl"
    rows = [chunk(1, "Employee attrition fell to 13.3%."), chunk(2, "Revenue grew in Europe.")]
    in_file.write_text("".join(json.dumps(r) + "\n" for r in rows))

    client = QdrantClient(url=get_settings().qdrant_url)
    encoder = Encoder()
    ensure_collection(client)
    try:
        assert load_file(client, encoder, in_file, force=False) == 2
        assert load_file(client, encoder, in_file, force=False) == 0  # unchanged: skipped
        assert client.count(COLLECTION, count_filter=doc_filter(DOC)).count == 2

        hits = search(client, encoder, "staff attrition rate", company="zz-test", limit=2)
        assert hits[0].payload is not None
        assert hits[0].payload["page_start"] == 1
        assert search(client, encoder, "attrition", company="zz-none") == []
    finally:
        client.delete(COLLECTION, points_selector=doc_filter(DOC))
