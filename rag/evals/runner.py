"""Evals over the golden set. Writes evals/results.md.

  hit-rate@k    share of answerable questions whose expected passage is in the top k.
                A hit needs the right document AND the right passage in it.
  MRR           mean of 1/rank of that passage (within the top 10).
  groundedness  share of answer sentences that cite a source and whose content words
                mostly (60% or more) appear in the cited chunk.
  refusal       share of unanswerable questions that were refused, and share of
                answerable questions that were wrongly refused.
"""
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from app.models import STOP, terms

HERE = Path(__file__).parent
MODES = ["keyword", "dense", "hybrid", "hybrid_rerank"]
K = 3


def rank_of(case, hits):
    return next((i for i, h in enumerate(hits, 1)
                 if h["source"] == case["source"] and case["contains"] in h["content"]), None)


def grounded(answer: dict) -> list[bool]:
    cited = {c["n"]: c["content"] for c in answer["citations"]}
    out = []
    for sentence, refs in re.findall(r"(.+?)((?:\s*\[\d+\])+|$)", answer["answer"], re.S):
        w = {t for t in terms(sentence) if t not in STOP}
        if not w:
            continue
        src = set(terms(" ".join(cited.get(int(n), "") for n in re.findall(r"\d+", refs))))
        out.append(len(w & src) / len(w) >= 0.6)
    return out


def run(pipeline, write: bool = True) -> dict:
    golden = json.loads((HERE / "golden.json").read_text())
    yes, no = [c for c in golden if c["source"]], [c for c in golden if not c["source"]]
    stages, misses = {}, []
    for mode in MODES:
        ranks = [rank_of(c, pipeline.retrieve(c["q"], 10, mode)) for c in yes]
        stages[mode] = {"hit_rate_at_1": sum(r == 1 for r in ranks) / len(yes),
                        f"hit_rate_at_{K}": sum(bool(r and r <= K) for r in ranks) / len(yes),
                        "mrr": sum(1 / r for r in ranks if r) / len(yes)}
        if mode == MODES[-1]:
            misses = [c["q"] for c, r in zip(yes, ranks) if not r or r > K]
    answers = [pipeline.answer(c["q"]) for c in yes]
    checks = [ok for a in answers if a["supported"] for ok in grounded(a)]
    result = {
        "date": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "k": K, "answerable": len(yes), "unanswerable": len(no),
        "hit_rate": round(stages["hybrid_rerank"][f"hit_rate_at_{K}"], 4),
        "stages": {m: {k: round(v, 4) for k, v in s.items()} for m, s in stages.items()},
        "groundedness": round(sum(checks) / len(checks), 4) if checks else 0.0,
        "correct_refusals": round(sum(not pipeline.answer(c["q"])["supported"] for c in no) / len(no), 4),
        "wrong_refusals": round(sum(not a["supported"] for a in answers) / len(yes), 4),
        "missed_questions": misses,
        "embedder": pipeline.embedder.name, "reranker": pipeline.reranker.name,
        "llm_providers": sorted({a["llm"]["provider"] for a in answers if a["llm"]}),
    }
    previous = pipeline.store.save_eval(result)
    result["previous_hit_rate"] = previous and previous["hit_rate"]
    if write:
        (HERE / "results.md").write_text(report(result))
    return result


def report(r: dict) -> str:
    rows = "\n".join(f"| {m} | {s['hit_rate_at_1']:.0%} | {s[f'hit_rate_at_{K}']:.0%} | {s['mrr']:.2f} |"
                     for m, s in r["stages"].items())
    misses = "\n".join(f"- {q}" for q in r["missed_questions"]) or "- none"
    return f"""# RAG eval results

Run: {r['date']}. Embedder: {r['embedder']}. Reranker: {r['reranker']}. LLM: {', '.join(r['llm_providers'])}.
Golden set: {r['answerable']} answerable and {r['unanswerable']} unanswerable questions over 7 short fictional documents.

| Retrieval stage | hit-rate@1 | hit-rate@{K} | MRR |
|---|---|---|---|
{rows}

| Answer check | Result |
|---|---|
| Groundedness | {r['groundedness']:.0%} |
| Unanswerable questions refused | {r['correct_refusals']:.0%} |
| Answerable questions wrongly refused | {r['wrong_refusals']:.0%} |

Questions whose passage was not in the top {K}:

{misses}

How to read this: retrieval runs on real models, so the retrieval numbers are real, but the set is
small (one question is worth about {1 / r['answerable']:.0%}) and written by the same author as the documents. With a mock LLM,
groundedness only shows that the citation plumbing works, because the mock copies sentences from the sources.
"""


if __name__ == "__main__":
    import os

    from app.models import make_embedder, make_reranker
    from app.pipeline import Pipeline
    from app.store import Store
    print(json.dumps(run(Pipeline(Store(os.environ["DATABASE_URL"]), make_embedder(), make_reranker())), indent=2))
