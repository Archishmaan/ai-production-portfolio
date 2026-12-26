import hashlib

from psycopg.rows import dict_row
from psycopg.types.json import Json
from psycopg_pool import ConnectionPool

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id text PRIMARY KEY,
  request text NOT NULL,
  status text NOT NULL,
  pending jsonb,
  token_hash text,
  webhook_sent boolean NOT NULL DEFAULT false,
  error text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS tool_log (
  run_id text NOT NULL,
  step int NOT NULL,
  tool text NOT NULL,
  result jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (run_id, step)
);
CREATE TABLE IF NOT EXISTS notes (
  id bigserial PRIMARY KEY,
  note text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
"""


def sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class DB:
    def __init__(self, dsn: str):
        # autocommit is what the LangGraph Postgres checkpointer expects.
        self.pool = ConnectionPool(dsn, open=True, min_size=1, max_size=10,
                                   kwargs={"row_factory": dict_row, "autocommit": True, "prepare_threshold": 0})
        for statement in SCHEMA.split(";"):  # prepared statements take one command each
            if statement.strip():
                self.run_sql(statement)

    def run_sql(self, sql, params=None):
        with self.pool.connection() as c:
            return c.execute(sql, params).rowcount

    def rows(self, sql, params=None) -> list[dict]:
        with self.pool.connection() as c:
            return c.execute(sql, params).fetchall()

    def set_status(self, run_id, status, error=None):
        self.run_sql("UPDATE runs SET status=%s, error=%s, pending=NULL, token_hash=NULL, updated_at=now() "
                     "WHERE id=%s", (status, error, run_id))

    def pause(self, run_id, pending, token):
        self.run_sql("UPDATE runs SET status='awaiting_approval', pending=%s, token_hash=%s, webhook_sent=false, "
                     "updated_at=now() WHERE id=%s", (Json(pending), sha(token), run_id))

    def claim_decision(self, run_id, token) -> bool:
        """Move a paused run to running. Only one caller can win, so a double click
        cannot resume twice. token=None means the caller used the admin key."""
        return 1 == self.run_sql(
            "UPDATE runs SET status='running', pending=NULL, token_hash=NULL, updated_at=now() "
            "WHERE id=%s AND status='awaiting_approval' AND (%s::text IS NULL OR token_hash=%s)",
            (run_id, token and sha(token), token and sha(token)))

    def once(self, run_id, step, tool, fn) -> dict:
        """Run a tool at most once per completed step, so replaying a run after a
        crash returns the stored result instead of acting again."""
        key = (run_id, step)
        if old := self.rows("SELECT result FROM tool_log WHERE run_id=%s AND step=%s", key):
            return old[0]["result"]
        result = fn()
        self.run_sql("INSERT INTO tool_log (run_id, step, tool, result) VALUES (%s,%s,%s,%s) "
                     "ON CONFLICT DO NOTHING", (*key, tool, Json(result)))
        return result
