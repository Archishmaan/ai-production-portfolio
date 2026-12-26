"""Chunks in Postgres: a pgvector column for meaning, a tsvector column for exact words."""
from psycopg.rows import dict_row
from psycopg.types.json import Json
from psycopg_pool import ConnectionPool

from .models import DIM

SCHEMA = f"""
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS documents (
  id bigserial PRIMARY KEY,
  source text UNIQUE NOT NULL,
  owner text,
  updated_at text,
  embedder text NOT NULL,
  ingested_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS chunks (
  id bigserial PRIMARY KEY,
  document_id bigint NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  position int NOT NULL,
  content text NOT NULL,
  embedding vector({DIM}) NOT NULL,
  tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED
);
CREATE INDEX IF NOT EXISTS chunks_tsv ON chunks USING gin (tsv);
CREATE INDEX IF NOT EXISTS chunks_vec ON chunks USING hnsw (embedding vector_cosine_ops);
CREATE TABLE IF NOT EXISTS eval_runs (
  id bigserial PRIMARY KEY,
  result jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
"""

FIELDS = "c.id, d.source, d.owner, d.updated_at, c.position, c.content"


def vec(v: list[float]) -> str:
    return "[" + ",".join(f"{x:.7g}" for x in v) + "]"


class Store:
    def __init__(self, dsn: str):
        self.pool = ConnectionPool(dsn, open=True, min_size=1, max_size=8, kwargs={"row_factory": dict_row})
        with self.pool.connection() as c:
            c.execute(SCHEMA)

    def replace_document(self, source, owner, updated_at, embedder, chunks, vectors) -> None:
        """Re-ingesting a source replaces its old chunks in one transaction."""
        with self.pool.connection() as c:
            c.execute("DELETE FROM documents WHERE source = %s", (source,))
            doc = c.execute("INSERT INTO documents (source, owner, updated_at, embedder) "
                            "VALUES (%s, %s, %s, %s) RETURNING id",
                            (source, owner, updated_at, embedder)).fetchone()["id"]
            with c.cursor() as cur:
                cur.executemany("INSERT INTO chunks (document_id, position, content, embedding) "
                                "VALUES (%s, %s, %s, %s)",
                                [(doc, i, t, vec(v)) for i, (t, v) in enumerate(zip(chunks, vectors))])

    def dense(self, qvec, limit) -> list[dict]:
        with self.pool.connection() as c:
            return c.execute(f"""SELECT {FIELDS}, 1 - (c.embedding <=> %(v)s::vector) AS score
                FROM chunks c JOIN documents d ON d.id = c.document_id
                ORDER BY c.embedding <=> %(v)s::vector LIMIT %(n)s""", {"v": vec(qvec), "n": limit}).fetchall()

    def keyword(self, question, limit) -> list[dict]:
        # plainto_tsquery requires every word to match, which a full question
        # rarely does, so the terms are ORed and ts_rank_cd orders the matches.
        with self.pool.connection() as c:
            return c.execute(f"""
                WITH q AS (SELECT replace(plainto_tsquery('english', %(q)s)::text, '&', '|')::tsquery AS tsq)
                SELECT {FIELDS}, ts_rank_cd(c.tsv, q.tsq, 1) AS score
                FROM q, chunks c JOIN documents d ON d.id = c.document_id
                WHERE c.tsv @@ q.tsq ORDER BY score DESC, c.id LIMIT %(n)s""",
                {"q": question, "n": limit}).fetchall()

    def sources(self) -> list[dict]:
        with self.pool.connection() as c:
            return c.execute("""SELECT d.source, d.owner, d.updated_at, d.embedder, count(c.id) AS chunks
                FROM documents d LEFT JOIN chunks c ON c.document_id = d.id
                GROUP BY d.id ORDER BY d.source""").fetchall()

    def save_eval(self, result: dict) -> dict | None:
        """Store this run and return the one before it."""
        with self.pool.connection() as c:
            prev = c.execute("SELECT result FROM eval_runs ORDER BY id DESC LIMIT 1").fetchone()
            c.execute("INSERT INTO eval_runs (result) VALUES (%s)", (Json(result),))
        return prev and prev["result"]
