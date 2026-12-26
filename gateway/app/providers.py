import asyncio
import json
import re
from dataclasses import dataclass

import httpx

from .config import estimate_tokens


@dataclass
class Completion:
    text: str
    prompt_tokens: int
    completion_tokens: int
    finish_reason: str = "stop"


class ProviderError(Exception):
    """retryable: timeout, 5xx or 429, where another provider may succeed."""

    def __init__(self, reason: str, retryable: bool = True):
        super().__init__(reason)
        self.reason, self.retryable = reason, retryable


class HTTPProvider:
    def __init__(self, name: str, api_key: str, client: httpx.AsyncClient):
        self.name, self.api_key, self.client = name, api_key, client

    async def _post(self, url: str, headers: dict, body: dict, timeout: float) -> dict:
        try:
            r = await self.client.post(url, headers=headers, json=body, timeout=timeout)
        except httpx.TimeoutException:
            raise ProviderError("timeout")
        except httpx.HTTPError as e:
            raise ProviderError(f"connection_error:{type(e).__name__}")
        if r.status_code == 429 or r.status_code >= 500:
            raise ProviderError(f"http_{r.status_code}")
        if r.status_code >= 400:
            # A bad request or bad key fails the same way everywhere: do not retry.
            raise ProviderError(f"http_{r.status_code}", retryable=False)
        return r.json()


class OpenAIProvider(HTTPProvider):
    async def complete(self, model, messages, temperature, max_tokens, timeout) -> Completion:
        # Temperature is not forwarded: current small models are reasoning models
        # and their docs do not list it as supported.
        d = await self._post("https://api.openai.com/v1/chat/completions",
                             {"Authorization": f"Bearer {self.api_key}"},
                             {"model": model, "messages": messages, "max_completion_tokens": max_tokens,
                              "reasoning_effort": "none"}, timeout)
        c = d["choices"][0]
        return Completion(c["message"].get("content") or "", d["usage"]["prompt_tokens"],
                          d["usage"]["completion_tokens"], c.get("finish_reason") or "stop")


class AnthropicProvider(HTTPProvider):
    async def complete(self, model, messages, temperature, max_tokens, timeout) -> Completion:
        # Claude Haiku 5.5 docs say to omit temperature. Thinking counts towards
        # max_tokens, so it is off for these short calls.
        body = {"model": model, "max_tokens": max_tokens, "thinking": {"type": "disabled"},
                "messages": [m for m in messages if m["role"] != "system"]}
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        if system:
            body["system"] = system
        d = await self._post("https://api.anthropic.com/v1/messages",
                             {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"}, body, timeout)
        text = "".join(b["text"] for b in d["content"] if b["type"] == "text")
        reasons = {"max_tokens": "length", "refusal": "content_filter"}
        return Completion(text, d["usage"]["input_tokens"], d["usage"]["output_tokens"],
                          reasons.get(d.get("stop_reason"), "stop"))


FAIL_MODES = {"none", "fail_first_n", "timeout", "error_500", "rate_limit"}


class MockProvider:
    """Deterministic, free, and breakable on demand.

    It is rule-based, not a language model. The rag and agents services tag
    their system prompts with TASK:<name>, and the mock answers those tasks
    with simple rules so the full pipelines run without an API key.
    """

    def __init__(self, name: str, latency_ms: int = 0, fail_mode: str = "none", fail_first_n: int = 0):
        self.name, self.latency_ms = name, latency_ms
        self.set_failure(fail_mode, fail_first_n)

    def set_failure(self, mode: str, first_n: int = 0):
        if mode not in FAIL_MODES:
            raise ValueError(f"unknown fail mode {mode}")
        self.fail_mode, self.remaining_failures = mode, first_n

    async def complete(self, model, messages, temperature, max_tokens, timeout) -> Completion:
        if self.fail_mode == "timeout":
            await asyncio.sleep(min(timeout, 0.2))  # simulated: do not hold the demo for the real timeout
            raise ProviderError("timeout")
        await asyncio.sleep(self.latency_ms / 1000)
        if self.fail_mode == "error_500":
            raise ProviderError("http_500")
        if self.fail_mode == "rate_limit":
            raise ProviderError("http_429")
        if self.fail_mode == "fail_first_n" and self.remaining_failures > 0:
            self.remaining_failures -= 1
            raise ProviderError("http_500")

        text = mock_reply(messages)
        limit = max_tokens * 4
        return Completion(text[:limit], estimate_tokens("".join(m["content"] for m in messages)),
                          estimate_tokens(text[:limit]), "length" if len(text) > limit else "stop")


STOP = set("a an and are as at be by can do does for from how i if in is it me my of on or our s should "
           "that the their this to we what when where which who why will with you your".split())


def words(text: str) -> set[str]:
    return {w[:6] for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP}


def mock_reply(messages: list[dict]) -> str:
    system = " ".join(m["content"] for m in messages if m["role"] == "system")
    user = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
    if "TASK:grounded_answer" in system:
        return _mock_answer(user)
    if "TASK:plan" in system:
        return _mock_plan(user)
    if "TASK:summarise" in system:
        lines = [ln.strip("- ").strip() for ln in user.splitlines() if ln.strip()]
        return "Summary: " + " ".join(lines[1:4])[:600]
    return f"[mock reply] You said: {user[:200]}"


def _mock_answer(user: str) -> str:
    """Extractive: copy the two source sentences sharing most words with the question."""
    question = user.split("QUESTION:")[-1]
    q, scored = words(question), []
    for num, body in re.findall(r"^\[(\d+)\] (.*?)(?=^\[\d+\] |^QUESTION:)", user, re.S | re.M):
        for pos, s in enumerate(re.split(r"(?<=[.!?])\s+|\n+", body)):
            s = s.strip("#-* ").strip()
            if s.endswith((".", "!")) and (n := len(q & words(s))):
                scored.append((-n, int(num), pos, s))
    if not scored:
        return "NOT_SUPPORTED"
    return " ".join(f"{s} [{num}]" for _, num, _, s in sorted(scored)[:2])


def _mock_plan(user: str) -> str:
    request = user.split("REQUEST:")[-1].strip()
    low = request.lower()
    steps = []
    if "rotate" in low:
        svc = re.search(r"service[s]? ([\w-]+)", low)
        ticket = re.search(r"\bops-\d+\b", low)
        steps = [{"tool": "rotate_api_keys", "args": {
            "service": svc.group(1) if svc else "unknown",
            "ticket": ticket.group(0).upper() if ticket else None},
            "why": "The request asks for new API keys."}]
    elif "access" in low:
        env = "prod" if re.search(r"\bprod(uction)?\b", low) else "staging"
        level = "admin" if "admin" in low else "write" if "write" in low else "read"
        who = re.search(r"give (?:the )?([\w -]+?) (?:read|write|admin|access)", low)
        steps = [
            {"tool": "create_ticket", "args": {"title": request[:120]}, "why": "Access changes need a record."},
            {"tool": "draft_access_change", "args": {
                "principal": who.group(1) if who else "unknown", "level": level, "environment": env},
             "why": "The request asks for access."}]
    else:
        steps = [{"tool": "send_summary", "args": {"topic": request[:120], "audience": "requester"},
                  "why": "The request asks for information."}]
    return json.dumps({"steps": steps})
