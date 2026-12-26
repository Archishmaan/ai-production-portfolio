# RAG eval results

Run: 2026-12-26 14:39 UTC. Embedder: bge-small-en-v1.5. Reranker: ms-marco-MiniLM-L-6-v2. LLM: mock-primary.
Golden set: 18 answerable and 4 unanswerable questions over 7 short fictional documents.

| Retrieval stage | hit-rate@1 | hit-rate@3 | MRR |
|---|---|---|---|
| keyword | 72% | 78% | 0.74 |
| dense | 72% | 94% | 0.82 |
| hybrid | 78% | 83% | 0.82 |
| hybrid_rerank | 94% | 94% | 0.94 |

| Answer check | Result |
|---|---|
| Groundedness | 100% |
| Unanswerable questions refused | 100% |
| Answerable questions wrongly refused | 22% |

Questions whose passage was not in the top 3:

- Who updates customers while an outage is going on?

How to read this: retrieval runs on real models, so the retrieval numbers are real, but the set is
small (one question is worth about 6%) and written by the same author as the documents. With a mock LLM,
groundedness only shows that the citation plumbing works, because the mock copies sentences from the sources.
