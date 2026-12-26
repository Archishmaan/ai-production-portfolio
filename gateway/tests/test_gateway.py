"""Run against real Postgres and Redis (the gateway_test database, Redis db 1).
Only the outgoing webhook is faked."""
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx
import psycopg
import pytest
import redis
from fastapi.testclient import TestClient

os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
os.environ["REDIS_URL"] = os.environ["TEST_REDIS_URL"]
os.environ["GATEWAY_ADMIN_KEY"] = "test-admin"
os.environ["GATEWAY_WEBHOOK_URL"] = "http://webhook.test/events"
os.environ["OPENAI_API_KEY"] = os.environ["ANTHROPIC_API_KEY"] = ""

from app import main, providers  # noqa: E402

ADMIN = {"X-Admin-Key": "test-admin"}


@pytest.fixture(scope="module")
def client():
    with TestClient(main.app) as c:
        yield c


@pytest.fixture(autouse=True)
def reset_mocks(client):
    for p in main.app.state.providers:
        p.set_failure("none")
    with redis.Redis.from_url(os.environ["REDIS_URL"]) as r:
        r.delete("outage:mock-primary", "outage:mock-secondary")


@pytest.fixture
def events(client, monkeypatch):
    seen = []

    async def fake_post(url, json=None, **kw):
        seen.append((url, json))
        return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(main.app.state.http, "post", fake_post)
    return seen


def wait_for(events, n=1):
    for _ in range(100):
        if len(events) >= n:
            break
        time.sleep(0.02)
    return [e for _, e in events]


def team(client, budget=1.0, rpm=600):
    t = client.post("/admin/teams", headers=ADMIN, json={
        "name": f"t-{uuid.uuid4().hex[:8]}", "monthly_budget_usd": budget, "rpm_limit": rpm}).json()
    key = client.post(f"/admin/teams/{t['id']}/keys", headers=ADMIN).json()["api_key"]
    return t, {"Authorization": f"Bearer {key}"}


def ask(client, auth, content="hello", **kw):
    return client.post("/v1/chat/completions", headers=auth,
                       json={"model": "fast", "messages": [{"role": "user", "content": content}], **kw})


def usage(client, t):
    rows = client.get("/admin/usage", headers=ADMIN).json()["teams"]
    return next(r for r in rows if r["team_id"] == t["id"])


def test_bad_key_is_rejected(client):
    assert ask(client, {"Authorization": "Bearer nope"}).status_code == 401
    assert ask(client, {}).status_code == 401
    assert client.get("/admin/usage").status_code == 401


def test_key_is_stored_hashed(client):
    _, auth = team(client)
    raw = auth["Authorization"].split()[1]
    with psycopg.connect(os.environ["DATABASE_URL"]) as c:
        stored = [r[0] for r in c.execute("SELECT key_hash FROM api_keys")]
    assert raw not in stored


def test_happy_path_returns_openai_shape_and_records_usage(client):
    t, auth = team(client)
    r = ask(client, auth)
    assert r.status_code == 200
    body = r.json()
    assert body["choices"][0]["message"]["content"].startswith("[mock reply]")
    assert body["gateway"]["provider"] == "mock-primary"
    u = usage(client, t)
    assert u["requests"] == 1
    assert u["spend_usd"] == pytest.approx(body["gateway"]["estimated_cost"], abs=1e-6)


def test_unknown_model(client):
    _, auth = team(client)
    assert ask(client, auth, model="nope").status_code == 400


def test_rate_limit(client):
    _, auth = team(client, rpm=3)
    codes = [ask(client, auth).status_code for _ in range(3)]
    r = ask(client, auth)
    assert codes == [200] * 3
    assert r.status_code == 429 and 1 <= int(r.headers["Retry-After"]) <= 20


def test_budget_cutoff_and_alerts(client, events):
    t, auth = team(client, budget=0.01)
    codes = []
    for _ in range(60):
        codes.append(ask(client, auth, content="x" * 400, max_tokens=60).status_code)
        if codes[-1] != 200:
            break
    assert codes[-1] == 402
    assert usage(client, t)["spend_usd"] <= 0.01
    ask(client, auth, content="x" * 400, max_tokens=60)  # refused again: no second alert
    names = [e["event"] for e in wait_for(events, 2)]
    assert sorted(names) == ["budget_100", "budget_80"]


def test_concurrent_requests_cannot_overspend(client):
    # Each request may cost 0.0077; the budget covers one at a time, not twenty.
    t, auth = team(client, budget=0.01)
    barrier = threading.Barrier(20)

    def go(_):
        barrier.wait()
        return ask(client, auth, max_tokens=512).status_code

    with ThreadPoolExecutor(20) as ex:
        codes = list(ex.map(go, range(20)))
    assert 402 in codes and 200 in codes
    assert usage(client, t)["spend_usd"] <= 0.01


@pytest.mark.parametrize("mode", ["timeout", "error_500", "rate_limit"])
def test_failover_and_webhook(client, events, mode):
    main.app.state.providers[0].set_failure(mode)
    _, auth = team(client)
    r = ask(client, auth)
    assert r.status_code == 200
    g = r.json()["gateway"]
    assert g["provider"] == "mock-secondary" and len(g["attempts"]) == 2
    e = wait_for(events)[0]
    assert (e["event"], e["provider"], e["next_provider"]) == ("provider_down", "mock-primary", "mock-secondary")


def test_outage_sends_one_alert_at_each_end(client, events, monkeypatch):
    monkeypatch.setitem(main.load_config(), "outage_quiet_seconds", 0)
    _, auth = team(client)
    main.app.state.providers[0].set_failure("error_500")
    with ThreadPoolExecutor(10) as ex:
        assert all(r.status_code == 200 for r in ex.map(lambda _: ask(client, auth), range(30)))
    main.app.state.providers[0].set_failure("none")
    for _ in range(5):
        ask(client, auth)
    wait_for(events, 2)
    time.sleep(0.2)  # leave time for any extra alert to show up
    sent = [e for _, e in events]
    assert [e["event"] for e in sent] == ["provider_down", "provider_recovered"]
    assert sent[1]["failed_calls"] == 30


def test_flapping_provider_does_not_send_pairs(client, events):
    _, auth = team(client)
    for _ in range(5):  # fails, works, fails, works... inside the quiet period
        main.app.state.providers[0].set_failure("fail_first_n", 1)
        ask(client, auth)
        ask(client, auth)
    wait_for(events, 1)
    time.sleep(0.2)
    assert [e["event"] for _, e in events] == ["provider_down"]


def test_all_providers_fail(client, events):
    for p in main.app.state.providers:
        p.set_failure("error_500")
    t, auth = team(client)
    r = ask(client, auth)
    assert r.status_code == 502
    assert [a["outcome"] for a in r.json()["error"]["attempts"]] == ["http_500", "http_500"]
    assert {e["provider"] for e in wait_for(events, 2)} == {"mock-primary", "mock-secondary"}
    assert usage(client, t)["spend_usd"] == 0
    with psycopg.connect(os.environ["DATABASE_URL"]) as c:  # nothing left reserved
        assert c.execute("SELECT count(*) FROM reservations WHERE team_id = %s", (t["id"],)).fetchone()[0] == 0


def test_fail_first_n_recovers(client, events):
    client.post("/admin/mock/mock-primary", headers=ADMIN, json={"mode": "fail_first_n", "first_n": 2})
    _, auth = team(client)
    used = [ask(client, auth).json()["gateway"]["provider"] for _ in range(3)]
    assert used == ["mock-secondary", "mock-secondary", "mock-primary"]


def test_metrics_exposed(client):
    _, auth = team(client)
    ask(client, auth)
    text = client.get("/metrics").text
    assert "gateway_requests_total" in text and "gateway_budget_remaining_usd" in text


# The real providers are checked against a fake HTTP transport: request shape,
# response parsing and error mapping. They have not been called for real.
def provider_call(cls, status, body, seen):
    import asyncio

    def handler(req):
        import json
        seen.append(json.loads(req.content))
        return httpx.Response(status, json=body)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await cls("p", "k", c).complete("m", [{"role": "system", "content": "S"},
                                                         {"role": "user", "content": "U"}], 0.5, 50, 5)
    return asyncio.run(go())


def test_anthropic_request_and_response():
    seen = []
    out = provider_call(providers.AnthropicProvider, 200, {
        "content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": "hi"}],
        "usage": {"input_tokens": 3, "output_tokens": 1}, "stop_reason": "end_turn"}, seen)
    assert out.text == "hi" and out.prompt_tokens == 3
    assert seen[0]["system"] == "S" and [m["role"] for m in seen[0]["messages"]] == ["user"]
    assert "temperature" not in seen[0]


def test_openai_response():
    out = provider_call(providers.OpenAIProvider, 200, {
        "choices": [{"message": {"content": "hi"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 3, "completion_tokens": 1}}, [])
    assert out.text == "hi"


@pytest.mark.parametrize("status,retryable", [(500, True), (429, True), (401, False), (400, False)])
def test_provider_error_mapping(status, retryable):
    with pytest.raises(providers.ProviderError) as e:
        provider_call(providers.OpenAIProvider, status, {}, [])
    assert e.value.retryable is retryable
