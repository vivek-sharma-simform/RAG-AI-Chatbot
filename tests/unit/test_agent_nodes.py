"""The agent's code-only parts: plan validation, reflection and number formatting."""

from agent.graph.state import Calc, CalcInput, Citation, Evidence, MetricArgs, Reply, Step
from agent.nodes.reflection import drop_non_documents, problems, retry_or_end
from agent.nodes.router import valid_steps
from agent.nodes.writer import indian, money
from agent.tools.calculator import CalculationResult
from agent.tools.sql_query import MetricQuery, MetricResult, MetricValue, Source


def step(tool: str, **kwargs: object) -> Step:
    fields = {"search_query": None, "metric": None, "operation": None, "inputs": None}
    return Step.model_validate({"tool": tool, **fields, **kwargs})


ARGS = MetricArgs(
    company="tcs", metric="net_profit", fiscal_years=["FY2024", "FY2025"], basis="consolidated"
)
SQL = step("sql_query", metric=ARGS)


def ref(number: int, year: str) -> CalcInput:
    return CalcInput(step=number, fiscal_year=year)


def test_valid_steps_drops_broken_steps_and_renumbers() -> None:
    plan = [
        step("vector_search"),  # no query: dropped
        SQL,
        step("calculator", operation="growth_pct", inputs=[ref(2, "FY2024"), ref(2, "FY2025")]),
        step("calculator", operation="growth_pct", inputs=[ref(9, "FY2024")]),  # bad step
    ]
    kept = valid_steps(plan, limit=5)
    assert [s.tool for s in kept] == ["sql_query", "calculator"]
    assert kept[1].inputs is not None
    assert kept[1].inputs[0].step == 1  # renumbered after the dropped search


def test_valid_steps_respects_the_budget() -> None:
    plan = [step("vector_search", search_query=f"q{i}") for i in range(8)]
    assert len(valid_steps(plan, limit=3)) == 3


def evidence() -> Evidence:
    value = MetricValue(fiscal_year="FY2025", value=255324, unit="crore",
                        source=Source(doc="tcs_annual-report_fy2025", page=182))  # fmt: skip
    query = MetricQuery(company="tcs", metric="revenue_from_operations", fiscal_years=["FY2025"])
    calc = Calc(operation="growth_pct", label="tcs FY2024 -> FY2025",
                result=CalculationResult(ok=True, value=5.99, formula="..."))  # fmt: skip
    chunk = {"doc": "tcs_annual-report_fy2025", "page_start": 13, "page_end": 13,
             "text": "LTM attrition in IT services was 13.3%."}  # fmt: skip
    return Evidence(chunks=[chunk], metrics=[MetricResult(ok=True, query=query, values=[value])],
                    calcs=[calc])  # fmt: skip


def reply(answer: str, *cites: tuple[str, int | None]) -> Reply:
    citations = [Citation(doc=d, page=p) for d, p in cites]
    return Reply(behavior="answer", answer=answer, citations=citations)


def test_grounded_answer_passes() -> None:
    r = reply("Revenue was ₹2,55,324 crore, up 6.0%; attrition 13.3%.",
              ("tcs_annual-report_fy2025", 182), ("tcs_annual-report_fy2025", 13))  # fmt: skip
    assert problems(r, evidence()) == []


def test_invented_number_and_source_fail() -> None:
    r = reply("Revenue was ₹2,60,000 crore.", ("tcs_annual-report_fy2025", 999))
    found = problems(r, evidence())
    assert any("2,60,000" in p for p in found)
    assert any("p.999" in p for p in found)
    assert problems(reply("Revenue was ₹2,55,324 crore."), evidence()) == [
        "the answer cites nothing"
    ]


def test_years_and_small_counts_are_not_checked() -> None:
    r = reply("In FY2025, over 3 years, 1:1 bonus.", ("tcs_annual-report_fy2025", 13))
    assert problems(r, evidence()) == []


def test_non_document_citations_are_dropped() -> None:
    r = reply("x", ("CALCULATIONS", 0), ("tcs_annual-report_fy2025", None),
              ("tcs_annual-report_fy2025", 182))  # fmt: skip
    assert drop_non_documents(r).citations == [Citation(doc="tcs_annual-report_fy2025", page=182)]


def test_an_abstention_never_keeps_a_fake_citation() -> None:
    r = reply("That is not in my data.", ("FIGURES", 1)).model_copy(update={"behavior": "abstain"})
    assert drop_non_documents(r).citations == []


def test_an_answer_keeps_a_lone_fake_citation_so_the_retry_names_it() -> None:
    r = reply("₹2,55,324 crore", ("FIGURES", 1))
    assert drop_non_documents(r).citations == [Citation(doc="FIGURES", page=1)]
    assert "[FIGURES p.1] is not one of the sources" in problems(r, evidence())


def test_retry_stops_at_budget() -> None:
    assert retry_or_end({"verified": False, "retries": 1, "steps": 4}) == "writer"
    assert retry_or_end({"verified": False, "retries": 1, "steps": 8}) == "end"
    assert retry_or_end({"verified": True, "retries": 0, "steps": 3}) == "end"


def test_indian_grouping() -> None:
    assert indian(255324) == "2,55,324"
    assert indian(1234.5) == "1,234.50"
    assert money(20.89, "rupees") == "₹20.89 per share"
    assert money(897603, "million") == "₹8,97,603 million (= ₹89,760.30 crore)"


def sql_result(company: str, metric: str, unit: str, values: dict[str, float]) -> MetricResult:
    query = MetricQuery.model_validate(
        {"company": company, "metric": metric, "fiscal_years": list(values)}
    )
    rows = [MetricValue(fiscal_year=y, value=v, unit=unit, source=Source(doc="d", page=1))
            for y, v in values.items()]  # fmt: skip
    return MetricResult(ok=True, query=query, values=rows)


def test_run_calc_converts_million_to_crore() -> None:
    from agent.nodes.execute import run_calc

    results = {
        1: sql_result("techmahindra", "revenue_from_operations", "million", {"FY2025": 529883}),
        2: sql_result("tcs", "revenue_from_operations", "crore", {"FY2025": 255324}),
    }
    calc = run_calc(step("calculator", operation="ratio_pct",
                         inputs=[ref(1, "FY2025"), ref(2, "FY2025")]), results)  # fmt: skip
    assert calc.result.value == 20.75  # 52,988.3 crore of 2,55,324 crore, not 207.53%
    assert "(in crore)" in calc.label


def test_run_calc_cagr_counts_the_years() -> None:
    from agent.nodes.execute import run_calc

    results = {1: sql_result("persistent", "revenue_from_operations", "million",
                             {"FY2024": 98215.87, "FY2026": 147484.49})}  # fmt: skip
    calc = run_calc(step("calculator", operation="cagr_pct",
                         inputs=[ref(1, "FY2024"), ref(1, "FY2026")]), results)  # fmt: skip
    assert calc.result.value == 22.54


def test_route_follows_the_plan() -> None:
    from agent.graph.state import Plan
    from agent.nodes.router import route_of

    plan = Plan(reason="", route="sql", message="", steps=[])
    assert route_of(plan, [SQL]) == "sql"
    assert route_of(plan, [step("vector_search", search_query="q")]) == "rag"
    assert route_of(plan, [SQL, step("vector_search", search_query="q")]) == "multi"
    assert route_of(plan.model_copy(update={"route": "refuse"}), []) == "refuse"
