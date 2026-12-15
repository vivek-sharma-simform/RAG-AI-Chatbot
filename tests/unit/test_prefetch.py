"""The image's model prefetch must download exactly the models the app loads."""

from agent.tools import vector_search
from guardrails.input import pii
from ingestion.loaders import chunks_to_qdrant
from scripts import prefetch_models


def test_prefetch_matches_the_models_the_app_uses() -> None:
    assert prefetch_models.DENSE_MODEL == chunks_to_qdrant.DENSE_MODEL
    assert prefetch_models.SPARSE_MODEL == chunks_to_qdrant.SPARSE_MODEL
    assert prefetch_models.RERANKER == vector_search.RERANKER
    assert prefetch_models.SPACY_REPO == pii.SPACY_REPO
    assert prefetch_models.SPACY_REVISION == pii.SPACY_REVISION
