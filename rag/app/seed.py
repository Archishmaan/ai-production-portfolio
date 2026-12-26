"""Index the fictional demo documents. Safe to run on every start."""
import os
import re
from pathlib import Path

from .models import make_embedder, make_reranker
from .pipeline import Pipeline
from .store import Store


def seed(pipeline):
    for f in sorted((Path(__file__).parent.parent / "demo_docs").glob("*.md")):
        text = f.read_text()
        meta = dict(re.findall(r"^(owner|updated_at): (.+)$", text, re.M))
        body = text.split("---", 2)[2]  # drop the front matter
        print(f.name, pipeline.ingest(body, f.name, meta.get("owner"), meta.get("updated_at")), "chunks")


if __name__ == "__main__":
    seed(Pipeline(Store(os.environ["DATABASE_URL"]), make_embedder(), make_reranker()))
