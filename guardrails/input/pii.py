"""PII masking with Microsoft Presidio: the question before any model sees it, and every trace
payload before it leaves the process (core.tracing's Langfuse mask hook calls mask_text).

Presidio finds each entity with a recognizer: a pattern plus, where one exists, a checksum
(Aadhaar's Verhoeff digit, a card's Luhn digit) and context words ("PAN", "phone") that raise
the score. That is what the regexes it replaces could not do: a random 12-digit number is not
an Aadhaar, and an Indian mobile is found in any of its usual spellings.

What is masked: contact details and identity documents (email, phone, Aadhaar, PAN, passport,
voter ID, card, IBAN, IP address). Names are not: the questions are about public annual reports
and name their executives ("What did Salil Parekh say about AI?"), and masking those would turn
answerable questions into refusals. Report figures (₹2,55,324 crore, 98,215.87 million) are never
mistaken for phone numbers; tests/unit/test_pii.py checks both.

spaCy (tokens and lemmas, for the context words) loads from a pinned Hugging Face snapshot in
the local cache, like the embedding models, so after the first download it runs offline.
"""

import warnings
from functools import cache

import tldextract
from huggingface_hub import snapshot_download
from presidio_analyzer import AnalyzerEngine, RecognizerRegistry
from presidio_analyzer.nlp_engine import NlpEngineProvider
from presidio_analyzer.predefined_recognizers import (
    CreditCardRecognizer,
    EmailRecognizer,
    IbanRecognizer,
    InAadhaarRecognizer,
    InPanRecognizer,
    InPassportRecognizer,
    InVoterRecognizer,
    IpRecognizer,
    PhoneRecognizer,
)

SPACY_REPO = "spacy/en_core_web_sm"
SPACY_REVISION = "8fb6f8155286360bf5486fe399e2738d1df7ded2"  # en_core_web_sm 3.7.1
THRESHOLD = 0.4  # a bare 10-digit mobile scores 0.4; context words push real ones higher

LABELS = {
    "EMAIL_ADDRESS": "<EMAIL>",
    "PHONE_NUMBER": "<PHONE>",
    "IN_AADHAAR": "<AADHAAR>",
    "IN_PAN": "<PAN>",
    "IN_PASSPORT": "<PASSPORT>",
    "IN_VOTER": "<VOTER_ID>",
    "CREDIT_CARD": "<CARD>",
    "IBAN_CODE": "<IBAN>",
    "IP_ADDRESS": "<IP>",
}

# The public-suffix list bundled with tldextract; its default fetches it from the web per
# process, which is slow and fails behind TLS interception.
_OFFLINE_TLD = tldextract.TLDExtract(suffix_list_urls=())


class OfflineEmailRecognizer(EmailRecognizer):
    def validate_result(self, pattern_text: str) -> bool:
        return _OFFLINE_TLD(pattern_text).fqdn != ""


def spacy_model() -> str:
    """Path to the pinned spaCy model: the local cache if present, else downloaded once."""
    try:
        return snapshot_download(SPACY_REPO, revision=SPACY_REVISION, local_files_only=True)
    except Exception:
        return snapshot_download(SPACY_REPO, revision=SPACY_REVISION, ignore_patterns=["*.whl"])


@cache
def analyzer() -> AnalyzerEngine:
    model: dict[str, str] = {"lang_code": "en", "model_name": spacy_model()}
    config = {"nlp_engine_name": "spacy", "models": [model]}
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message=r".*\[W095\]")  # 3.7 model on spaCy 3.8
        nlp = NlpEngineProvider(nlp_configuration=config).create_engine()
    registry = RecognizerRegistry(supported_languages=["en"])
    for recognizer in (
        OfflineEmailRecognizer(),
        PhoneRecognizer(supported_regions=("IN", "US", "GB")),
        InAadhaarRecognizer(),
        InPanRecognizer(),
        InPassportRecognizer(),
        InVoterRecognizer(),
        CreditCardRecognizer(),
        IbanRecognizer(),
        IpRecognizer(),
    ):
        registry.add_recognizer(recognizer)
    return AnalyzerEngine(nlp_engine=nlp, registry=registry, supported_languages=["en"])


def find(text: str) -> list[tuple[str, int, int]]:
    """(entity, start, end) for each PII span, overlaps resolved to the longest."""
    results = analyzer().analyze(text, language="en", score_threshold=THRESHOLD)
    spans: list[tuple[str, int, int]] = []
    for r in sorted(results, key=lambda r: (r.start, -(r.end - r.start))):
        if spans and r.start < spans[-1][2]:
            continue  # inside a span already kept
        spans.append((r.entity_type, r.start, r.end))
    return spans


def mask_text(text: str) -> str:
    """The text with each PII span replaced by its label, e.g. <EMAIL>."""
    if not text.strip():
        return text
    for entity, start, end in reversed(find(text)):
        text = text[:start] + LABELS.get(entity, "<PII>") + text[end:]
    return text
