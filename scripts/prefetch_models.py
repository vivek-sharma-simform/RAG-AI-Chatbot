"""Download every local model the app uses, so a server never downloads at runtime.

Standalone (no app imports), so the image build can run it before copying the code and keep
the ~1 GB of models cached across code changes. tests/unit/test_prefetch.py checks these
names against the app's own constants. Models land in FASTEMBED_CACHE_PATH (fastembed) and
the Hugging Face cache (spaCy).
"""

from fastembed import SparseTextEmbedding, TextEmbedding
from fastembed.rerank.cross_encoder import TextCrossEncoder
from huggingface_hub import snapshot_download

DENSE_MODEL = "BAAI/bge-small-en-v1.5"  # ingestion.loaders.chunks_to_qdrant
SPARSE_MODEL = "Qdrant/bm25"  # ingestion.loaders.chunks_to_qdrant
RERANKER = "BAAI/bge-reranker-base"  # agent.tools.vector_search
SPACY_REPO = "spacy/en_core_web_sm"  # guardrails.input.pii
SPACY_REVISION = "8fb6f8155286360bf5486fe399e2738d1df7ded2"


def main() -> None:
    list(TextEmbedding(DENSE_MODEL).embed(["warm up"]))
    list(SparseTextEmbedding(SPARSE_MODEL).embed(["warm up"]))
    list(TextCrossEncoder(RERANKER).rerank("warm up", ["warm up"]))
    snapshot_download(SPACY_REPO, revision=SPACY_REVISION, ignore_patterns=["*.whl"])
    print("models ready:", DENSE_MODEL, SPARSE_MODEL, RERANKER, SPACY_REPO)


if __name__ == "__main__":
    main()
