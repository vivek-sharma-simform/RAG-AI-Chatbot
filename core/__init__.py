"""Shared building blocks used by ingestion, agent, api and guardrails."""

import os
from pathlib import Path

# fastembed (the embedding, BM25 and reranker models, including those qdrant-client loads)
# caches downloads in the system temp folder by default, which a reboot wipes: the next
# question would re-download ~1 GB. Keep them in a permanent folder unless one is set.
os.environ.setdefault("FASTEMBED_CACHE_PATH", str(Path.home() / ".cache" / "fastembed"))
# Presidio imports torch (about 4 s, and ~1 GB in an image) only to look for a GPU; we run on CPU.
os.environ.setdefault("PRESIDIO_DEVICE", "cpu")
