#!/usr/bin/env python3
"""Three scripted requests: auto-approved, paused for a person, rejected by policy.

  python3 scripts/agent_scenarios.py            leave the second run paused for you to approve
  python3 scripts/agent_scenarios.py --approve  approve it with the admin key from .env
"""
import json
import sys
import time
import urllib.request
from pathlib import Path

BASE = "http://localhost:8002"
ENV = dict(line.split("=", 1) for line in (Path(__file__).parent.parent / ".env").read_text().splitlines()
           if "=" in line and not line.startswith("#"))


def call(path, body=None, headers=None):
    req = urllib.request.Request(BASE + path, json.dumps(body).encode() if body is not None else None,
                                 {"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def settle(run_id):
    for _ in range(150):
        run = call(f"/runs/{run_id}")
        if run["status"] != "running":
            return run
        time.sleep(0.2)
    raise SystemExit(f"run {run_id} did not finish")


def show(run):
    print(f"  status: {run['status']}")
    for d in run["decisions"]:
        print(f"    {d['agent']:<10} {d['decision']}: {d['reason']}")


for name, text in [("Auto-approved", "Summarise last week's incidents"),
                   ("Needs a person", "Give the data team read access to the prod analytics DB"),
                   ("Rejected by policy", "Rotate the API keys for service billing-sync")]:
    print(f"\n{name}: {text}")
    run_id = call("/runs", {"request": text})["run_id"]
    run = settle(run_id)
    show(run)
    if run["status"] == "awaiting_approval":
        if "--approve" in sys.argv:
            call(f"/runs/{run_id}/approve", {"by": "demo script"}, {"X-Admin-Key": ENV["AGENTS_ADMIN_KEY"]})
            print("  approved, resuming")
            show(settle(run_id))
        else:
            print("  waiting for you: open http://localhost:8090 and use the approve or reject link")
