# Conventions

## Code
- Python 3.12, managed with `uv`: dependencies in `pyproject.toml`, every package pinned in `uv.lock` (committed). Add one with `uv add` (or `uv add --dev`) in the phase that first uses it; run tools with `uv run`. Lint and format with `ruff`; type-check with `mypy --strict` on `agent/`, `api/` and `guardrails/`.
- Pydantic models for every external boundary: API bodies, tool args/results, node outputs.
- Config via `pydantic-settings` from env vars; never hard-code keys or URLs.
- Async I/O in `api/` and tools; no blocking calls in request handlers.
- One module per node in `agent/nodes/`, one per tool in `agent/tools/`.
- Prompts live in `agent/prompts/` as templates and are synced to Langfuse; never inline long prompts in code.
- Errors: tools return structured errors; the API returns problem+json; never leak stack traces to users.

## Tests
- `tests/`: deterministic, no network, LLMs mocked.
- `evals/`: LLM-judged quality and safety; may call real providers.
- Every bug fix and every new behaviour adds a golden-set case.

## Git
- Branch per change (`feat/`, `fix/`, `chore/`, `eval/`); PRs into `main`.
- Conventional commit messages.
- Never commit `.env`, data in `data/raw` or `data/processed`, or credentials.

## Naming
- Raw documents: `<company>_<doctype>_<fiscalyear>.pdf` (for example `tcs_annual-report_fy2024.pdf`).
- Golden case IDs: `pos-NNN`, `neg-NNN`.
- ADRs: `NNNN-short-title.md`.

## Units and periods
- State currency and unit explicitly (INR crore vs USD million).
- Label fiscal years (`FY2024`) and say standalone vs consolidated.
