"""Embedding and reranking behind small interfaces.

local  : real ONNX models on CPU (bge-small-en-v1.5, ms-marco-MiniLM-L-6-v2)
hash   : feature hashing. Word overlap only, no meaning. For quick tests.
lexical: term-overlap scorer, the fallback when no cross-encoder is available.
openai : optional real embeddings; needs OPENAI_API_KEY and costs money.
"""
import math
import os
import re
import zlib

import httpx

DIM = 384
CACHE = os.getenv("MODEL_CACHE", "/models")


def terms(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


class HashEmbedder:
    name = "hash"

    def embed(self, texts, query=False):
        out = []
        for t in texts:
            v = [0.0] * DIM
            for w in terms(t):
                h = zlib.crc32(w.encode())
                v[h % DIM] += 1 if h >> 31 else -1
            n = math.sqrt(sum(x * x for x in v)) or 1
            out.append([x / n for x in v])
        return out


class LocalEmbedder:
    name = "bge-small-en-v1.5"

    def __init__(self):
        from fastembed import TextEmbedding
        self.model = TextEmbedding("BAAI/bge-small-en-v1.5", cache_dir=CACHE)

    def embed(self, texts, query=False):
        fn = self.model.query_embed if query else self.model.embed
        return [v.tolist() for v in fn(texts)]


class OpenAIEmbedder:
    name = "text-embedding-3-small"

    def embed(self, texts, query=False):
        r = httpx.post("https://api.openai.com/v1/embeddings", timeout=30,
                       headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"},
                       json={"model": self.name, "input": texts, "dimensions": DIM})
        r.raise_for_status()
        return [d["embedding"] for d in r.json()["data"]]


class LocalReranker:
    """Cross-encoder: reads question and chunk together, returns a relevance logit."""
    name = "ms-marco-MiniLM-L-6-v2"
    # Below this, the best chunk is treated as not answering the question. Chosen
    # with evals/calibrate.py: the highest whole number that refuses none of the
    # calibration set's answerable questions. The LLM is the second check.
    min_score = float(os.getenv("MIN_RERANK_SCORE", "-7.0"))

    def __init__(self):
        from fastembed.rerank.cross_encoder import TextCrossEncoder
        self.model = TextCrossEncoder("Xenova/ms-marco-MiniLM-L-6-v2", cache_dir=CACHE)

    def score(self, question, docs):
        return [float(s) for s in self.model.rerank(question, docs)]


STOP = set("a an and are as at be by do does for from how i if in is it of on or our should that the their to "
           "we what when where which who why with you your".split())


class LexicalReranker:
    """Share of the question's content words that appear in the chunk (0 to 1)."""
    name = "lexical-overlap"
    min_score = 0.34

    def score(self, question, docs):
        q = {w[:6] for w in terms(question) if w not in STOP} or {""}
        return [len(q & {w[:6] for w in terms(d)}) / len(q) for d in docs]


def make_embedder():
    return {"hash": HashEmbedder, "local": LocalEmbedder, "openai": OpenAIEmbedder}[os.getenv("EMBEDDER", "local")]()


def make_reranker():
    return {"local": LocalReranker, "lexical": LexicalReranker}[os.getenv("RERANKER", "local")]()
