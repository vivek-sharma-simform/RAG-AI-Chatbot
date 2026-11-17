# Guardrails and security

## Three gates
| Gate | Checks | On fail |
| --- | --- | --- |
| Input | Injection detector (LLM Guard), PII masking (Presidio), topic filter, Llama Guard, length limit | Polite refusal + log |
| Retrieval | Flag instruction-like text in chunks, trusted sources only, wrap chunks as data, mask PII | Drop the chunk |
| Output | Citation per claim, no buy/sell advice + disclaimer, no PII/toxicity, schema valid, numbers match SQL | Regenerate or block |

## Platform security
- Auth on every endpoint (Supabase JWT); per-user rate limits; daily token budget.
- Agent DB role is read-only; SQL validator allows only `SELECT` on allow-listed tables.
- No write, email or delete tools (prevents excessive agency).
- Secrets only in env or secret managers; gitleaks in pre-commit and CI.
- Mask PII before tracing.
- Check against the OWASP Top 10 for LLM Applications.

## Prompt injection
- **Direct:** the user types the attack -> input gate.
- **Indirect:** a poisoned document carries it -> admin-only ingestion, retrieval gate, a system prompt that treats sources as data, no dangerous tools.

## The trade-off
Measure **attack success rate** and **false refusal rate** together. Tightening guardrails moves errors from one to the other.
