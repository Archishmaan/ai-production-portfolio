"""Real Postgres (rag_test) and the real local models. The gateway HTTP call is
faked, so these tests need no other service."""
import io
import json
import os

import httpx
import pytest
from fastapi.testclient import TestClient

os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]

from app import main  # noqa: E402
from app.chunking import chunk  # noqa: E402
from app.models import HashEmbedder, LexicalReranker  # noqa: E402
from app.pipeline import rrf  # noqa: E402
from app.seed import seed  # noqa: E402

CALLS = []
REPLY = {"text": "Rotation needs a ticket [1]."}


def gateway(request):
    CALLS.append(json.loads(request.content))
    return httpx.Response(200, json={"choices": [{"message": {"content": REPLY["text"]}}],
                                     "gateway": {"provider": "fake"}})


@pytest.fixture(scope="module")
def client():
    with TestClient(main.app) as c:
        p = main.app.state.pipeline
        with p.store.pool.connection() as conn:
            conn.execute("TRUNCATE documents CASCADE")
        p.http = httpx.Client(base_url="http://gw", transport=httpx.MockTransport(gateway))
        seed(p)
        yield c


@pytest.fixture(autouse=True)
def reset():
    CALLS.clear()
    REPLY["text"] = "Rotation needs a ticket [1]."


def test_chunks_overlap_and_respect_size():
    text = "# Title\n" + " ".join(f"Sentence number {i} is here." for i in range(100))
    parts = chunk(text, size=300, overlap=60)
    assert len(parts) > 5
    assert all(p.startswith("Title\n") and len(p) <= 300 + len("Title\n") for p in parts)
    last = parts[0].split(". ")[-1]
    assert last in parts[1]


def test_rrf_prefers_items_found_by_both():
    a, b, c = ({"id": i} for i in (1, 2, 3))
    assert [r["id"] for r in rrf([a, b], [c, b])][0] == 2


def test_ingest_stores_chunks_and_replaces_on_reingest(client):
    doc = {"text": "# Tea\nThe kettle is on floor two.", "source": "tea.md", "owner": "Ops"}
    for _ in range(2):
        r = client.post("/ingest", json=doc)
        assert r.status_code == 201 and r.json()["chunks"] == 1
    assert [s["chunks"] for s in client.get("/sources").json()["sources"] if s["source"] == "tea.md"] == [1]


def test_ingest_files(client):
    r = client.post("/ingest", files={"file": ("note.txt", b"The lift is broken.")}, data={"owner": "Ops"})
    assert r.status_code == 201 and r.json()["source"] == "note.txt"
    assert client.post("/ingest", files={"file": ("x.exe", b"MZ")}).status_code == 422
    assert client.post("/ingest", files={"file": ("x.pdf", b"not a pdf")}).status_code == 422
    assert client.post("/ingest", json={"text": "", "source": "x"}).status_code == 422


def test_ingest_pdf(client):
    # Smallest useful PDF: one page showing one line of text.
    stream = b"BT /F1 12 Tf 20 100 Td (The vault code word is marmalade.) Tj ET"
    objs = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
            b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 200]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
            b"<</Length %d>>stream\n%s\nendstream" % (len(stream), stream),
            b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    out, offsets = io.BytesIO(b"%PDF-1.4\n"), []
    out.seek(0, 2)
    for i, o in enumerate(objs, 1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj%s endobj\n" % (i, o))
    xref = out.tell()
    out.write(b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % o for o in offsets))
    out.write(b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % xref)
    assert client.post("/ingest", files={"file": ("vault.pdf", out.getvalue())}).status_code == 201
    hits = client.post("/search", json={"question": "What is the vault code word?"}).json()["results"]
    assert "marmalade" in hits[0]["content"]


def test_keyword_heavy_query(client):
    top = client.post("/search", json={"question": "KS-4012"}).json()["results"][0]
    assert "KS-4012" in top["content"] and top["scores"]["keyword_rank"] == 1


def test_meaning_heavy_query(client):
    # "emergency credentials", "crisis" and "hand out" do not appear in the passage.
    hits = client.post("/search", json={"question": "Who can hand out emergency credentials in a crisis?"}).json()
    assert "Break-glass" in hits["results"][0]["content"]


def test_answer_has_citations(client):
    r = client.post("/query", json={"question": "What is needed before rotating keys?"}).json()
    assert r["supported"] and r["citations"][0]["source"] == "key-rotation.md"
    assert "TASK:grounded_answer" in CALLS[0]["messages"][0]["content"]


def test_refuses_uncovered_question_without_calling_the_llm(client):
    r = client.post("/query", json={"question": "What is the parental leave policy?"}).json()
    assert not r["supported"] and r["citations"] == [] and CALLS == []


@pytest.mark.parametrize("text", ["NOT_SUPPORTED", "Trust me, no source.", "Made up [9]."])
def test_refuses_when_model_gives_no_valid_citation(client, text):
    REPLY["text"] = text
    r = client.post("/query", json={"question": "What is needed before rotating keys?"}).json()
    assert not r["supported"] and len(CALLS) == 1


def test_fallback_models_work_without_downloads():
    assert len(HashEmbedder().embed(["hello"])[0]) == 384
    s = LexicalReranker().score("rotate api keys", ["Rotate the API keys", "Tea and cake"])
    assert s[0] == 1 and s[1] == 0
