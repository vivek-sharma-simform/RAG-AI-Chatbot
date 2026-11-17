# Observability

- **Tool:** Langfuse (separate projects for local, staging, production).
- **Trace** = one request; tags: user ID, session ID, release version.
- **Span** = one LangGraph node or tool call; records input, output, latency, tokens, cost, prompt version, errors.
- **Scores** on traces: user thumbs up/down, online LLM-judge score.
- **Prompt management:** prompts are versioned in Langfuse; code fetches them by name and label.
- **Online eval:** judge about 10% of live traces asynchronously.
- **Dashboards:** p50/p95 latency, cost per query, error rate, guardrail triggers by type, abstention rate, thumbs-down rate, judge-score trend.
- **Alerts:** injection spike, faithfulness drop, any PII in output, cost over budget.
- **Flywheel:** each week, add the worst-scoring traces to the golden set.
- **App monitoring:** Sentry (errors), Grafana Cloud (metrics), UptimeRobot (uptime on `/health`).

Debugging: open the trace and walk the spans top-down; the first span with a wrong output is where the bug is.
