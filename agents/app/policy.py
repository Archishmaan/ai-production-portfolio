import re
from pathlib import Path

import yaml

RULES = yaml.safe_load((Path(__file__).parent.parent / "config/policy.yaml").read_text())["rules"]
SEVERITY = {"allow": 0, "approval": 1, "deny": 2}


def approved_ticket(step: dict, tickets: dict) -> bool:
    t = tickets.get(step["args"].get("ticket") or "")
    return bool(t and t["status"] == "approved" and t["service"] == step["args"]["service"])


def check(step: dict, request: str, tickets: dict) -> dict:
    """Decide one step: {effect, rule, reason}."""
    found = [r for r in RULES if r["tool"] == step["tool"]
             and all(step["args"].get(k) == v for k, v in r.get("when", {}).items())
             and not (r.get("unless") == "approved_ticket" and approved_ticket(step, tickets))]
    best = max(found, key=lambda r: SEVERITY[r["effect"]], default={
        "id": "default", "effect": "approval", "reason": "No rule covers this step, so a person decides."})
    # The plan comes from a model. If the request mentions production but the
    # plan says otherwise, do not take the plan's word for it.
    if (step["tool"] == "draft_access_change" and step["args"].get("environment") != "prod"
            and re.search(r"\bprod(uction)?\b", request, re.I) and best["effect"] == "allow"):
        best = {"id": "plan-mismatch", "effect": "approval",
                "reason": "The request mentions production but the plan does not."}
    return {"effect": best["effect"], "rule": best["id"], "reason": best["reason"]}
