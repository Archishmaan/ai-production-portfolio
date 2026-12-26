import asyncio
import logging
import os
import secrets
import time
import uuid
from contextlib import asynccontextmanager
from typing import Literal

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Response
from fastapi.responses import JSONResponse
from opentelemetry import trace
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field
from redis.asyncio import Redis
from redis.exceptions import RedisError

from . import observability as obs
from . import outages
from .config import estimate_tokens, load_config, price
from .providers import AnthropicProvider, MockProvider, OpenAIProvider, ProviderError
from .ratelimit import take
from .store import BudgetExceeded, Store

tracer = trace.get_tracer("gateway")  # no-op unless OTEL_ENABLED=true


class Message(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str


class ChatRequest(BaseModel):
    model: str = "fast"
    messages: list[Message] = Field(min_length=1)
    temperature: float | None = Field(None, ge=0, le=2)
    max_tokens: int | None = Field(None, ge=1, le=8192)


class TeamIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    monthly_budget_usd: float = Field(ge=0)
    rpm_limit: int = Field(gt=0)


class MockFailure(BaseModel):
    mode: Literal["none", "fail_first_n", "timeout", "error_500", "rate_limit"]
    first_n: int = Field(0, ge=0)


def build_providers(client: httpx.AsyncClient) -> list:
    out = []
    for p in load_config()["providers"]:
        if p["type"] == "mock":
            env = p["name"].upper().replace("-", "_")
            out.append(MockProvider(p["name"], p.get("latency_ms", 0),
                                    os.getenv(f"{env}_FAIL_MODE") or "none",
                                    int(os.getenv(f"{env}_FAIL_FIRST_N") or 0)))
        elif key := os.getenv(f"{p['type'].upper()}_API_KEY"):
            out.append({"openai": OpenAIProvider, "anthropic": AnthropicProvider}[p["type"]](p["name"], key, client))
    return out


@asynccontextmanager
async def lifespan(app: FastAPI):
    obs.setup()
    s = app.state
    s.http = httpx.AsyncClient()
    s.store = Store(os.environ["DATABASE_URL"])
    await s.store.open()
    s.redis = Redis.from_url(os.environ["REDIS_URL"])
    s.providers = build_providers(s.http)
    s.tasks = set()
    for t in await s.store.usage_by_team():
        obs.REMAINING.labels(t["team"]).set(t["remaining_usd"])
    yield
    if s.tasks:
        await asyncio.wait(s.tasks, timeout=5)
    await s.redis.aclose()
    await s.store.close()
    await s.http.aclose()


app = FastAPI(title="LLM gateway", lifespan=lifespan)


def error(status: int, code: str, message: str, headers: dict | None = None, **extra) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message, **extra}}, status, headers)


async def deliver(url: str, event: dict):
    for attempt in range(3):
        try:
            (await app.state.http.post(url, json=event, timeout=5)).raise_for_status()
            return
        except httpx.HTTPError as e:
            reason = type(e).__name__
            await asyncio.sleep(0.5 * 2 ** attempt)
    obs.log("webhook_failed", logging.WARNING, webhook_event=event["event"], reason=reason)


def emit(event: dict):
    """Post to n8n in the background so a slow or dead webhook never delays a caller."""
    obs.log("webhook", webhook_event=event["event"], team=event.get("team"))
    if url := os.getenv("GATEWAY_WEBHOOK_URL"):
        task = asyncio.create_task(deliver(url, event))
        app.state.tasks.add(task)
        task.add_done_callback(app.state.tasks.discard)


async def track_outages(attempts: list[dict], quiet: int):
    """Alert when a provider goes down or recovers, not on every failed call."""
    try:
        for i, a in enumerate(attempts):
            if a["outcome"] == "ok":
                if ended := await outages.succeeded(app.state.redis, a["provider"], quiet):
                    emit({"event": "provider_recovered", "provider": a["provider"],
                          "failed_calls": ended[0], "seconds": ended[1]})
            elif a["retryable"] and await outages.failed(app.state.redis, a["provider"]):
                emit({"event": "provider_down", "provider": a["provider"], "reason": a["outcome"],
                      "next_provider": attempts[i + 1]["provider"] if i + 1 < len(attempts) else None})
    except RedisError as e:  # never fail an answered call over an alert
        obs.log("outage_tracking_failed", logging.WARNING, reason=type(e).__name__)


@app.post("/v1/chat/completions")
async def chat(req: ChatRequest, authorization: str = Header("")):
    s, cfg, start = app.state, load_config(), time.perf_counter()
    request_id = uuid.uuid4().hex

    scheme, _, key = authorization.partition(" ")
    team = await s.store.team_for_key(key) if scheme.lower() == "bearer" and key else None
    if not team:
        obs.REQUESTS.labels("unknown", "none", "401").inc()
        return error(401, "invalid_api_key", "Missing or unknown team API key.")

    def reject(status, code, message, headers=None, **extra):
        obs.REQUESTS.labels(team["name"], "none", str(status)).inc()
        obs.log("rejected", request_id=request_id, team=team["name"], status=status, code=code)
        return error(status, code, message, headers, request_id=request_id, **extra)

    if req.model not in cfg["models"]:
        return reject(400, "unknown_model", f"Unknown model. Available: {sorted(cfg['models'])}")
    prompt = "".join(m.content for m in req.messages)
    if len(prompt) > cfg["max_prompt_chars"]:
        return reject(413, "prompt_too_long", f"Prompt exceeds {cfg['max_prompt_chars']} characters.")
    if wait := await take(s.redis, team["id"], team["rpm_limit"]):
        return reject(429, "rate_limited", f"Over {team['rpm_limit']} requests per minute.",
                      {"Retry-After": str(wait)})

    mapping = cfg["models"][req.model]
    chain = [p for p in s.providers if p.name in mapping][:cfg["max_attempts"]]
    max_tokens = req.max_tokens or cfg["default_max_tokens"]
    # Reserve the most any provider in the chain could cost.
    worst = max(price(mapping[p.name], estimate_tokens(prompt), max_tokens) for p in chain)
    try:
        await s.store.reserve(team["id"], request_id, worst)
    except BudgetExceeded as e:
        if e.first:
            emit({"event": "budget_100", "team": team["name"], "spend_usd": round(e.spent, 6),
                  "budget_usd": e.budget, "request_id": request_id})
        return reject(402, "budget_exceeded", f"Team '{team['name']}' has used ${e.spent:.4f} of its "
                      f"${e.budget:.4f} monthly budget; this request could cost ${worst:.4f}.")

    attempts, result, used = [], None, None
    messages = [m.model_dump() for m in req.messages]
    try:
        for p in chain:
            t0 = time.perf_counter()
            outcome, retryable = "ok", False
            with tracer.start_as_current_span("provider.call", attributes={"provider": p.name}):
                try:
                    result = await p.complete(mapping[p.name], messages, req.temperature, max_tokens,
                                              cfg["timeout_seconds"])
                    used = p
                except ProviderError as e:
                    outcome, retryable = e.reason, e.retryable
            attempts.append({"provider": p.name, "outcome": outcome, "retryable": retryable,
                             "latency_ms": round((time.perf_counter() - t0) * 1000)})
            if used or not retryable:
                break
        await s.store.record_attempts(request_id, attempts)
        await track_outages(attempts, cfg["outage_quiet_seconds"])
        for a in attempts:
            del a["retryable"]  # internal, not part of the reply
        latency = time.perf_counter() - start
        latency_ms = round(latency * 1000)

        if len(attempts) > 1:
            obs.FAILOVERS.labels(attempts[0]["provider"], attempts[1]["provider"]).inc()
        if not used:
            return reject(502, "all_providers_failed", "No provider returned a response.", attempts=attempts)

        model_id = mapping[used.name]
        cost = price(model_id, result.prompt_tokens, result.completion_tokens)
        spend = await s.store.settle(team["id"], request_id, used.name, model_id, result.prompt_tokens,
                                     result.completion_tokens, cost, latency_ms)
    finally:
        if not used:
            await s.store.release(request_id)

    if spend["before"] < spend["budget"] * 0.8 <= spend["after"]:  # true for exactly one request
        emit({"event": "budget_80", "team": team["name"], "spend_usd": round(spend["after"], 6),
              "budget_usd": spend["budget"], "request_id": request_id})

    obs.REQUESTS.labels(team["name"], used.name, "200").inc()
    obs.LATENCY.labels(used.name).observe(latency)
    obs.TOKENS.labels(team["name"], "prompt").inc(result.prompt_tokens)
    obs.TOKENS.labels(team["name"], "completion").inc(result.completion_tokens)
    obs.COST.labels(team["name"]).inc(cost)
    obs.REMAINING.labels(team["name"]).set(max(0, spend["budget"] - spend["after"]))
    obs.log("completed", request_id=request_id, team=team["name"], provider=used.name, model=model_id,
            latency_ms=latency_ms, cost_usd=round(cost, 6), attempts=attempts)
    return {
        "id": f"chatcmpl-{request_id}", "object": "chat.completion", "created": int(time.time()),
        "model": req.model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": result.text},
                     "finish_reason": result.finish_reason}],
        "usage": {"prompt_tokens": result.prompt_tokens, "completion_tokens": result.completion_tokens,
                  "total_tokens": result.prompt_tokens + result.completion_tokens},
        "gateway": {"request_id": request_id, "provider": used.name, "latency_ms": latency_ms,
                    "tokens": result.prompt_tokens + result.completion_tokens,
                    "estimated_cost": round(cost, 6), "attempts": attempts},
    }


def admin(x_admin_key: str = Header("")):
    if not secrets.compare_digest(x_admin_key.encode(), os.environ["GATEWAY_ADMIN_KEY"].encode()):
        raise HTTPException(401, "Bad admin key")


@app.post("/admin/teams", status_code=201, dependencies=[Depends(admin)])
async def create_team(t: TeamIn):
    row = await app.state.store.upsert_team(t.name, t.monthly_budget_usd, t.rpm_limit)
    obs.REMAINING.labels(t.name).set(t.monthly_budget_usd)
    return row


@app.post("/admin/teams/{team_id}/keys", status_code=201, dependencies=[Depends(admin)])
async def create_key(team_id: int):
    key = await app.state.store.issue_key(team_id)
    if not key:
        raise HTTPException(404, "No such team")
    return {"api_key": key, "note": "Shown once. Only its hash is stored."}


@app.get("/admin/usage", dependencies=[Depends(admin)])
async def usage():
    return {"teams": await app.state.store.usage_by_team()}


@app.post("/admin/mock/{provider}", dependencies=[Depends(admin)])
async def set_mock(provider: str, f: MockFailure):
    """Demo switch: break or repair a mock provider while the gateway runs."""
    p = next((p for p in app.state.providers if p.name == provider and isinstance(p, MockProvider)), None)
    if not p:
        raise HTTPException(404, "No such mock provider")
    p.set_failure(f.mode, f.first_n)
    return {"provider": provider, "mode": f.mode, "first_n": f.first_n}


@app.get("/metrics")
async def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/healthz")
async def healthz():
    return {"status": "ok", "providers": [p.name for p in app.state.providers]}
