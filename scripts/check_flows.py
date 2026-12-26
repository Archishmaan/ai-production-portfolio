#!/usr/bin/env python3
"""End-to-end check of the n8n flows against the running stack (`make check-flows`).

Triggers each webhook flow for real and reads the result from the demo inbox.
The scheduled branches are not covered: run those from the n8n editor.
"""
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ENV = dict(line.split("=", 1) for line in (Path(__file__).parent.parent / ".env").read_text().splitlines()
           if "=" in line and not line.startswith("#"))
GATEWAY, AGENTS, INBOX, N8N = ("http://localhost:" + p for p in ("8000", "8002", "8090", "5678/webhook"))
ADMIN = {"X-Admin-Key": ENV["GATEWAY_ADMIN_KEY"]}
failed = []


def call(url, body=None, headers=None):
    req = urllib.request.Request(url, json.dumps(body).encode() if body is not None else None,
                                 {"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw, code = r.read(), r.status
    except urllib.error.HTTPError as e:
        raw, code = e.read(), e.code
    try:
        return code, json.loads(raw)
    except ValueError:
        return code, raw.decode()


def expect(name, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""), flush=True)
    if not ok:
        failed.append(name)


def inbox(*needles, since=0, seconds=20):
    """Wait for a message containing every needle; the inbox keeps the last 200."""
    for _ in range(seconds * 4):
        for m in call(INBOX + "/messages")[1][since:]:
            if all(n in m["text"] for n in needles):
                return m["text"]
        time.sleep(0.25)
    return None


def seen():
    return len(call(INBOX + "/messages")[1])


def chat(key, text="hello", **kw):
    return call(GATEWAY + "/v1/chat/completions",
                {"model": "fast", "messages": [{"role": "user", "content": text}], **kw},
                {"Authorization": f"Bearer {key}"})


# 5. demo-chat
code, body = call(N8N + "/demo-chat", {"message": "hi from n8n"})
expect("demo-chat answers", code == 200 and "hi from n8n" in body.get("answer", ""), json.dumps(body)[:160])

# 1. gateway-budget-alerts: one alert when a provider goes down, one when it recovers
chat(ENV["DEMO_TEAM_KEY"])  # closes an outage left open by an earlier run
time.sleep(1)
n = seen()
call(GATEWAY + "/admin/mock/mock-primary", {"mode": "fail_first_n", "first_n": 3}, ADMIN)
code, body = chat(ENV["DEMO_TEAM_KEY"])
expect("gateway fails over", code == 200 and body["gateway"]["provider"] == "mock-secondary")
for _ in range(2):
    chat(ENV["DEMO_TEAM_KEY"])
expect("outage alert arrives", bool(inbox("Provider down: mock-primary", since=n)))
time.sleep(11)  # longer than outage_quiet_seconds
chat(ENV["DEMO_TEAM_KEY"])
expect("recovery alert counts the failures", bool(inbox("Provider recovered: mock-primary", "3 calls", since=n)))
downs = sum("Provider down" in m["text"] for m in call(INBOX + "/messages")[1][n:])
expect("three failures sent one outage alert", downs == 1, f"{downs} sent")

# 1. budget: a fresh team, so the check can be repeated within a month
_, team = call(GATEWAY + "/admin/teams", {"name": f"check-{int(time.time())}", "monthly_budget_usd": 0.01,
                                          "rpm_limit": 600}, ADMIN)
key = call(f"{GATEWAY}/admin/teams/{team['id']}/keys", {}, ADMIN)[1]["api_key"]
codes = []
while not codes or (codes[-1] == 200 and len(codes) < 60):
    codes.append(chat(key, "x" * 400, max_tokens=60)[0])
expect("budget cut-off returns 402", codes[-1] == 402, f"after {len(codes) - 1} calls")
expect("80% alert arrives", bool(inbox("Budget warning", team["name"], since=n)))
expect("cut-off alert arrives", bool(inbox("Budget cut-off", team["name"], since=n)))

# 2. rag-ingestion: text, then a URL that cannot be fetched
n = seen()
call(N8N + "/rag-ingest", {"text": "# Tea\nTea is served at four.", "source": "flow-check.md"})
expect("ingestion is reported", bool(inbox("Indexed 1 chunks from flow-check.md", since=n)))
call(N8N + "/rag-ingest", {"url": "http://inbox:1/missing.md"})
expect("ingestion failure is reported", bool(inbox("Could not index http://inbox:1/missing.md", since=n)))

# 4. agent-approval: approve one run, reject another
for decision, final in (("approve", "completed"), ("reject", "rejected_by_human")):
    n = seen()
    run = call(AGENTS + "/runs", {"request": "Give the data team read access to the prod analytics DB"})[1]["run_id"]
    msg = inbox("Approval needed", since=n) or ""
    link = next((w for w in msg.split() if w.endswith(f"decision={decision}")), None)
    expect(f"approval request arrives ({decision})", bool(link))
    if link:
        call(link)
        expect(f"{decision} link finishes the run", bool(inbox(run[:8], f"now {final}", since=n)))

print(f"\n{len(failed)} failed" if failed else "\nAll flow checks passed")
sys.exit(bool(failed))
