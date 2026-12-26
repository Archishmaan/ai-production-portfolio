"""Real Postgres (agents_test) and the real LangGraph checkpointer. The planner
model, the RAG search and the outgoing webhook are faked."""
import json
import os
import time

import httpx
import pytest
from fastapi.testclient import TestClient

os.environ.update(DATABASE_URL=os.environ["TEST_DATABASE_URL"], AGENTS_ADMIN_KEY="test-admin",
                  AGENTS_WEBHOOK_URL="http://n8n.test/hook", PUBLIC_URL="http://agents.test")

from app import main, policy, tools  # noqa: E402

PROD = {"steps": [
    {"tool": "create_ticket", "args": {"title": "t"}},
    {"tool": "draft_access_change", "args": {"principal": "data team", "level": "read", "environment": "prod"}}]}
SUMMARY = {"steps": [{"tool": "send_summary", "args": {"topic": "incidents", "audience": "me"}}]}


def rotate(ticket):
    return {"steps": [{"tool": "rotate_api_keys", "args": {"service": "billing-sync", "ticket": ticket}}]}


@pytest.fixture
def world(monkeypatch):
    w = {"plan": SUMMARY, "hooks": [], "executed": []}

    def llm(self, system, user):
        return json.dumps(w["plan"]) if "TASK:plan" in system else "A summary."

    real_execute = tools.execute

    def spy(step, *a):
        w["executed"].append(step["tool"])
        return real_execute(step, *a)

    def post(url, json=None, **kw):
        w["hooks"].append(json)
        return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(tools.Clients, "llm", llm)
    monkeypatch.setattr(tools.Clients, "wiki_search", lambda s, q: [{"source": "a.md", "content": "Text."}])
    monkeypatch.setattr("app.graph.execute", spy)
    monkeypatch.setattr(main.httpx, "post", post)
    return w


@pytest.fixture
def client(world):
    with TestClient(main.app) as c:
        yield c


def start(client, request="do something"):
    return client.post("/runs", json={"request": request}).json()["run_id"]


def wait(client, run_id, *statuses):
    for _ in range(200):
        r = client.get(f"/runs/{run_id}").json()
        if r["status"] in statuses:
            return r
        time.sleep(0.03)
    raise AssertionError(f"still {r['status']}: {r['error']}")


def paused(client, world):
    world["plan"] = PROD
    run = start(client, "give the data team read access to prod")
    r = wait(client, run, "awaiting_approval")
    for _ in range(100):
        if world["hooks"]:
            break
        time.sleep(0.02)
    return run, r, world["hooks"][-1]


def test_planner_steps_and_auto_approval(client, world):
    r = wait(client, start(client), "completed")
    assert [s["tool"] for s in r["plan"]] == ["send_summary"]
    assert [d["agent"] for d in r["decisions"]] == ["planner", "researcher", "reviewer", "executor"]
    assert all(d["reason"] for d in r["decisions"]) and world["hooks"] == []


def test_prod_access_pauses_and_sends_webhook(client, world):
    run, r, hook = paused(client, world)
    assert r["pending"]["rule"] == "prod-access-needs-human"
    assert world["executed"] == ["create_ticket"]
    assert hook["run_id"] == run and hook["approve_url"].endswith(f"/runs/{run}/approve")
    assert hook["approval_token"] not in json.dumps(r)


def test_approve_resumes_once(client, world):
    run, _, hook = paused(client, world)
    h = {"X-Approval-Token": hook["approval_token"]}
    assert client.post(f"/runs/{run}/approve", headers=h, json={"by": "sam"}).status_code == 200
    r = wait(client, run, "completed")
    assert world["executed"] == ["create_ticket", "draft_access_change"]
    assert next(d for d in r["decisions"] if d["agent"] == "human")["by"] == "sam"
    assert client.post(f"/runs/{run}/approve", headers=h).status_code == 409


def test_reject_stops(client, world):
    run, _, hook = paused(client, world)
    client.post(f"/runs/{run}/reject", headers={"X-Approval-Token": hook["approval_token"]})
    wait(client, run, "rejected_by_human")
    assert world["executed"] == ["create_ticket"]


def test_approval_needs_the_right_token(client, world):
    run, _, _ = paused(client, world)
    assert client.post(f"/runs/{run}/approve").status_code == 401
    assert client.post(f"/runs/{run}/approve", headers={"X-Approval-Token": "guess"}).status_code == 409
    assert client.post(f"/runs/{run}/approve", headers={"X-Admin-Key": "guess"}).status_code == 401
    assert client.get(f"/runs/{run}").json()["status"] == "awaiting_approval"


def test_paused_run_survives_restart(world):
    with TestClient(main.app) as first:
        run, _, hook = paused(first, world)
    with TestClient(main.app) as second:  # new pool, new graph; state only in Postgres
        assert second.get(f"/runs/{run}").json()["status"] == "awaiting_approval"
        second.post(f"/runs/{run}/approve", headers={"X-Approval-Token": hook["approval_token"]})
        wait(second, run, "completed")
    assert world["executed"] == ["create_ticket", "draft_access_change"]


def test_interrupted_run_is_picked_up_after_restart(world):
    with TestClient(main.app):
        main.app.state.runner.db.run_sql("INSERT INTO runs (id, request, status) VALUES ('crash' || "
                                         "gen_random_uuid(), 'left running', 'running')")
        run = main.app.state.runner.db.rows("SELECT id FROM runs WHERE request='left running' "
                                            "ORDER BY created_at DESC LIMIT 1")[0]["id"]
    with TestClient(main.app) as c:
        wait(c, run, "completed")


@pytest.mark.parametrize("ticket,status", [(None, "rejected_by_policy"), ("OPS-1077", "rejected_by_policy"),
                                           ("OPS-1042", "completed")])
def test_rotation_needs_approved_ticket(client, world, ticket, status):
    world["plan"] = rotate(ticket)
    r = wait(client, start(client), "completed", "rejected_by_policy")
    assert r["status"] == status
    assert bool(world["executed"]) == (status == "completed")


def test_denied_plan_runs_nothing(client, world):
    world["plan"] = {"steps": [PROD["steps"][0], {"tool": "draft_access_change", "args": {
        "principal": "x", "level": "admin", "environment": "prod"}}]}
    wait(client, start(client), "rejected_by_policy")
    assert world["executed"] == []


def test_plan_that_hides_production_still_needs_a_person():
    step = {"tool": "draft_access_change", "args": {"principal": "x", "level": "read", "environment": "staging"}}
    assert policy.check(step, "read access to the production DB", {})["effect"] == "approval"
    assert policy.check(step, "read access to the staging DB", {})["effect"] == "allow"
    assert policy.check({"tool": "new_tool", "args": {}}, "", {})["effect"] == "approval"


def test_invalid_plan_fails_safely(client, world):
    world["plan"] = {"steps": [{"tool": "drop_database", "args": {}}]}
    r = wait(client, start(client), "failed")
    assert "unknown tool" in r["error"] and world["executed"] == []
