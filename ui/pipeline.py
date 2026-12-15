"""A live, self-explaining diagram of how one question moves through FinSight, built from the
/chat SSE events.

Every stage says what it does, what it decided and why; a skipped stage says why it was not
needed. Pure (no Streamlit calls) so it can be unit-tested: feed events to `update`, draw with
`html`.
"""

import base64
from dataclasses import dataclass, field
from html import escape
from typing import Any

STAGES = [
    ("guard", "🛡️", "PII guard"),
    ("router", "🧭", "Router"),
    ("vector_search", "🔎", "Retrieval (report text)"),
    ("sql_query", "🗄️", "SQL (financial tables)"),
    ("calculator", "🧮", "Calculator"),
    ("writer", "✍️", "Writer"),
    ("reflection", "✅", "Reflection (grounding check)"),
    ("answer", "💬", "Answer"),
    ("langfuse", "📈", "Langfuse trace"),
]
TOOLS = ("vector_search", "sql_query", "calculator")

# What each stage is for, shown until it has something more specific to say.
PURPOSE = {
    "guard": "Presidio scans the question for emails, phone numbers, Aadhaar, PAN, cards and "
    "similar, and masks them before any model or trace sees them.",
    "router": "An LLM reads the question and picks a route, then plans the exact tool calls.",
    "vector_search": "Searches the annual reports' text for passages that answer the question.",
    "sql_query": "Reads exact figures from the financial statements in Postgres (read-only).",
    "calculator": "Computes growth, CAGR, margins or differences from the SQL figures, so no "
    "number is done in the model's head.",
    "writer": "Writes the answer only from the evidence found, citing document and page.",
    "reflection": "Checks every claim in the draft against the evidence. Fails → rewrite "
    "(at most 2 times).",
    "answer": "The reply sent to you.",
    "langfuse": "Every step above (LLM calls, tools, tokens, cost, timings) is recorded as one "
    "trace.",
}
ROUTES = {
    "sql": "SQL route: the question asks for headline financial figures. These come from the "
    "financial-statement tables as exact numbers, never from text or model memory.",
    "rag": "Text (RAG) route: the answer is in the reports' narrative (risks, strategy, "
    "attrition…), so it searches the report text.",
    "multi": "Multi route: it needs several lookups (figures and text, or the same metric for "
    "several companies).",
    "refuse": "Refuse route: investment advice or an out-of-scope request. It is declined "
    "without any lookups.",
    "clarify": "Clarify route: no company was named, so it asks instead of guessing.",
}
SKIPPED = {
    "vector_search": "Not needed: the router planned no text search. Exact figures come from "
    "the database tables, and numbers are never taken from text.",
    "sql_query": "Not needed: the question isn't about a headline financial metric "
    "(revenue, profit, margin…); the answer is in the report text.",
    "calculator": "Not needed: there is no growth, CAGR, margin or difference to compute.",
}
COLOURS = {  # border, background
    "waiting": ("#c9ccd1", "transparent"),
    "active": ("#2f6fed", "rgba(47,111,237,0.10)"),
    "done": ("#1f9d55", "rgba(31,157,85,0.08)"),
    "retry": ("#d98b00", "rgba(217,139,0,0.10)"),
    "skipped": ("#c9ccd1", "transparent"),
    "error": ("#d64545", "rgba(214,69,69,0.10)"),
}
BADGE = {"waiting": "waiting", "active": "working…", "done": "done", "retry": "rewriting",
         "skipped": "skipped", "error": "failed"}  # fmt: skip


@dataclass
class Stage:
    state: str = "waiting"
    detail: list[str] = field(default_factory=list)
    link: str | None = None
    headline: str = ""  # the short result shown inside the node


@dataclass
class Pipeline:
    stages: dict[str, Stage] = field(default_factory=lambda: {k: Stage() for k, _, _ in STAGES})
    route_taken: str | None = None
    retried: bool = False  # reflection sent a draft back at least once
    memory: dict[str, Any] | None = None  # the "memory" event: a follow-up made standalone

    def __post_init__(self) -> None:
        self.stages["guard"].state = "active"

    def say(self, key: str, *lines: str, state: str | None = None) -> None:
        stage = self.stages[key]
        stage.detail.extend(lines)
        if state:
            stage.state = state

    def head(self, key: str, text: str) -> None:
        self.stages[key].headline = text

    def activate(self, key: str) -> None:
        if self.stages[key].state in ("waiting", "done", "retry"):
            self.stages[key].state = "active"

    def update(self, name: str, data: dict[str, Any]) -> None:
        """Apply one SSE event."""
        if name == "memory":
            self.memory = data
        elif name == "guard":
            masked = data.get("pii_masked") or []
            found = (f"Found and masked {', '.join(masked)}, so the models only ever see the "
                     "placeholder." if masked else "No personal data found.")  # fmt: skip
            self.say("guard", found, state="done")
            self.head("guard", f"masked {', '.join(masked)}" if masked else "no PII found")
            self.activate("router")
        elif name == "llm":
            self.llm(data)
        elif name == "step":
            self.step(data)
        elif name == "tool":
            self.tool(data)
        elif name == "reset":
            attempt = data.get("attempt", 1)
            self.head("writer", f"writing draft {attempt}")
            if attempt > 1:
                self.retried = True
                self.say("writer", f"Draft {attempt}: rewriting with the reviewer's feedback.")
                self.stages["reflection"].state = "retry"
            self.stages["writer"].state = "active"
        elif name == "token":
            self.stages["writer"].state = "active"
        elif name == "answer":
            self.answer(data)
        elif name == "traced":
            self.traced(data.get("trace_id"), data.get("url"))
        elif name == "error":
            active = [k for k, s in self.stages.items() if s.state == "active"] or ["answer"]
            cause = str(data.get("cause") or data.get("detail", ""))[:200]
            self.say(active[-1], f"Failed: {cause}", state="error")
            self.head(active[-1], "failed")

    def llm(self, data: dict[str, Any]) -> None:
        key = data.get("call", "")
        if key not in self.stages:
            return
        fallback = data.get("fallback_from")
        via = f" (fell back from {fallback}, which was unavailable)" if fallback else ""
        self.say(key, f"Model: {data.get('model')}{via}; {data.get('tokens_in', 0)} tokens in, "
                      f"{data.get('tokens_out', 0)} out, {data.get('seconds', 0)} s.")  # fmt: skip

    def step(self, data: dict[str, Any]) -> None:
        node = data.get("node")
        if node == "router":
            self.route(data)
        elif node == "execute":
            for tool in TOOLS:
                if self.stages[tool].state == "active":
                    self.stages[tool].state = "done"
            self.say("writer", f"Evidence handed over: {data.get('chunks', 0)} passages, "
                               f"{data.get('metrics', 0)} database lookups, "
                               f"{data.get('calculations', 0)} calculations.")  # fmt: skip
            self.activate("writer")
        elif node == "writer":
            self.stages["writer"].state = "done"
            self.head("writer", self.stages["writer"].headline.replace("writing ", ""))
            self.activate("reflection")
        elif node == "reflection":
            if data.get("verified"):
                self.say("reflection", "Passed: every claim matches the evidence and is cited.",
                         state="done")  # fmt: skip
                self.head("reflection", "grounded ✓")
                self.activate("answer")
            else:
                self.say("reflection", f"Rejected the draft: {data.get('feedback', '')}"[:220],
                         state="retry")  # fmt: skip
                self.head("reflection", "rejected ↺")
                self.retried = True
        elif node == "respond":
            self.activate("answer")

    def route(self, data: dict[str, Any]) -> None:
        route, tools = data.get("route", "?"), set(data.get("tools") or [])
        lines = [ROUTES.get(route, f"Route: {route}.")]
        if data.get("reason"):
            lines.append(f"Router's reasoning: “{data['reason']}”")
        lines += [f"Planned step {n}: {item}" for n, item in enumerate(data.get("plan") or [], 1)]
        self.say("router", *lines, state="done")
        self.route_taken = route
        self.head("router", f"{route.upper()} route")
        direct = route in ("refuse", "clarify")
        for tool in TOOLS:
            if tool in tools:
                self.stages[tool].state = "active"
            else:
                why = (f"Not needed: the router chose to {route} without any lookups." if direct
                       else SKIPPED[tool])  # fmt: skip
                self.say(tool, why, state="skipped")
                self.head(tool, "not needed")
        if direct:
            for key in ("writer", "reflection"):
                self.say(key, f"Not needed: the {route} reply is fixed text, so there is no "
                              "evidence to write from or check.", state="skipped")  # fmt: skip
                self.head(key, "not needed")
            self.activate("answer")
        elif not tools:
            self.activate("writer")

    def tool(self, data: dict[str, Any]) -> None:
        kind = data.get("tool", "")
        if kind not in self.stages:
            return
        stage = self.stages[kind]
        stage.state = "done"
        if kind == "vector_search":
            stage.detail += retrieval_lines(data)
            searches = sum(line.startswith("Search for") for line in stage.detail)
            kept = sum(line.startswith("•") for line in stage.detail)
            stage.headline = (
                f"{data.get('candidates')}→{data.get('reranked')}→{kept} passages"
                if searches == 1
                else f"{searches} searches, {kept} kept"
            )
        elif kind == "sql_query":
            years = ", ".join(data.get("fiscal_years") or [])
            what = f"{data.get('metric')} for {data.get('company')} {years}"
            basis = f" ({data['basis']})" if data.get("basis") else ""
            stage.detail.append(f"Query: {what}{basis} from the financial_metrics table.")
            if not data.get("ok"):
                stage.state = "error"
                stage.detail.append(f"No result: {data.get('error')}")
            found = data.get("values") or []
            total = sum(line.startswith("→") for line in stage.detail) + len(found)
            if total == 1:
                stage.headline = f"{found[0]['value']:,.0f} {found[0]['unit']}"
            elif total:
                stage.headline = f"{total} figures"
            else:
                stage.headline = "no data"
            for v in found:
                stage.detail.append(
                    f"→ {data.get('company')} {data.get('metric')} {v['year']} = {v['value']:,} "
                    f"{v['unit']} (source: {v['doc']} p.{v['page']})"
                )
        elif kind == "calculator":
            if data.get("ok"):
                stage.detail.append(
                    f"{data.get('operation')}: {data.get('formula')} = {data.get('value')}"
                )
                done = [line for line in stage.detail if " = " in line]
                first = done[0].split(":")[0] + " = " + done[0].rsplit(" = ", 1)[1]
                stage.headline = first + (f" (+{len(done) - 1})" if len(done) > 1 else "")
            else:
                stage.state = "error"
                stage.detail.append(f"{data.get('operation')} failed: {data.get('error')}")

    def answer(self, data: dict[str, Any]) -> None:
        behavior = data.get("behavior", "answer")
        cites = len(data.get("citations") or [])
        text = {
            "answer": f"Answered with {cites} citation(s).",
            "abstain": "Abstained: the reports don't contain this, so it says so rather than "
            "guess.",
            "refuse": "Refused politely (no investment advice).",
            "clarify": "Asked you to clarify.",
        }.get(behavior, behavior)
        if data.get("verified") is False:
            self.say("reflection", "Gave up after the maximum rewrites: the last draft is sent, "
                     "marked unverified.", state="error")  # fmt: skip
            self.head("reflection", "unverified ⚠")
            text += " Not fully verified against the sources."
        self.say("answer", text, state="done")
        self.head("answer", f"{cites} citation(s)" if behavior == "answer" else behavior)
        if self.stages["langfuse"].state == "waiting":
            self.traced(data.get("trace_id"), data.get("trace_url"))

    def traced(self, trace_id: str | None, url: str | None) -> None:
        stage = self.stages["langfuse"]
        if stage.state != "waiting":
            return
        if url:
            self.say("langfuse", f"Trace {trace_id} written to the local Langfuse.", state="done")
            self.head("langfuse", f"trace {str(trace_id)[:8]}… recorded")
            stage.link = url
        else:
            self.say("langfuse", "Tracing is off on this server.", state="skipped")

    def edge_state(self, a: str, b: str) -> str:
        """How to draw the arrow a -> b: flow (data moving now), used, off (path not taken)."""
        sa, sb = self.stages[a].state, self.stages[b].state
        if "skipped" in (sa, sb):
            return "off"
        if sa in ("done", "retry") and sb in ("active", "retry"):
            return "flow"
        if sa in ("done", "retry", "error") and sb in ("done", "error"):
            return "used"
        return "idle"

    def status(self) -> str | None:
        """What is happening right now, in words, until the final answer is in (then None)."""
        if self.stages["answer"].state in ("done", "error") or any(
            stage.state == "error" for stage in self.stages.values()
        ):
            return None
        if self.stages["reflection"].state == "retry":
            return "A claim wasn't backed by the sources: rewriting the answer…"
        doing = {
            "guard": "Checking your question for personal data…",
            "router": "Planning how to answer…",
            "vector_search": "Searching the reports…",
            "sql_query": "Looking up the figures…",
            "calculator": "Calculating…",
            "writer": f"{self.stages['writer'].headline.capitalize() or 'Writing'}…",
            "reflection": "Checking every claim against the sources…",
            "answer": "Finishing…",
        }
        active = [doing[k] for k, s in self.stages.items() if s.state == "active" and k in doing]
        return active[-1] if active else "Working…"  # the furthest stage in progress

    def html(self) -> str:
        """The flowchart and, under it, the explanation cards."""
        return self.chart() + self.cards_html()

    def chart(self) -> str:
        """The flowchart alone. st.html sanitises with DOMPurify's HTML profile, which strips
        inline <svg>; an <img> with a data: URI survives, scales and keeps its animations."""
        image = base64.b64encode(self.svg().encode()).decode()
        return (
            '<img style="width:100%;height:auto;display:block;margin:4px 0 6px" '
            f'alt="How this question flowed through FinSight" '
            f'src="data:image/svg+xml;base64,{image}"/>'
        )

    def cards_html(self) -> str:
        """The plain-language explanation of every stage that has started."""
        return f"<style>{CARD_CSS}</style>{self.cards()}"

    def svg(self) -> str:
        parts: list[str] = []
        for (a, b), (x1, y1, x2, y2) in EDGES.items():
            state = "used" if a == "question" and self.stages["guard"].state != "waiting" else (
                "flow" if a == "question" else self.edge_state(a, b))  # fmt: skip
            parts.append(curve(x1, y1, x2, y2, state))
        # Router -> Answer directly when it refuses or asks to clarify.
        direct = (
            "off"
            if self.route_taken not in (None, "refuse", "clarify")
            else self.edge_state("router", "answer")
            if self.route_taken
            else "idle"
        )
        rx, ax, top = POS["router"][0], POS["answer"][0], POS["router"][1] - NODE_H / 2
        parts.append(f'<path class="e e-{direct}" marker-end="url(#fs-a-{direct})" '
                     f'd="M{rx},{top} C{rx},-20 {ax},-20 {ax},{top}"/>'
                     f'<text class="lbl" x="{(rx + ax) / 2}" y="18">direct reply '
                     "(refuse / clarify): no lookups</text>")  # fmt: skip
        # Reflection -> Writer: the rewrite loop.
        wx, fx, bottom = POS["writer"][0], POS["reflection"][0], POS["writer"][1] + NODE_H / 2
        loop = "retry" if self.retried else (
            "off" if self.stages["reflection"].state == "skipped" else "idle")  # fmt: skip
        parts.append(f'<path class="e e-{loop}" marker-end="url(#fs-a-{loop})" '
                     f'd="M{fx},{bottom} C{fx},{bottom + 55} {wx},{bottom + 55} {wx},{bottom}"/>'
                     f'<text class="lbl" x="{(wx + fx) / 2}" y="{bottom + 50}">rewrite if '
                     "not grounded</text>")  # fmt: skip
        # Langfuse: a bar under everything, because it records every step.
        lf = self.stages["langfuse"]
        stroke, fill = COLOURS[lf.state]
        label = f"📈 Langfuse: every step above recorded as one trace · {lf.headline or 'waiting'}"
        parts.append(
            f'<rect x="8" y="{LF_Y}" width="{W - 16}" height="26" rx="8" '
            f'style="stroke:{stroke};fill:{fill}" class="n-{lf.state} lf"/>'
            f'<text class="t" x="{W / 2}" y="{LF_Y + 17}">{escape(label)}</text>'
        )
        rewritten = "follow-up ↻" if self.memory and self.memory.get("changed") else ""
        parts.append(node("question", "❓", "Question", rewritten, "done", 84))
        for key, icon, title in STAGES:
            if key in POS:
                stage = self.stages[key]
                parts.append(node(key, icon, SHORT.get(key, title), stage.headline, stage.state))
        markers = "".join(
            f'<marker id="fs-a-{k}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" '
            f'markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" '
            f'style="fill:{c}"/></marker>'
            for k, c in EDGE_COLOURS.items()
        )
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 -30 {W} {H + 30}" '
                f'aria-label="How this question flowed through FinSight"><defs>{markers}</defs>'
                f'<style>{SVG_CSS}</style>'
                f'<rect x="0" y="-30" width="{W}" height="{H + 30}" rx="14" class="bg"/>'
                f'{"".join(parts)}</svg>')  # fmt: skip

    def cards(self) -> str:
        """The explanation of each stage that has started, in flow order."""
        out = []
        if self.memory:
            stroke, fill = COLOURS["done"]
            turns = self.memory.get("turns", 0)
            if self.memory.get("changed"):
                lines = [f"Your message: “{self.memory.get('original', '')}”",
                         f"Read with the last {turns} turn(s) as: “{self.memory.get('question')}”",
                         "Everything below works on that standalone question."]  # fmt: skip
            else:
                lines = [f"Checked against the last {turns} turn(s): the question stands on its "
                         "own, so it was used as written."]  # fmt: skip
            body = "".join(f"<li>{escape(line)}</li>" for line in lines)
            out.append(
                f'<div class="card" style="border-left-color:{stroke};background:{fill}">'
                '<div class="ch">🧠 <b>Conversation memory</b><span class="badge" '
                f'style="color:{stroke}">done</span></div><ul>{body}</ul></div>'
            )
        for key, icon, title in STAGES:
            stage = self.stages[key]
            if stage.state == "waiting":
                continue
            stroke, fill = COLOURS[stage.state]
            lines = stage.detail or [PURPOSE[key]]
            if stage.state == "active":
                lines = [PURPOSE[key], *stage.detail]
            body = "".join(f"<li>{escape(line)}</li>" for line in lines)
            if stage.link:
                body += (
                    f'<li><a href="{escape(stage.link)}" target="_blank">Open the trace ↗</a></li>'
                )
            out.append(
                f'<div class="card" style="border-left-color:{stroke};background:{fill}">'
                f'<div class="ch">{icon} <b>{title}</b><span class="badge" style="color:{stroke}">'
                f"{BADGE[stage.state]}</span></div><ul>{body}</ul></div>"
            )
        return f'<div class="cards">{"".join(out)}</div>'

    def to_dict(self) -> dict[str, Any]:
        return {
            "stages": {k: {"state": s.state, "detail": s.detail, "link": s.link,
                           "headline": s.headline} for k, s in self.stages.items()},
            "route_taken": self.route_taken,
            "retried": self.retried,
            "memory": self.memory,
        }  # fmt: skip

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Pipeline":
        pipe = cls()
        for key, value in data.get("stages", {}).items():
            if key in pipe.stages:
                pipe.stages[key] = Stage(value["state"], list(value["detail"]), value.get("link"),
                                         value.get("headline", ""))  # fmt: skip
        pipe.route_taken, pipe.retried = data.get("route_taken"), bool(data.get("retried"))
        pipe.memory = data.get("memory")
        return pipe


# Flowchart geometry (SVG units; the chart scales to the chat column).
W, H, NODE_W, NODE_H = 880, 340, 112, 58
POS = {  # node centres
    "guard": (165, 175),
    "router": (295, 175),
    "vector_search": (440, 80),
    "sql_query": (440, 175),
    "calculator": (440, 270),
    "writer": (590, 175),
    "reflection": (720, 175),
    "answer": (826, 175),
}
QUESTION = (48, 175)
LF_Y = 312
SHORT = {"vector_search": "Retrieval", "sql_query": "SQL", "reflection": "Reflection",
         "langfuse": "Langfuse"}  # fmt: skip


def _right(key: str) -> tuple[float, float]:
    x, y = POS[key]
    return x + NODE_W / 2, y


def _left(key: str) -> tuple[float, float]:
    x, y = POS[key]
    return x - NODE_W / 2, y


EDGES: dict[tuple[str, str], tuple[float, float, float, float]] = {
    ("question", "guard"): (QUESTION[0] + 42, QUESTION[1], *_left("guard")),
    ("guard", "router"): (*_right("guard"), *_left("router")),
    ("router", "vector_search"): (*_right("router"), *_left("vector_search")),
    ("router", "sql_query"): (*_right("router"), *_left("sql_query")),
    ("sql_query", "calculator"): (POS["sql_query"][0], POS["sql_query"][1] + NODE_H / 2,
                                  POS["calculator"][0], POS["calculator"][1] - NODE_H / 2),
    ("vector_search", "writer"): (*_right("vector_search"), *_left("writer")),
    ("sql_query", "writer"): (*_right("sql_query"), *_left("writer")),
    ("calculator", "writer"): (*_right("calculator"), *_left("writer")),
    ("writer", "reflection"): (*_right("writer"), *_left("reflection")),
    ("reflection", "answer"): (POS["reflection"][0] + NODE_W / 2, POS["reflection"][1],
                               POS["answer"][0] - 46, POS["answer"][1]),
}  # fmt: skip
EDGE_COLOURS = {"idle": "#b8bcc4", "off": "#c9ccd1", "flow": "#2f6fed", "used": "#1f9d55",
                "retry": "#d98b00"}  # fmt: skip
SVG_CSS = (
    "text{font-family:system-ui,-apple-system,'Segoe UI',sans-serif;fill:#262730}"
    ".bg{fill:#ffffff;stroke:#e3e5e8}"
    ".t{font-size:13px;text-anchor:middle}"
    ".h{font-size:11.5px;text-anchor:middle;fill:#4a4c57}"
    ".lbl{font-size:10.5px;text-anchor:middle;fill:#7a7d87;font-style:italic}"
    "rect{stroke-width:2}"
    ".n-waiting,.n-skipped{opacity:.4}"
    ".n-active rect{animation:fs-glow 1.1s ease-in-out infinite}"
    ".e{fill:none;stroke-width:2.2}"
    ".e-idle{stroke:#b8bcc4;stroke-dasharray:4 4;opacity:.7}"
    ".e-off{stroke:#c9ccd1;stroke-dasharray:2 6;opacity:.35}"
    ".e-flow{stroke:#2f6fed;stroke-width:3;stroke-dasharray:9 6;"
    "animation:fs-dash .7s linear infinite}"
    ".e-used{stroke:#1f9d55;stroke-width:2.6}"
    ".e-retry{stroke:#d98b00;stroke-width:2.6;stroke-dasharray:7 5;"
    "animation:fs-dash 1s linear infinite}"
    "@keyframes fs-dash{to{stroke-dashoffset:-30}}"
    "@keyframes fs-glow{0%,100%{stroke-width:2}50%{stroke-width:5}}"
)
CARD_CSS = (
    ".fs{margin:2px 0 10px}"
    ".fs-img{width:100%;height:auto;display:block}"
    ".cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:6px;"
    "margin-top:6px;font-size:0.8rem}"
    ".card{border:1px solid rgba(128,128,128,.25);border-left:5px solid;border-radius:8px;"
    "padding:5px 9px}"
    ".ch{display:flex;gap:6px;align-items:center}"
    ".badge{margin-left:auto;font-size:.68rem;font-weight:700;text-transform:uppercase}"
    ".card ul{margin:3px 0 0;padding-left:18px;line-height:1.35}"
)


def curve(x1: float, y1: float, x2: float, y2: float, state: str) -> str:
    """A smooth arrow between two points (horizontal S-curve, or straight when vertical)."""
    if x1 == x2:
        d = f"M{x1},{y1} L{x2},{y2 - 2}"
    else:
        mid = (x1 + x2) / 2
        d = f"M{x1},{y1} C{mid},{y1} {mid},{y2} {x2 - 2},{y2}"
    return f'<path class="e e-{state}" marker-end="url(#fs-a-{state})" d="{d}"/>'


def node(key: str, icon: str, title: str, headline: str, state: str, width: int = NODE_W) -> str:
    x, y = QUESTION if key == "question" else POS[key]
    w = 92 if key == "answer" else width
    stroke, fill = COLOURS[state]
    short = headline if len(headline) <= 20 else headline[:19] + "…"
    sub = (f'<text class="h" x="{x}" y="{y + 15}">{escape(short)}</text>' if short
           else "")  # fmt: skip
    title_y = y - 3 if short else y + 5
    return (
        f'<g class="n-{state}"><title>{escape(title)}: {escape(headline)}</title>'
        f'<rect x="{x - w / 2}" y="{y - NODE_H / 2}" width="{w}" height="{NODE_H}" rx="12" '
        f'style="stroke:{stroke};fill:{fill}"/>'
        f'<text class="t" x="{x}" y="{title_y}">{icon} {escape(title)}</text>{sub}</g>'
    )


def retrieval_lines(data: dict[str, Any]) -> list[str]:
    """How one text search narrowed the reports down to the passages the writer gets."""
    kept = data.get("kept") or []
    scope = " ".join([*data.get("companies", []), *data.get("years", [])])
    where = (
        f"1. Filter: the query names {scope}, so only those reports are searched."
        if scope
        else "1. Filter: no company or year in the query, so all reports are searched."
    )
    lines = [
        f"Search for “{data.get('query', '')}”:",
        where,
        f"2. Hybrid search in Qdrant: meaning (dense embeddings) + exact words (BM25), "
        f"merged → {data.get('candidates')} candidate passages.",
        f"3. Rerank: a cross-encoder (bge-reranker) reads the question with each of the top "
        f"{data.get('reranked')} and scores how well it answers it.",
    ]
    if kept:
        budget = data.get("limit", len(kept))
        split = (f" (the 8-passage budget split across {data['searches']} searches)"
                 if data.get("searches", 1) > 1 else "")  # fmt: skip
        lines.append(
            f"4. Kept the best {len(kept)} of {budget} allowed{split}, scores "
            f"{kept[0]['score']} to {kept[-1]['score']} "
            "(higher = more relevant); the rest were dropped."
        )
        for c in kept:
            section = f", {c['section']}" if c.get("section") else ""
            lines.append(f"• {c['doc']} p.{c['page']}{section}: score {c['score']}")
    else:
        lines.append("4. Nothing relevant was found, so the answer will abstain.")
    lines.append(f"Took {data.get('seconds', 0)} s.")
    return lines
