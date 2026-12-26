#!/usr/bin/env python3
"""Send about 45 seconds of traffic and break the primary mock provider for the middle third.

No real provider is called: the script stops if one is configured.
"""
import json
import statistics
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE, RPS, PHASE_SECONDS = "http://localhost:8000", 7, 15
ENV = dict(line.split("=", 1) for line in (Path(__file__).parent.parent / ".env").read_text().splitlines()
           if "=" in line and not line.startswith("#"))
PHASES = [("healthy", "none"), ("primary down", "error_500"), ("recovered", "none")]
rows, lock = [], threading.Lock()


def post(path, body, headers):
    req = urllib.request.Request(BASE + path, json.dumps(body).encode(),
                                 {"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


def set_mock(mode):
    code, _ = post("/admin/mock/mock-primary", {"mode": mode}, {"X-Admin-Key": ENV["GATEWAY_ADMIN_KEY"]})
    assert code == 200, code


def one(phase, i):
    t = time.perf_counter()
    code, body = post("/v1/chat/completions",
                      {"model": "fast", "messages": [{"role": "user", "content": f"load test message {i}"}]},
                      {"Authorization": f"Bearer {ENV['DEMO_TEAM_KEY']}"})
    g = body.get("gateway", {})
    with lock:
        rows.append((phase, code, g.get("provider"), (time.perf_counter() - t) * 1000,
                     len(g.get("attempts", [])) > 1, g.get("estimated_cost", 0)))


with urllib.request.urlopen(BASE + "/healthz", timeout=10) as r:
    providers = json.load(r)["providers"]
if any(not p.startswith("mock-") for p in providers):
    raise SystemExit(f"Real providers are configured ({providers}); not sending load to them.")

try:
    with ThreadPoolExecutor(16) as pool:
        for phase, mode in PHASES:
            set_mock(mode)
            print(f"{phase}...", flush=True)
            start = time.perf_counter()
            jobs = []
            for i in range(RPS * PHASE_SECONDS):
                time.sleep(max(0, start + i / RPS - time.perf_counter()))
                jobs.append(pool.submit(one, phase, i))
            for j in jobs:
                j.result()
finally:
    set_mock("none")

print("\n| Phase | Requests | OK | Failed over | p50 ms | p95 ms | Est. cost |\n|---|---|---|---|---|---|---|")
for phase, _ in PHASES + [("total", "")]:
    r = [x for x in rows if phase in (x[0], "total")]
    ms = [x[3] for x in r]
    print(f"| {phase} | {len(r)} | {sum(x[1] == 200 for x in r)} | {sum(x[4] for x in r)} | "
          f"{statistics.median(ms):.0f} | {statistics.quantiles(ms, n=20)[18]:.0f} | ${sum(x[5] for x in r):.4f} |")
