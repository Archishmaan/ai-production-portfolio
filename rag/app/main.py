import io
import os
from contextlib import asynccontextmanager
from pathlib import PurePath

import httpx
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from .models import make_embedder, make_reranker
from .pipeline import Pipeline
from .store import Store

MAX_BYTES = 5_000_000


class TextDoc(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_BYTES)
    source: str = Field(min_length=1, max_length=300)
    owner: str | None = None
    updated_at: str | None = None


class Query(BaseModel):
    question: str = Field(min_length=3, max_length=1000)
    k: int = Field(4, ge=1, le=10)


@asynccontextmanager
async def lifespan(app: FastAPI):
    store = Store(os.environ["DATABASE_URL"])
    app.state.pipeline = Pipeline(store, make_embedder(), make_reranker())
    yield
    store.pool.close()


app = FastAPI(title="RAG service", lifespan=lifespan)


def extract(name: str, data: bytes) -> str:
    ext = PurePath(name).suffix.lower()
    if ext in (".md", ".txt"):
        return data.decode("utf-8", errors="replace")
    if ext == ".pdf":
        from pypdf import PdfReader
        from pypdf.errors import PyPdfError
        try:
            return "\n\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(data)).pages)
        except PyPdfError as e:
            raise ValueError(f"unreadable PDF: {e}")
    raise ValueError("only .md, .txt and .pdf files are supported")


@app.post("/ingest", status_code=201)
async def ingest(request: Request):
    """JSON {text, source, owner?, updated_at?}, or a multipart form with `file` and the same fields."""
    try:
        if request.headers.get("content-type", "").startswith("multipart/form-data"):
            form = await request.form()
            f = form.get("file")
            if f is None or isinstance(f, str):
                raise ValueError("form needs a `file`")
            data = await f.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise ValueError("file is over 5 MB")
            doc = TextDoc(text=await run_in_threadpool(extract, f.filename or "", data),
                          source=form.get("source") or f.filename, owner=form.get("owner"),
                          updated_at=form.get("updated_at"))
        else:
            doc = TextDoc(**await request.json())
        n = await run_in_threadpool(app.state.pipeline.ingest, doc.text, doc.source, doc.owner, doc.updated_at)
    except ValidationError as e:
        raise HTTPException(422, "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()))
    except (ValueError, TypeError) as e:
        raise HTTPException(422, str(e))
    return {"source": doc.source, "chunks": n}


@app.get("/sources")
def sources():
    return {"sources": app.state.pipeline.store.sources()}


@app.post("/search")
def search(q: Query):
    """Retrieval only, with the score from every stage."""
    return {"results": app.state.pipeline.retrieve(q.question, q.k)}


@app.post("/query")
def query(q: Query):
    try:
        return app.state.pipeline.answer(q.question, q.k)
    except httpx.HTTPStatusError as e:
        raise HTTPException(502, f"gateway returned {e.response.status_code}: {e.response.text[:300]}")
    except httpx.HTTPError as e:
        raise HTTPException(502, f"gateway unreachable: {type(e).__name__}")


@app.post("/evals/run")
def run_evals():
    from evals.runner import run
    return run(app.state.pipeline, write=False)  # only `make evals` updates results.md


@app.get("/healthz")
def healthz():
    p = app.state.pipeline
    return {"status": "ok", "embedder": p.embedder.name, "reranker": p.reranker.name}
