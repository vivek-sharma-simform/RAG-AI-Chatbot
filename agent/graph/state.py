"""What flows through the graph: the plan, the evidence gathered, the reply and the budget.

Every model decision is a strict Pydantic schema (extra fields forbidden, every field present),
which Groq's structured-output mode requires.
"""

from typing import Any, Literal, TypedDict

from pydantic import BaseModel, ConfigDict

from agent.tools.calculator import CalculationResult, Operation
from agent.tools.sql_query import Company, Metric, MetricResult

Route = Literal["rag", "sql", "multi", "refuse", "clarify"]
Behavior = Literal["answer", "abstain", "refuse", "clarify", "correct_premise"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MetricArgs(Strict):
    company: Company
    metric: Metric
    fiscal_years: list[str]
    basis: Literal["consolidated", "standalone"]


class CalcInput(Strict):
    step: int  # the 1-based number of a sql_query step
    fiscal_year: str


class Step(Strict):
    """One tool call. `tool` says which of the other fields apply; the rest are null."""

    tool: Literal["vector_search", "sql_query", "calculator"]
    search_query: str | None
    metric: MetricArgs | None
    operation: Operation | None
    inputs: list[CalcInput] | None


class Plan(Strict):
    reason: str  # first, so the model reasons before it decides
    route: Route
    message: str  # the reply when route is refuse or clarify
    steps: list[Step]


class Citation(Strict):
    doc: str
    page: int | None  # null when the model cites a calculation; reflection drops those


class Reply(Strict):
    behavior: Behavior
    answer: str
    citations: list[Citation]


class Calc(BaseModel):
    operation: Operation
    label: str  # what was calculated, e.g. "tcs revenue_from_operations FY2024 -> FY2025"
    result: CalculationResult


class Evidence(BaseModel):
    chunks: list[dict[str, Any]] = []  # Qdrant payloads: doc, page_start, page_end, text
    metrics: list[MetricResult] = []
    calcs: list[Calc] = []


class AgentState(TypedDict, total=False):
    question: str
    plan: Plan
    evidence: Evidence
    reply: Reply
    feedback: str  # why reflection rejected the last draft, for the next one
    steps: int  # LLM and tool calls so far, against settings.max_agent_steps
    retries: int  # writer retries after reflection
    verified: bool  # reflection passed
    trace_id: str  # the Langfuse trace of this run, for attaching scores later
