# observability/

Langfuse setup and dashboards.

- One **trace** per request; one **span** per LangGraph node and tool call.
- Each span records input, output, latency, tokens, cost, prompt version and errors.
- Each trace records user ID, session ID, release, and scores (thumbs, online judge).
- **Online eval:** an LLM judge scores about 10% of live traces for faithfulness and policy.
- **Dashboards:** p50/p95 latency, cost per query, error rate, guardrail triggers by type, abstention rate, thumbs-down rate.
- **Alerts:** injection spike, faithfulness drop, any PII detected in an output.

Separate Langfuse projects for `local`, `staging` and `production`.
