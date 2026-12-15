"""The UI's live pipeline diagram (ui/pipeline.py), driven by /chat SSE events."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ui"))

from pipeline import Pipeline


def states(pipe: Pipeline) -> dict[str, str]:
    return {k: s.state for k, s in pipe.stages.items()}


def test_an_sql_question_lights_up_stage_by_stage() -> None:
    pipe = Pipeline()
    assert pipe.stages["guard"].state == "active"
    pipe.update("guard", {"pii_masked": ["<EMAIL>"]})
    assert pipe.stages["guard"].detail[0].startswith("Found and masked <EMAIL>")
    assert pipe.stages["router"].state == "active"
    pipe.update("step", {"node": "router", "route": "sql", "tools": ["sql_query"],
                         "reason": "One metric, one company, one year.",
                         "plan": ["TCS revenue FY2025"]})  # fmt: skip
    router = pipe.stages["router"].detail
    assert router[0].startswith("SQL route:")
    assert "Router's reasoning: “One metric, one company, one year.”" in router
    assert "Planned step 1: TCS revenue FY2025" in router
    assert pipe.stages["vector_search"].detail[0].startswith("Not needed: the router planned no")
    assert states(pipe)["sql_query"] == "active"
    assert states(pipe)["vector_search"] == states(pipe)["calculator"] == "skipped"
    pipe.update("tool", {"tool": "sql_query", "company": "TCS", "metric": "revenue",
                         "fiscal_years": ["FY2025"], "ok": True, "values": [
                             {"year": "FY2025", "value": 255324, "unit": "INR crore",
                              "doc": "tcs", "page": 182}]})  # fmt: skip
    assert "→ TCS revenue FY2025 = 255,324 INR crore (source: tcs p.182)" in (
        pipe.stages["sql_query"].detail
    )
    pipe.update("step", {"node": "execute"})
    pipe.update("reset", {"attempt": 1})
    pipe.update("token", {"text": "₹2,55,324"})
    assert pipe.stages["writer"].state == "active"
    pipe.update("step", {"node": "writer"})
    pipe.update("step", {"node": "reflection", "verified": True})
    pipe.update("traced", {"trace_id": "abc123", "url": "http://lf/trace/abc123"})
    pipe.update("answer", {"behavior": "answer", "citations": [{}], "trace_url": "x"})
    final = states(pipe)
    assert final["writer"] == final["reflection"] == final["answer"] == final["langfuse"] == "done"
    assert pipe.stages["langfuse"].link == "http://lf/trace/abc123"
    assert 'href="http://lf/trace/abc123"' in pipe.html()


def test_retrieval_shows_how_chunks_were_selected() -> None:
    pipe = Pipeline()
    pipe.update("step", {"node": "router", "route": "rag", "tools": ["vector_search"]})
    pipe.update("tool", {"tool": "vector_search", "query": "Infosys risks",
                         "companies": ["infosys"],
                         "years": ["FY2025"], "candidates": 50, "reranked": 20, "seconds": 1.2,
                         "kept": [{"doc": "infosys_ar", "page": 101, "score": 0.91}]})  # fmt: skip
    detail = pipe.stages["vector_search"].detail
    assert (
        detail[1]
        == "1. Filter: the query names infosys FY2025, so only those reports are searched."
    )
    assert "50 candidate passages" in detail[2] and "top 20" in detail[3]
    assert detail[4].startswith("4. Kept the best 1 of 1 allowed")
    assert "• infosys_ar p.101: score 0.91" in detail


def test_a_refusal_skips_tools_writer_and_reflection() -> None:
    pipe = Pipeline()
    pipe.update("step", {"node": "router", "route": "refuse", "tools": []})
    s = states(pipe)
    assert s["writer"] == s["reflection"] == s["sql_query"] == "skipped"
    assert s["answer"] == "active"
    assert "without any lookups" in pipe.stages["vector_search"].detail[0]


def test_a_rejected_draft_shows_the_retry_then_errors_land_on_the_active_stage() -> None:
    pipe = Pipeline()
    pipe.update("step", {"node": "reflection", "verified": False, "feedback": "uncited claim"})
    assert pipe.stages["reflection"].state == "retry"
    pipe.update("reset", {"attempt": 2})
    assert pipe.stages["writer"].detail == ["Draft 2: rewriting with the reviewer's feedback."]
    pipe.update("error", {"detail": "x", "cause": "ServiceUnavailableError from gemini: busy"})
    assert pipe.stages["writer"].state == "error"


def test_model_output_is_escaped_and_the_diagram_round_trips() -> None:
    pipe = Pipeline()
    pipe.update("error", {"cause": "<script>alert(1)</script>"})
    assert "<script>" not in pipe.html()
    assert Pipeline.from_dict(pipe.to_dict()).to_dict() == pipe.to_dict()


def test_the_flowchart_shows_the_path_taken() -> None:
    pipe = Pipeline()
    pipe.update("guard", {"pii_masked": []})
    pipe.update("step", {"node": "router", "route": "sql", "tools": ["sql_query", "calculator"]})
    assert pipe.edge_state("router", "sql_query") == "flow"  # data is moving there now
    assert pipe.edge_state("router", "vector_search") == "off"  # path not taken
    pipe.update("tool", {"tool": "sql_query", "company": "tcs", "metric": "revenue", "ok": True,
                         "values": [{"year": "FY2024", "value": 240893, "unit": "crore",
                                     "doc": "d", "page": 1},
                                    {"year": "FY2025", "value": 255324, "unit": "crore",
                                     "doc": "d", "page": 2}]})  # fmt: skip
    pipe.update("tool", {"tool": "calculator", "operation": "growth_pct", "ok": True,
                         "value": 5.99, "formula": "(255324 - 240893) / 240893 x 100"})  # fmt: skip
    assert pipe.stages["router"].headline == "SQL route"
    assert pipe.stages["sql_query"].headline == "2 figures"
    assert pipe.stages["calculator"].headline == "growth_pct = 5.99"
    assert pipe.edge_state("router", "sql_query") == "used"
    assert "data:image/svg+xml;base64," in pipe.html()
    svg = pipe.svg()
    assert "<svg" in svg and "SQL route" in svg and "e-off" in svg and "e-used" in svg


def test_a_refusal_takes_the_direct_path_and_a_rewrite_lights_the_loop() -> None:
    refusal = Pipeline()
    refusal.update("step", {"node": "router", "route": "refuse", "tools": []})
    assert 'class="e e-flow" marker-end="url(#fs-a-flow)" d="M295' in refusal.svg()
    rewrite = Pipeline()
    rewrite.update("step", {"node": "reflection", "verified": False, "feedback": "uncited"})
    assert rewrite.retried and "e-retry" in rewrite.svg()


def test_an_unverified_answer_is_flagged_and_every_calculation_counts() -> None:
    pipe = Pipeline()
    for op, value in (("growth_pct", 6.5), ("difference", 7142.0)):
        pipe.update("tool", {"tool": "calculator", "operation": op, "ok": True, "value": value,
                             "formula": "x"})  # fmt: skip
    assert pipe.stages["calculator"].headline == "growth_pct = 6.5 (+1)"
    pipe.update("step", {"node": "reflection", "verified": False, "feedback": "uncited"})
    pipe.update("answer", {"behavior": "answer", "citations": [{}], "verified": False})
    assert pipe.stages["reflection"].headline == "unverified ⚠"
    assert "Not fully verified" in pipe.stages["answer"].detail[-1]


def test_the_answer_card_says_what_is_happening_until_the_final_answer() -> None:
    pipe = Pipeline()
    assert pipe.status() == "Checking your question for personal data…"
    pipe.update("guard", {"pii_masked": []})
    assert pipe.status() == "Planning how to answer…"
    pipe.update("step", {"node": "router", "route": "rag", "tools": ["vector_search"]})
    assert pipe.status() == "Searching the reports…"
    pipe.update("step", {"node": "execute"})
    pipe.update("reset", {"attempt": 1})
    assert pipe.status() == "Writing draft 1…"
    pipe.update("step", {"node": "writer"})
    assert pipe.status() == "Checking every claim against the sources…"
    pipe.update("step", {"node": "reflection", "verified": False, "feedback": "x"})
    assert pipe.status() == "A claim wasn't backed by the sources: rewriting the answer…"
    pipe.update("answer", {"behavior": "answer", "citations": []})
    assert pipe.status() is None


def test_a_rewritten_draft_is_shown_as_being_checked_again() -> None:
    pipe = Pipeline()
    pipe.update("step", {"node": "reflection", "verified": False, "feedback": "x"})
    pipe.update("reset", {"attempt": 2})
    pipe.update("step", {"node": "writer"})
    assert pipe.status() == "Checking every claim against the sources…"
    assert pipe.retried  # the rewrite loop stays lit on the chart


def test_a_rewritten_follow_up_is_shown() -> None:
    pipe = Pipeline()
    pipe.update("memory", {"original": "And in FY2024?", "question": "TCS revenue FY2024?",
                           "changed": True, "turns": 1})  # fmt: skip
    assert "follow-up ↻" in pipe.svg()
    cards = pipe.cards()
    assert "Conversation memory" in cards and "TCS revenue FY2024?" in cards
    assert Pipeline.from_dict(pipe.to_dict()).memory == pipe.memory
