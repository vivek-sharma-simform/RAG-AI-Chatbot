# Project overview

## Goal
Answer questions about the annual reports of the 10 Nifty IT companies (TCS, Infosys, HCLTech, Wipro, Tech Mahindra, LTIMindtree, Persistent, Coforge, Mphasis, Oracle Financial Services) for FY2024, FY2025 and FY2026, with cited sources, correct numbers, honest abstention and safe refusals. Every component runs on a free tier.

## Why this project
It is a learning vehicle. Each phase teaches one production skill: ingestion, retrieval, agents, observability, evaluation, guardrails, delivery and operations.

## Users
| Persona | Needs |
| --- | --- |
| Analyst | Fast, cited answers across reports; correct numbers |
| Curious investor | Plain explanations of risks and results; no advice |
| Admin (the builder) | Ingest reports, watch quality/cost, roll back |

## In scope (v1)
- Q&A over ingested reports (text + tables)
- Multi-step questions: comparisons, trends, growth calculations
- Live stock price tool
- Citations, abstention, advice refusal, PII masking
- Session memory and user preferences
- Streaming web UI with citations and feedback

## Out of scope (v1)
Investment advice, price predictions, news/sentiment, user-uploaded documents, non-English reports, mobile apps.

## Example queries
- "What was TCS revenue in FY2024?" (SQL route)
- "What risks did Infosys disclose?" (text RAG route)
- "Compare Infosys and TCS operating margins over 3 years." (multi-agent plan)
- "Should I buy Infosys?" (refuse route)
