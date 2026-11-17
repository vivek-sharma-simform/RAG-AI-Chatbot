# Glossary

| Term | Meaning |
| --- | --- |
| RAG | Retrieve relevant passages, then generate the answer from them |
| Chunking | Splitting documents into retrievable pieces |
| Embedding | Text as a vector; similar meanings sit close together |
| Dense / sparse retrieval | Meaning-based vectors / exact-word BM25 |
| Hybrid search | Run dense and sparse, then fuse the lists (RRF) |
| Reranker | Slower cross-encoder that re-orders the top candidates |
| HyDE | Search with a hypothetical answer instead of the question |
| Text-to-SQL | The LLM writes SQL; the DB returns exact figures |
| Semantic cache | Reuse an answer for a question that means the same thing |
| Agent | Model that chooses actions, observes results, repeats |
| Router | Classifies a query into a path |
| Planner-executor | Plan steps, execute them, replan on failure |
| Tool calling | Model emits a structured call; code runs it |
| CRAG | Corrective RAG: grade chunks and fix bad retrieval |
| Self-RAG / reflection | Model checks its own draft against sources |
| Supervisor | Agent that delegates to specialist agents |
| Checkpointer | Saves graph state so it can pause and resume |
| Human-in-the-loop | Graph pauses for a person's approval |
| Guardrail | Check that blocks or rewrites unsafe input or output |
| Prompt injection | Text that tries to override instructions (direct or indirect) |
| Jailbreak | Trick to make the model ignore its rules |
| Over-refusal | Refusing legitimate requests |
| PII | Personally identifiable information |
| Golden dataset | Hand-checked test cases with expected behaviour |
| Faithfulness | Share of answer claims supported by retrieved context |
| Context precision / recall | Were retrieved chunks relevant / complete |
| LLM-as-Judge | A model scores outputs against a rubric |
| G-Eval | Judge reasons step by step before scoring |
| Cohen's kappa | Agreement between judge and human, corrected for chance |
| Trace / span | One request / one step inside it |
| Eval gate | CI step that blocks merges on quality regressions |
| Circuit breaker | Temporarily skip a failing provider |
| Data flywheel | Production failures become new test cases |
| ASR | Attack success rate |
