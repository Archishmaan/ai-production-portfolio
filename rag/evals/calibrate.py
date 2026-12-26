"""Pick the refusal threshold on calibration.json, never on the golden set.

Tuning on the golden set would make its refusal numbers look better than they are.
"""
import json
import os
from pathlib import Path

from app.models import make_embedder, make_reranker
from app.pipeline import Pipeline
from app.store import Store

if __name__ == "__main__":
    p = Pipeline(Store(os.environ["DATABASE_URL"]), make_embedder(), make_reranker())
    sets = json.loads((Path(__file__).parent / "calibration.json").read_text())
    score = {k: sorted((round(p.retrieve(q, 1)[0]["scores"]["rerank"], 2), q) for q in qs) for k, qs in sets.items()}
    for k, rows in score.items():
        print(k, *rows, sep="\n  ")
    print("\nthreshold  answerable refused  unanswerable let through")
    for t in range(-11, 3):
        print(f"{t:>9}  {sum(s < t for s, _ in score['answerable']):>18}"
              f"  {sum(s >= t for s, _ in score['unanswerable']):>24}")
