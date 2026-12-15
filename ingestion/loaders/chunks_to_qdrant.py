"""Step 5: embed chunks and load them into Qdrant for hybrid (dense + BM25) search.

Reads data/chunks/<name>.jsonl and upserts one point per chunk into the `report_chunks`
collection. Each point has two vectors:

- `dense`: BAAI/bge-small-en-v1.5 (384 dims, cosine), for meaning.
- `bm25`: word counts from fastembed's Qdrant/bm25 model; Qdrant applies IDF at query time,
  so exact words like "attrition" or "FY2025" still match.

The payload holds the chunk's text and metadata (company, fiscal_year, section, pages) and
`doc_hash`, the hash of the chunk file. A report whose points already carry the current hash
is skipped; otherwise its old points are deleted and the new ones upserted.

Both models run locally: qdrant-client embeds any `models.Document` with fastembed, so this
file has no embedding code.

    uv run python -m ingestion.loaders.chunks_to_qdrant                       # all reports
    uv run python -m ingestion.loaders.chunks_to_qdrant --company tcs --fy fy2025 --force
    uv run python -m ingestion.loaders.chunks_to_qdrant --query "TCS attrition" --company tcs
"""

import argparse
import hashlib
import json
import time
from pathlib import Path

from qdrant_client import QdrantClient, models

from core.settings import get_settings

COLLECTION = "report_chunks"
DENSE_MODEL = "BAAI/bge-small-en-v1.5"
SPARSE_MODEL = "Qdrant/bm25"
# bge v1.5 wants this prefix on queries only, never on passages.
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
BATCH = 256
FILTER_FIELDS = ("doc", "company", "fiscal_year", "section", "kind")


def connect() -> QdrantClient:
    settings = get_settings()
    api_key = settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None
    return QdrantClient(url=settings.qdrant_url, api_key=api_key)


def vectors(text: str, query: bool = False) -> dict[str, models.Document]:
    """Both vectors of a text, as Documents that qdrant-client embeds on upsert or search."""
    dense = QUERY_PREFIX + text if query else text
    return {
        "dense": models.Document(text=dense, model=DENSE_MODEL),
        "bm25": models.Document(text=text, model=SPARSE_MODEL),
    }


def ensure_collection(client: QdrantClient) -> None:
    """Create the collection and its payload indexes once."""
    if client.collection_exists(COLLECTION):
        return
    client.create_collection(
        COLLECTION,
        vectors_config={"dense": models.VectorParams(size=384, distance=models.Distance.COSINE)},
        sparse_vectors_config={"bm25": models.SparseVectorParams(modifier=models.Modifier.IDF)},
    )
    for field in FILTER_FIELDS:
        client.create_payload_index(COLLECTION, field, models.PayloadSchemaType.KEYWORD)


def doc_filter(doc: str) -> models.Filter:
    return models.Filter(
        must=[models.FieldCondition(key="doc", match=models.MatchValue(value=doc))]
    )


def loaded_hash(client: QdrantClient, doc: str) -> str | None:
    """The doc_hash of a report's points in Qdrant, or None if it has none."""
    points, _ = client.scroll(COLLECTION, scroll_filter=doc_filter(doc), limit=1)
    return points[0].payload.get("doc_hash") if points and points[0].payload else None


def load_file(client: QdrantClient, in_file: Path, force: bool) -> int:
    """Embed and upsert one report's chunks; return how many were written (0 if skipped)."""
    raw = in_file.read_bytes()
    doc_hash = hashlib.sha256(raw).hexdigest()
    chunks = [json.loads(line) for line in raw.decode().splitlines() if line.strip()]
    doc = chunks[0]["doc"]
    if not force and loaded_hash(client, doc) == doc_hash:
        print(f"skip {doc}: already loaded")
        return 0

    started = time.perf_counter()
    client.delete(COLLECTION, points_selector=models.FilterSelector(filter=doc_filter(doc)))
    points = [
        models.PointStruct(
            id=c["id"],
            vector=vectors(c["text"]),
            payload={k: v for k, v in c.items() if k != "id"} | {"doc_hash": doc_hash},
        )
        for c in chunks
    ]
    for start in range(0, len(points), BATCH):
        client.upsert(COLLECTION, points=points[start : start + BATCH])
    print(f"{doc}: {len(chunks)} chunks in {time.perf_counter() - started:.0f}s")
    return len(chunks)


def search(
    client: QdrantClient,
    query: str,
    company: str | list[str] | None = None,
    fiscal_year: str | list[str] | None = None,
    limit: int = 5,
    candidates: int = 20,
) -> list[models.ScoredPoint]:
    """Hybrid search: the top `candidates` by each vector, fused with reciprocal rank fusion.

    company and fiscal_year filter both vectors; a list matches any of its values.
    """
    conditions = []
    for key, value in (("company", company), ("fiscal_year", fiscal_year)):
        if isinstance(value, list):
            conditions.append(models.FieldCondition(key=key, match=models.MatchAny(any=value)))
        elif value:
            conditions.append(models.FieldCondition(key=key, match=models.MatchValue(value=value)))
    where = models.Filter(must=conditions) if conditions else None
    return client.query_points(
        COLLECTION,
        prefetch=[
            models.Prefetch(query=doc, using=name, filter=where, limit=candidates)
            for name, doc in vectors(query, query=True).items()
        ],
        query=models.FusionQuery(fusion=models.Fusion.RRF),
        limit=limit,
    ).points


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--company", help="only this company, e.g. tcs")
    parser.add_argument("--fy", help="only this fiscal year, e.g. fy2025")
    parser.add_argument("--force", action="store_true", help="reload even if unchanged")
    parser.add_argument("--in-dir", type=Path, default=Path("data/chunks"))
    parser.add_argument("--query", help="search instead of loading")
    args = parser.parse_args()

    client = connect()

    if args.query:
        fy = args.fy.upper() if args.fy else None
        for hit in search(client, args.query, args.company, fy):
            p = hit.payload or {}
            print(f"{hit.score:.3f}  {p['doc']} p{p['page_start']}  {p['text'][:150]!r}")
        return

    ensure_collection(client)
    pattern = f"{args.company or '*'}_*_{args.fy or '*'}.jsonl"
    files = sorted(args.in_dir.glob(pattern))
    if not files:
        raise SystemExit(f"no chunk files match {args.in_dir / pattern}")
    total = sum(load_file(client, f, args.force) for f in files)
    count = client.count(COLLECTION).count
    print(f"wrote {total} chunks; collection now holds {count}")


if __name__ == "__main__":
    main()
