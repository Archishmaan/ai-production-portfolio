"""Postgres: teams, hashed keys, budgets and usage.

Budgets use reserve-then-settle. Checking "spent < budget" and then calling the
provider would let concurrent requests all pass the check and overspend
together, so each request first reserves its worst-case cost under a row lock.
"""
import hashlib
import secrets

from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

SCHEMA = """
CREATE TABLE IF NOT EXISTS teams (
  id serial PRIMARY KEY,
  name text UNIQUE NOT NULL,
  monthly_budget_usd double precision NOT NULL CHECK (monthly_budget_usd >= 0),
  rpm_limit int NOT NULL CHECK (rpm_limit > 0),
  cutoff_month timestamptz  -- month in which the cut-off alert was already sent
);
CREATE TABLE IF NOT EXISTS api_keys (
  key_hash text PRIMARY KEY,
  team_id int NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS reservations (
  request_id text PRIMARY KEY,
  team_id int NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
  amount_usd double precision NOT NULL,
  expires_at timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS usage (
  request_id text PRIMARY KEY,
  team_id int NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
  provider text NOT NULL,
  model text NOT NULL,
  prompt_tokens int NOT NULL,
  completion_tokens int NOT NULL,
  cost_usd double precision NOT NULL,
  latency_ms int NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS usage_team_time ON usage (team_id, created_at);
CREATE TABLE IF NOT EXISTS attempts (
  id bigserial PRIMARY KEY,
  request_id text NOT NULL,
  provider text NOT NULL,
  outcome text NOT NULL,
  latency_ms int NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
"""

SPENT = """(SELECT coalesce(sum(cost_usd), 0) FROM usage
            WHERE team_id = %(team)s AND created_at >= date_trunc('month', now()))"""


def hash_key(key: str) -> str:
    # Keys are long random strings, so a fast hash is enough; there is no
    # low-entropy password here for an attacker to guess.
    return hashlib.sha256(key.encode()).hexdigest()


class BudgetExceeded(Exception):
    def __init__(self, spent: float, budget: float, first: bool):
        self.spent, self.budget, self.first = spent, budget, first


class Store:
    def __init__(self, dsn: str):
        self.pool = AsyncConnectionPool(dsn, open=False, min_size=1, max_size=10,
                                        kwargs={"row_factory": dict_row})

    async def open(self):
        await self.pool.open(wait=True, timeout=30)
        async with self.pool.connection() as c:
            await c.execute(SCHEMA)

    async def close(self):
        await self.pool.close()

    async def upsert_team(self, name: str, budget: float, rpm: int) -> dict:
        async with self.pool.connection() as c:
            cur = await c.execute(
                """INSERT INTO teams (name, monthly_budget_usd, rpm_limit) VALUES (%s, %s, %s)
                   ON CONFLICT (name) DO UPDATE SET
                     cutoff_month = CASE WHEN teams.monthly_budget_usd = excluded.monthly_budget_usd
                                         THEN teams.cutoff_month END,
                     monthly_budget_usd = excluded.monthly_budget_usd, rpm_limit = excluded.rpm_limit
                   RETURNING *""", (name, budget, rpm))
            return await cur.fetchone()

    async def issue_key(self, team_id: int, key: str | None = None) -> str | None:
        key = key or "gw_" + secrets.token_urlsafe(32)
        async with self.pool.connection() as c:
            if not await (await c.execute("SELECT 1 FROM teams WHERE id = %s", (team_id,))).fetchone():
                return None
            await c.execute("INSERT INTO api_keys (key_hash, team_id) VALUES (%s, %s) "
                            "ON CONFLICT DO NOTHING", (hash_key(key), team_id))
        return key

    async def team_for_key(self, key: str) -> dict | None:
        async with self.pool.connection() as c:
            cur = await c.execute("SELECT t.* FROM teams t JOIN api_keys k ON k.team_id = t.id "
                                  "WHERE k.key_hash = %s", (hash_key(key),))
            return await cur.fetchone()

    async def reserve(self, team_id: int, request_id: str, amount: float):
        refused = None
        async with self.pool.connection() as c:
            team = await (await c.execute("SELECT * FROM teams WHERE id = %s FOR UPDATE", (team_id,))).fetchone()
            # A crashed request leaves its reservation behind; expiry frees it.
            await c.execute("DELETE FROM reservations WHERE expires_at < now()")
            row = await (await c.execute(
                f"""SELECT {SPENT} AS spent, (SELECT coalesce(sum(amount_usd), 0)
                    FROM reservations WHERE team_id = %(team)s) AS held""", {"team": team_id})).fetchone()
            budget = team["monthly_budget_usd"]
            if row["spent"] + row["held"] + amount <= budget:
                await c.execute("INSERT INTO reservations VALUES (%s, %s, %s, now() + interval '5 minutes')",
                                (request_id, team_id, amount))
            else:
                # Alert once a month, and not when only other in-flight requests are in the way.
                first = False
                if row["spent"] + amount > budget:
                    cur = await c.execute(
                        """UPDATE teams SET cutoff_month = date_trunc('month', now()) WHERE id = %s
                           AND cutoff_month IS DISTINCT FROM date_trunc('month', now())""", (team_id,))
                    first = cur.rowcount == 1
                refused = BudgetExceeded(row["spent"], budget, first)
        if refused:  # raised after the commit, so the alert flag is kept
            raise refused

    async def release(self, request_id: str):
        async with self.pool.connection() as c:
            await c.execute("DELETE FROM reservations WHERE request_id = %s", (request_id,))

    async def settle(self, team_id: int, request_id: str, provider: str, model: str,
                     prompt_tokens: int, completion_tokens: int, cost: float, latency_ms: int) -> dict:
        """Swap the reservation for real usage. Returns spend before and after."""
        async with self.pool.connection() as c:
            team = await (await c.execute("SELECT * FROM teams WHERE id = %s FOR UPDATE", (team_id,))).fetchone()
            before = (await (await c.execute(f"SELECT {SPENT} AS s", {"team": team_id})).fetchone())["s"]
            await c.execute("DELETE FROM reservations WHERE request_id = %s", (request_id,))
            await c.execute("""INSERT INTO usage (request_id, team_id, provider, model, prompt_tokens,
                               completion_tokens, cost_usd, latency_ms) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                            (request_id, team_id, provider, model, prompt_tokens, completion_tokens,
                             cost, latency_ms))
            return {"before": before, "after": before + cost, "budget": team["monthly_budget_usd"]}

    async def record_attempts(self, request_id: str, attempts: list[dict]):
        async with self.pool.connection() as c, c.cursor() as cur:
            await cur.executemany(
                "INSERT INTO attempts (request_id, provider, outcome, latency_ms) VALUES (%s,%s,%s,%s)",
                [(request_id, a["provider"], a["outcome"], a["latency_ms"]) for a in attempts])

    async def usage_by_team(self) -> list[dict]:
        async with self.pool.connection() as c:
            cur = await c.execute("""
                SELECT t.id AS team_id, t.name AS team, t.monthly_budget_usd AS budget_usd, t.rpm_limit,
                       count(u.request_id) AS requests, coalesce(sum(u.cost_usd), 0) AS spend_usd
                FROM teams t LEFT JOIN usage u
                  ON u.team_id = t.id AND u.created_at >= date_trunc('month', now())
                GROUP BY t.id ORDER BY t.id""")
            rows = await cur.fetchall()
        for r in rows:
            r["spend_usd"] = round(r["spend_usd"], 6)
            r["remaining_usd"] = round(max(0.0, r["budget_usd"] - r["spend_usd"]), 6)
            r["percent_used"] = round(100 * r["spend_usd"] / r["budget_usd"], 1) if r["budget_usd"] else 100.0
        return rows
