# guardrails/

Three gates, one wherever untrusted text enters or leaves the system.

| Gate | Folder | Checks | On fail |
| --- | --- | --- | --- |
| Input | `input/` | Prompt injection (LLM Guard), PII masking (Presidio), topic filter, Llama Guard | Polite refusal |
| Retrieval | `retrieval/` | Flag instruction-like text in chunks, trusted sources only, wrap chunks as data, mask PII | Drop the chunk |
| Output | `output/` | Citation on every claim, no buy/sell advice, no PII or toxicity, schema valid | Regenerate or block |

## Rules

- Mask PII **before** tracing, so Langfuse never stores raw personal data.
- Track **false refusal rate** alongside attack success rate; tightening one moves errors to the other.
- Review against the OWASP Top 10 for LLM Applications in Phase 7.
