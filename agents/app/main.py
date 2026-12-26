import logging
import os
import secrets
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Header, HTTPException
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command
from pydantic import BaseModel, Field

from .db import DB
from .graph import build
from .tools import Clients

log = logging.getLogger("uvicorn.error")


class RunIn(BaseModel):
    request: str = Field(min_length=3, max_length=2000)


class DecisionIn(BaseModel):
    by: str = Field("unknown", max_length=100)
    reason: str = Field("", max_length=500)


class Runner:
    def __init__(self, dsn: str, clients: Clients):
        self.db = DB(dsn)
        saver = PostgresSaver(self.db.pool)
        saver.setup()
        self.graph = build(self.db, clients, saver)
        self.pool = ThreadPoolExecutor(4)

    def close(self):
        self.pool.shutdown(wait=True)
        self.db.pool.close()

    def recover(self):
        """After a restart: continue runs that were mid-flight, and re-send
        approval requests that were saved but never delivered."""
        for r in self.db.rows("SELECT id, request FROM runs WHERE status = 'running'"):
            started = self.graph.get_state(self.config(r["id"])).created_at is not None
            self.pool.submit(self.drive, r["id"], None if started else self.first_input(r["id"], r["request"]))
        for r in self.db.rows("SELECT id, request, pending FROM runs "
                              "WHERE status = 'awaiting_approval' AND NOT webhook_sent"):
            self.pool.submit(self.ask_human, r["id"], r["pending"])

    @staticmethod
    def config(run_id):
        return {"configurable": {"thread_id": run_id}}

    @staticmethod
    def first_input(run_id, request):
        return {"run_id": run_id, "request": request}

    def start(self, request: str) -> str:
        run_id = uuid.uuid4().hex
        self.db.run_sql("INSERT INTO runs (id, request, status) VALUES (%s, %s, 'running')", (run_id, request))
        self.pool.submit(self.drive, run_id, self.first_input(run_id, request))
        return run_id

    def drive(self, run_id, graph_input):
        """Run the graph until it finishes, fails or pauses for a person."""
        try:
            self.graph.invoke(graph_input, self.config(run_id))
            snap = self.graph.get_state(self.config(run_id))
            if snap.interrupts:
                self.ask_human(run_id, snap.interrupts[0].value)
            else:
                self.db.set_status(run_id, snap.values["outcome"])
        except Exception as e:
            log.exception("run %s failed", run_id)
            self.db.set_status(run_id, "failed", f"{type(e).__name__}: {e}"[:500])

    def ask_human(self, run_id, pending):
        token = secrets.token_urlsafe(24)  # single use; only its hash is stored
        self.db.pause(run_id, pending, token)
        url = os.getenv("AGENTS_WEBHOOK_URL")
        if not url:
            return
        request = self.db.rows("SELECT request FROM runs WHERE id=%s", (run_id,))[0]["request"]
        base = f"{os.environ['PUBLIC_URL']}/runs/{run_id}"
        body = {"run_id": run_id, "request": request, **pending, "approval_token": token,
                "approve_url": f"{base}/approve", "reject_url": f"{base}/reject", "status_url": base}
        for attempt in range(3):
            try:
                httpx.post(url, json=body, timeout=5).raise_for_status()
                self.db.run_sql("UPDATE runs SET webhook_sent=true WHERE id=%s", (run_id,))
                return
            except httpx.HTTPError as e:
                log.warning("approval webhook attempt %d failed: %s", attempt + 1, type(e).__name__)
                time.sleep(2 ** attempt)

    def decide(self, run_id, approved, d: DecisionIn, token):
        if not self.db.claim_decision(run_id, token):
            return False
        self.pool.submit(self.drive, run_id, Command(resume={"approved": approved, "by": d.by, "reason": d.reason}))
        return True

    def view(self, run_id) -> dict | None:
        rows = self.db.rows("SELECT id AS run_id, request, status, pending, error, created_at, updated_at "
                            "FROM runs WHERE id=%s", (run_id,))
        if not rows:
            return None
        v = self.graph.get_state(self.config(run_id)).values
        return {**rows[0], "plan": v.get("steps", []), "steps_done": v.get("i", 0),
                "tool_calls": v.get("tool_calls", []), "decisions": v.get("decisions", [])}


@asynccontextmanager
async def lifespan(app: FastAPI):
    e = os.environ
    app.state.runner = Runner(e["DATABASE_URL"], Clients(e["GATEWAY_URL"], e["GATEWAY_KEY"], e["RAG_URL"]))
    app.state.runner.recover()
    yield
    app.state.runner.close()


app = FastAPI(title="Agents service", lifespan=lifespan)


@app.post("/runs", status_code=202)
def create_run(r: RunIn):
    return {"run_id": app.state.runner.start(r.request)}


@app.get("/runs/{run_id}")
def get_run(run_id: str):
    if not (v := app.state.runner.view(run_id)):
        raise HTTPException(404, "No such run")
    return v


def decide(run_id: str, approved: bool, d: DecisionIn | None, token: str, admin_key: str):
    is_admin = bool(admin_key) and secrets.compare_digest(
        admin_key.encode(), os.environ["AGENTS_ADMIN_KEY"].encode())
    if not is_admin and not token:
        raise HTTPException(401, "Send X-Approval-Token or X-Admin-Key")
    if not app.state.runner.decide(run_id, approved, d or DecisionIn(), None if is_admin else token):
        raise HTTPException(409, "Run is not waiting for approval, or the token is wrong or already used")
    return {"run_id": run_id, "decision": "approved" if approved else "rejected"}


@app.post("/runs/{run_id}/approve")
def approve(run_id: str, d: DecisionIn | None = None, x_approval_token: str = Header(""),
            x_admin_key: str = Header("")):
    return decide(run_id, True, d, x_approval_token, x_admin_key)


@app.post("/runs/{run_id}/reject")
def reject(run_id: str, d: DecisionIn | None = None, x_approval_token: str = Header(""),
           x_admin_key: str = Header("")):
    return decide(run_id, False, d, x_approval_token, x_admin_key)


@app.get("/healthz")
def healthz():
    return {"status": "ok"}
