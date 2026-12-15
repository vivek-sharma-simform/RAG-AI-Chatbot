# ui/

Chat front end: Streamlit (`ui/app.py`), `uv run streamlit run ui/app.py`, http://localhost:8501.
It is a plain client of the API (no imports from the rest of the repo). On Streamlit Community
Cloud (`FINSIGHT_EMBEDDED=1`) `ui/cloud.py` first starts the API, Qdrant and the models on the same
machine; dependencies come from `ui/requirements.txt` (see `infra/README.md`). Next.js on Vercel
may replace it later.

## What it shows

- **Your own keys:** Groq (required) and Gemini (optional) in the sidebar, kept in the browser session and sent with each question only.
- **Follow-ups:** the last 3 question/answer pairs go with each question, so "And in FY2024?" or "What about HCLTech?" continue the conversation; the chart marks a rewritten follow-up and a "Conversation memory" card shows how it was understood. Example questions stay in the sidebar for any time.
- **Streaming answer:** typed out as the model writes it; a rejected draft clears and the rewrite streams in.
- **Live flowchart** (`ui/pipeline.py`): the agent graph as an animated SVG. Question → PII guard → Router → Retrieval / SQL / Calculator → Writer ⇄ Reflection → Answer, with a direct Router → Answer path for refusals and a Langfuse bar under everything. The box at work pulses, the arrow carrying data animates, taken paths turn green and unused ones fade. Each box shows its result ("SQL route", "50→20→8 passages", "grounded ✓").
- **Explanation cards** under the chart: why the router chose the route (with its own reasoning), how retrieval filtered → searched → reranked → kept chunks (pages and scores), the SQL figures and formulas, why skipped stages were not needed, the model and fallback per call, and the trace link.
- **"How this was answered"** expander: the same as a text log, with an excerpt of every chunk the writer was given.
- **Sources** that open the PDF at the cited page, the disclaimer, thumbs up/down (stored in Langfuse), a warning on answers that failed the grounding check, and the real reason when something fails.

`st.html` sanitises with DOMPurify's HTML profile, which strips inline `<svg>`, so the chart is embedded as a `data:image/svg+xml` image (it keeps its CSS animations). `tests/unit/test_pipeline.py` covers the chart's states.
