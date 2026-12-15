"""FinSight chat UI (Streamlit). It talks to the API like any other client.

    uv run streamlit run ui/app.py          # http://localhost:8501; the API must be running

On Streamlit Community Cloud (FINSIGHT_EMBEDDED=1) ui/cloud.py starts the API, Qdrant and the
models on the same machine first.

The agent's steps stream in as they happen, then the answer with its citations (each opens
the report at the cited page) and thumbs up/down, which the API stores as a Langfuse score.
Visitors paste their own Groq key (required) and optionally a Gemini key: kept in this browser
session only and sent with each question, never stored by FinSight.
"""

import json
import os
import time
import uuid
from collections.abc import Iterator
from typing import Any

import cloud  # ui/cloud.py: starts the back end here on Streamlit Community Cloud
import httpx
import streamlit as st
from pipeline import Pipeline  # ui/pipeline.py: Streamlit puts this folder on the path

# Standalone on purpose (no imports from the backend), so the UI deploys on its own.
API = os.environ.get("API_URL", "http://localhost:8000").rstrip("/")  # from this server
# The API as the visitor's browser reaches it (source PDF links); differs inside containers.
PUBLIC_API = os.environ.get("PUBLIC_API_URL", API).rstrip("/")
# Where citation links open the PDF: the API's /sources route by default; on Streamlit Cloud only
# the UI is public, so SOURCES_URL points at the public dataset's pdfs/ folder instead.
SOURCES = os.environ.get("SOURCES_URL", f"{PUBLIC_API}/sources").rstrip("/")
MAX_TURNS = 3  # earlier question/answer pairs sent with a question (the API's limit)
EXAMPLES = [
    "What was TCS's consolidated revenue in FY2025?",
    "Compare Infosys and TCS consolidated profit for FY2026.",
    "What risks did Infosys disclose in FY2025?",
    "What was Persistent's revenue CAGR from FY2024 to FY2026?",
]
STEP_TEXT = {
    "router": "Router: planned the route",
    "execute": "Tools: looked up the reports",
    "writer": "Writer: drafted the answer",
    "reflection": "Reflection: checked every claim against the sources",
    "respond": "Replied without lookups",
}


def sse(response: httpx.Response) -> Iterator[tuple[str, dict[str, Any]]]:
    """(event, data) pairs from a Server-Sent Events response."""
    name, data = "message", ""
    for line in response.iter_lines():
        if line.startswith("event:"):
            name = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            data += line.split(":", 1)[1].strip()
        elif not line and data:
            yield name, json.loads(data)
            name, data = "message", ""


def describe(step: dict[str, Any]) -> list[str]:
    """Markdown lines for one finished graph node, for the "How this was answered" log."""
    node = step["node"]
    lines = [f"**{STEP_TEXT.get(node, node)}** (`{node}`)"]
    if node == "router" and "route" in step:
        lines.append(f"- route: **{step['route']}**, because: {step.get('reason', '')}")
        lines += [f"- planned: {item}" for item in step.get("plan") or []] or ["- no lookups"]
    elif node == "execute":
        lines.append(f"- {step.get('chunks', 0)} passages, {step.get('metrics', 0)} database "
                     f"lookups, {step.get('calculations', 0)} calculations")  # fmt: skip
        lines += [f"- passage: {p}" for p in step.get("passages", [])[:8]]
        lines += [f"- figure (SQL): {f}" for f in step.get("figures", [])]
        lines += [f"- calculator: {c}" for c in step.get("calcs", [])]
    elif node == "reflection":
        verdict = "passed" if step.get("verified") else f"rejected: {step.get('feedback', '')}"
        lines.append(f"- grounding check {verdict}")
    return lines


def describe_llm(call: dict[str, Any]) -> str:
    fallback = f" (fell back from {call['fallback_from']})" if call.get("fallback_from") else ""
    usd = f", ${call['usd']:.5f}" if call.get("usd") else ""
    retries = f", {call['retries']} retries" if call.get("retries") else ""
    tokens = f"{call.get('tokens_in', 0)} in / {call.get('tokens_out', 0)} out tokens"
    took = f"{call.get('seconds', 0)} s"
    return f"- LLM `{call['call']}`: **{call['model']}**{fallback}, {tokens}, {took}{usd}{retries}"


def citations_md(citations: list[dict[str, Any]]) -> str:
    seen, lines = set(), []
    for c in citations:
        if (c["doc"], c["page"]) in seen:
            continue
        seen.add((c["doc"], c["page"]))
        page = f"#page={c['page']}" if c["page"] else ""
        label = f"{c['doc']}" + (f", p.{c['page']}" if c["page"] else "")
        lines.append(f"- [{label}]({SOURCES}/{c['doc']}.pdf{page})")
    return "\n".join(lines)


def answer_card(text: str, *, key: str, working: str | None = None) -> None:
    """The answer, highlighted so it stands out from the process details around it. While
    `working` is set the answer isn't final yet: say what is happening above the draft."""
    with st.container(key=f"answer-{key}"):
        st.markdown("**💬 Answer**")
        if working:
            st.caption(f"⏳ {working}")
        if text:
            st.markdown(text)


def draw(live: Any, pipe: Pipeline, text: str, log: list[str], *, typing: bool) -> None:
    """Redraw the turn in progress: the answer so far on top, then the live flowchart, then
    the explanation cards and text log."""
    with live.container():
        shown = text + (" ▌" if typing else "") if text else ""
        working = pipe.status()
        if working and text:
            working += " (draft: not final until it passes the check)"
        answer_card(shown, key=f"live-{time.monotonic_ns()}", working=working)  # fresh key
        st.html(pipe.chart())
        with st.expander("How this was answered (live)"):
            st.html(pipe.cards_html())
            st.markdown("\n".join(log))


def recent_turns() -> list[dict[str, str]]:
    """The last answered question/answer pairs, oldest first, sent so follow-ups make sense.
    Each question is sent as the agent understood it (follow-ups already made standalone)."""
    turns: list[dict[str, str]] = []
    asked: str | None = None
    for turn in st.session_state.history:
        if turn["role"] == "user":
            asked = turn["text"]
        elif asked and "answer" in turn and "error" not in turn:
            # Trimmed: only its gist resolves references, and the API caps the length.
            answer = turn["answer"][:1000]
            turns.append({"question": turn.get("asked") or asked, "answer": answer})
            asked = None
    return turns[-MAX_TURNS:]


def ask(question: str, live: Any) -> dict[str, Any]:
    """Send the question and draw its progress in `live` as events arrive: the diagram lights up
    stage by stage, the answer types out as it streams. Returns the finished turn."""
    own = {"X-Groq-Key": st.session_state.get("groq_key"),
           "X-Gemini-Key": st.session_state.get("gemini_key")}  # fmt: skip
    headers = {name: key.strip() for name, key in own.items() if key and key.strip()}
    body = {"question": question, "session_id": st.session_state.session_id,
            "history": recent_turns()}  # fmt: skip
    log = [f"**Request**: POST {API}/chat (your keys: {', '.join(sorted(headers)) or 'none'})"]
    pipe = Pipeline()
    result: dict[str, Any] = {"error": "No answer came back from the API.", "cause": ""}
    asked: str | None = None  # the question as the agent understood it (after memory)
    text, last_draw = "", 0.0
    draw(live, pipe, text, log, typing=False)
    try:
        with httpx.stream("POST", f"{API}/chat", json=body, headers=headers,
                          timeout=httpx.Timeout(10, read=900)) as response:  # fmt: skip
            if response.status_code != 200:
                response.read()
                detail = response.json().get("detail", response.text)
                pipe.update("error", {"detail": detail})
                return {"error": detail, "cause": f"HTTP {response.status_code}", "log": log,
                        "pipeline": pipe.to_dict()}  # fmt: skip
            for name, data in sse(response):
                pipe.update(name, data)
                if name == "memory":
                    asked = data["question"]
                    log.append(f"**Conversation memory** ({data['turns']} earlier turns): "
                               + (f"follow-up read as “{asked}”" if data["changed"]
                                  else "the question stands on its own"))  # fmt: skip
                elif name == "guard":
                    masked = ", ".join(data.get("pii_masked") or []) or "nothing"
                    log.append(f"**PII guard** (Presidio): masked {masked}")
                elif name == "step":
                    log.extend(describe(data))
                elif name == "tool":
                    log.extend(describe_tool(data))
                elif name == "llm":
                    log.append(describe_llm(data))
                elif name == "reset":
                    if data.get("attempt", 1) > 1:
                        log.append(f"- rewriting the draft (attempt {data['attempt']})")
                    text = ""
                elif name == "token":
                    text += data["text"]
                    if time.monotonic() - last_draw < 0.08:  # redraw ~12 times a second at most
                        continue
                elif name == "traced":
                    link = f"[open the trace]({data['url']})" if data.get("url") else "tracing off"
                    log.append(f"**Langfuse**: trace `{data.get('trace_id')}` written, {link}")
                elif name == "answer":
                    result = data
                elif name == "error":
                    result = {"error": data["detail"], "cause": data.get("cause", "")}
                    log.append(f"**Error**: {data.get('cause') or data['detail']}")
                draw(live, pipe, text, log, typing=name == "token")
                last_draw = time.monotonic()
    except httpx.HTTPError as exc:
        result = {"error": f"Can't reach the API at {API}. Is it running?",
                  "cause": type(exc).__name__}  # fmt: skip
        pipe.update("error", {"cause": result["cause"]})
    result["log"], result["pipeline"] = log, pipe.to_dict()
    if asked:
        result["asked"] = asked
    return result


def describe_tool(call: dict[str, Any]) -> list[str]:
    """Text-log lines for one tool call."""
    tool = call.get("tool")
    if tool == "vector_search":
        from pipeline import retrieval_lines

        lines = [f"- **Retrieval** {retrieval_lines(call)[0]}"]
        lines += [f"  - {line}" for line in retrieval_lines(call)[1:] if not line.startswith("•")]
        lines += [f"  - **{c['doc']} p.{c['page']}** (score {c['score']}): _{c.get('text', '')}…_"
                  for c in call.get("kept") or []]  # fmt: skip
        return lines
    if tool == "sql_query":
        years = ", ".join(call.get("fiscal_years") or [])
        head = f"- **SQL** {call.get('company')} {call.get('metric')} {years}"
        if not call.get("ok"):
            return [f"{head}: {call.get('error')}"]
        return [head] + [f"  - {v['year']}: {v['value']:,} {v['unit']} ({v['doc']} p.{v['page']})"
                         for v in call.get("values") or []]  # fmt: skip
    if tool == "calculator":
        out = call.get("formula") or call.get("value") if call.get("ok") else call.get("error")
        return [f"- **Calculator** {call.get('operation')} ({call.get('label')}): {out}"]
    return []


def show(turn: dict[str, Any], index: int) -> None:
    """One assistant turn: the answer (or the reason it failed), sources, how it was answered,
    the disclaimer and feedback buttons."""
    pipe = Pipeline.from_dict(turn["pipeline"]) if turn.get("pipeline") else None
    if "error" in turn:
        st.error(f"**Couldn't answer.** {turn['error']}")
        if turn.get("cause"):
            st.caption(f"Cause: {turn['cause']}")
    else:
        if turn.get("verified") is False:
            st.warning("This answer could not be fully verified against the sources after two "
                       "rewrites. Check the cited pages.")  # fmt: skip
        answer_card(turn["answer"], key=str(index))
        if turn.get("citations"):
            with st.expander(f"Sources ({len(turn['citations'])})"):
                st.markdown(citations_md(turn["citations"]))
    if pipe:
        st.html(pipe.chart())
    if turn.get("log") or pipe:
        with st.expander("How this was answered"):
            if pipe:
                st.html(pipe.cards_html())
            st.markdown("\n".join(turn.get("log", [])))
    if "error" in turn:
        return
    st.caption(turn.get("disclaimer", ""))
    if turn.get("trace_id"):
        vote = st.feedback("thumbs", key=f"vote-{index}")
        if vote is not None and st.session_state.voted.get(index) != vote:
            st.session_state.voted[index] = vote
            try:
                vote_body = {"trace_id": turn["trace_id"], "value": 1 if vote else -1}
                httpx.post(f"{API}/feedback", json=vote_body, timeout=10)
                st.toast("Thanks for the feedback")
            except httpx.HTTPError:
                st.toast("Couldn't send the feedback")


st.set_page_config(page_title="FinSight", page_icon="📊")


@st.cache_resource(show_spinner="Waking FinSight up: loading the search index and models "
                   "(1-2 minutes after it has been asleep)…")  # fmt: skip
def backend() -> bool:
    """Once per server process: the API, Qdrant and models (only with FINSIGHT_EMBEDDED=1)."""
    cloud.start()
    return True


if cloud.ENABLED:
    try:
        backend()
    except Exception as error:  # not cached, so the next page load tries again
        st.error(f"FinSight couldn't start its back end ({error}). Reload the page to retry.")
        st.stop()
# Answer cards (st.container(key="answer-…") gets the class st-key-answer-…).
st.html(
    "<style>[class*='st-key-answer-']{border:1px solid rgba(31,157,85,.35);"
    "border-left:6px solid #1f9d55;border-radius:10px;padding:10px 14px 4px;"
    "background:rgba(31,157,85,.07)}</style>"
)
st.session_state.setdefault("session_id", uuid.uuid4().hex)
st.session_state.setdefault("history", [])
st.session_state.setdefault("voted", {})

has_key = bool((st.session_state.get("groq_key") or "").strip())
with st.sidebar:
    st.header("FinSight")
    st.write("Cited answers from the FY2024-FY2026 annual reports of the 10 Nifty IT companies.")
    st.subheader("Your API keys")
    st.text_input(
        "Groq API key (required)",
        type="password",
        key="groq_key",
        help="Free at console.groq.com/keys. Used for your questions only; never stored.",
    )
    st.text_input(
        "Gemini API key (optional)",
        type="password",
        key="gemini_key",
        help="Free at aistudio.google.com/apikey. Used only if your Groq quota runs out.",
    )
    st.caption("Keys stay in this browser session and are sent with each question only.")
    st.subheader("Try a question")
    for n, example in enumerate(EXAMPLES):
        if st.button(example, key=f"side-ex-{n}", disabled=not has_key, width="stretch"):
            st.session_state.picked = example
    st.caption("Follow-ups work too: ask “And in FY2024?” after an answer.")
    if st.button("New conversation"):
        st.session_state.history, st.session_state.voted = [], {}
        st.session_state.session_id = uuid.uuid4().hex

st.title("Ask the annual reports")
st.caption("Not investment advice. Every figure links to the page it came from.")

for i, turn in enumerate(st.session_state.history):
    with st.chat_message(turn["role"]):
        if turn["role"] == "user":
            st.markdown(turn["text"])
        else:
            show(turn, i)

has_key = bool((st.session_state.get("groq_key") or "").strip())  # the field may just have changed
if not has_key:
    st.info(
        "Add your free Groq API key in the sidebar to start ([get one](https://console.groq.com/keys))."
    )

picked = st.session_state.pop("picked", None)  # a sidebar example clicked
if not st.session_state.history:
    cols = st.columns(2)
    for n, example in enumerate(EXAMPLES):
        if cols[n % 2].button(example, key=f"ex-{n}", disabled=not has_key):
            picked = example

prompt = "Ask about revenue, profit, risks, attrition…" if has_key else "Add your Groq key first"
question = st.chat_input(prompt, disabled=not has_key) or picked
if question:
    st.session_state.history.append({"role": "user", "text": question})
    with st.chat_message("user"):
        st.markdown(question)
    with st.chat_message("assistant"):
        live = st.empty()
        turn = ask(question, live)
        live.empty()  # the finished turn is drawn once, by show(): no duplicate log
        turn["role"] = "assistant"
        st.session_state.history.append(turn)
        show(turn, len(st.session_state.history) - 1)
