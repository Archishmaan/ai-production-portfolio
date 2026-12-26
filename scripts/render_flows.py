#!/usr/bin/env python3
"""Draw every n8n workflow JSON as SVG (docs/images/n8n-*.svg) and rebuild docs/flow.html.

Run after changing a workflow, so the pictures always match the importable files.
"""
import json
import textwrap
from html import escape
from pathlib import Path

ROOT = Path(__file__).parent.parent
W, H = 164, 58
KIND = {  # type: (label, colour)
    "webhook": ("Webhook", "#7a3fa0"), "scheduleTrigger": ("Schedule", "#7a3fa0"),
    "manualTrigger": ("Manual trigger", "#7a3fa0"), "httpRequest": ("HTTP Request", "#1f5fbf"),
    "if": ("IF", "#a35a00"), "set": ("Edit Fields", "#4a5a6a"), "postgres": ("Postgres", "#2c6e8f"),
    "wait": ("Wait", "#b0303a"), "respondToWebhook": ("Respond to Webhook", "#7a3fa0")}
FONT = 'font-family="system-ui,-apple-system,Segoe UI,sans-serif"'


def flow_svg(wf: dict) -> str:
    nodes = {n["name"]: n for n in wf["nodes"]}
    xs = [n["position"][0] for n in nodes.values()]
    ys = [n["position"][1] for n in nodes.values()]
    ox, oy = 20 - min(xs), 20 - min(ys)
    w, h = max(xs) + ox + W + 20, max(ys) + oy + H + 20
    mark = f"a-{wf['name']}"
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" '
           f'style="min-width:{round(w * 0.8)}px" '
           f'aria-label="n8n workflow {wf["name"]}" {FONT}>',
           f'<defs><marker id="{mark}" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" '
           'orient="auto"><path d="M0 0L8 4L0 8z" fill="#6b7785"/></marker></defs>',
           f'<rect width="{w}" height="{h}" rx="10" fill="#f6f8fa"/>']
    labels = []
    for src, c in wf["connections"].items():
        a = nodes[src]
        kind = a["type"].split(".")[1]
        two = kind == "if" or a.get("onError") == "continueErrorOutput"
        names = ("true", "false") if kind == "if" else ("ok", "error")
        for i, targets in enumerate(c["main"]):
            for t in targets:
                b = nodes[t["node"]]
                x1, y1 = a["position"][0] + ox + W, a["position"][1] + oy + (H * (0.3 + 0.4 * i) if two else H / 2)
                x2, y2 = b["position"][0] + ox, b["position"][1] + oy + H / 2
                m = max(24, (x2 - x1) / 2)
                bad = two and i == 1 and kind != "if"
                out.append(f'<path d="M{x1} {y1:.0f}C{x1 + m:.0f} {y1:.0f} {x2 - m:.0f} {y2:.0f} {x2 - 2} {y2:.0f}" '
                           f'fill="none" stroke="{"#b0303a" if bad else "#6b7785"}" stroke-width="1.6"'
                           f'{" stroke-dasharray=\"5 4\"" if bad else ""} marker-end="url(#{mark})"/>')
                if two:
                    labels.append(f'<text x="{x1 + 5}" y="{y1 + (-5 if i == 0 else 13):.0f}" font-size="11" '
                                  f'fill="#46505c">{names[i]}</text>')
    for n in nodes.values():
        label, colour = KIND[n["type"].split(".")[1]]
        x, y = n["position"][0] + ox, n["position"][1] + oy
        lines = textwrap.wrap(n["name"], 22)
        out.append(f'<rect x="{x}" y="{y}" width="{W}" height="{H}" rx="7" fill="#fff" stroke="#c3cbd5"/>'
                   f'<rect x="{x}" y="{y + 8}" width="4" height="{H - 16}" rx="2" fill="{colour}"/>'
                   f'<text x="{x + 13}" y="{y + 17}" font-size="10.5" fill="{colour}" font-weight="600">{label}</text>')
        out += [f'<text x="{x + 13}" y="{y + 33 + 14 * i}" font-size="12.5" fill="#1c2430">{escape(s)}</text>'
                for i, s in enumerate(lines)]
    return "\n".join(out + labels + ["</svg>"])


STATUS = {"built": "#1f5fbf", "mocked": "#a35a00", "planned": "#6b7785"}


def box(x, y, w, h, title, sub="", status="built", size=15):
    dash = ' stroke-dasharray="5 4"' if status == "planned" else ""
    s = (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="#fff" stroke="{STATUS[status]}" '
         f'stroke-width="1.6"{dash}/><text x="{x + 12}" y="{y + 23}" font-size="{size}" font-weight="600" '
         f'fill="#1c2430">{escape(title)}</text>')
    for i, line in enumerate(sub.split("\n") if sub else []):
        s += f'<text x="{x + 12}" y="{y + 42 + 17 * i}" font-size="12.5" fill="#46505c">{escape(line)}</text>'
    return s


def system_svg() -> str:
    def path(d, dashed=False, both=False):
        return (f'<path d="{d}" fill="none" stroke="{"#7a3fa0" if dashed else "#46505c"}" stroke-width="1.7"'
                f'{" stroke-dasharray=\"6 5\"" if dashed else ""} marker-end="url(#{"loop" if dashed else "flow"})"'
                f'{" marker-start=\"url(#loop)\"" if both else ""}/>')

    def note(x, y, t, anchor="start"):
        return f'<text x="{x}" y="{y}" font-size="12" fill="#46505c" text-anchor="{anchor}">{escape(t)}</text>'

    s = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1240 930" role="img" aria-labelledby="sys-title" {FONT}>',
         '<title id="sys-title">Clients, RAG and agents call the gateway, which calls the providers. '
         'n8n connects at the edges.</title><defs>']
    for i, c in (("flow", "#46505c"), ("loop", "#7a3fa0")):
        s.append(f'<marker id="{i}" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" '
                 f'orient="auto-start-reverse"><path d="M0 0L8 4L0 8z" fill="{c}"/></marker>')
    s.append("</defs>")
    s += [path("M220 130H398"), note(236, 122, "chat completions"),
          path("M800 130H958"), note(815, 122, "one retry on failure"),
          path("M470 330V232"), path("M740 330V232"), note(480, 300, "LLM calls"), note(750, 300, "LLM calls"),
          path("M640 385H582"),
          path("M610 230V518"), path("M470 440V518"), path("M740 440V518"),
          path("M400 212H110V328"), note(120, 300, "token buckets"),
          path("M800 205H900V360H958"), note(908, 322, "metrics"), path("M1070 360H1088"),
          path("M400 170H245V698", True), note(238, 480, "alerts", "end"),
          path("M310 698V395H358"), path("M540 698V625H335V425H358", True, True), note(345, 617, "scheduled evals"),
          path("M880 410H930V698", True, True), note(940, 520, "asks a person, then"), note(940, 537, "approves or rejects"),
          path("M1200 735H1222V275H780V232")]
    s += [box(40, 85, 180, 90, "Clients", "curl, demo script,\nload script"),
          box(400, 60, 400, 170, "LLM gateway", "FastAPI. Every model call goes through here.")]
    for i, t in enumerate(("Team API keys", "Monthly budgets", "Rate limits", "Failover")):
        x, y = 414 + 188 * (i % 2), 118 + 48 * (i // 2)
        s.append(f'<rect x="{x}" y="{y}" width="178" height="38" rx="6" fill="#eaf1fb"/>'
                 f'<text x="{x + 89}" y="{y + 24}" font-size="13.5" text-anchor="middle" fill="#1c2430">{t}</text>')
    for i, (t, st) in enumerate((("Mock provider, primary", "mocked"), ("Mock provider, secondary", "mocked"),
                                 ("OpenAI adapter (not run live)", "built"),
                                 ("Anthropic adapter (not run live)", "built"))):
        s.append(box(960, 48 + 47 * i, 240, 38, t, status=st, size=13.5))
    s += [box(360, 330, 220, 110, "RAG service", "vector + keyword search,\nrank fusion, reranking,\ncited answers, evals"),
          box(640, 330, 240, 110, "Agents service", "LangGraph: plan, research,\nreview, execute (mock tools)"),
          '<rect x="652" y="400" width="216" height="30" rx="15" fill="#b0303a"/>'
          '<text x="760" y="420" font-size="13.5" font-weight="700" fill="#fff" text-anchor="middle">'
          'Human approval gate</text>',
          box(40, 330, 140, 60, "Redis", "rate limiting"),
          box(960, 330, 110, 60, "Prometheus", size=14), box(1090, 330, 110, 60, "Grafana", size=14),
          box(360, 520, 520, 62, "Postgres + pgvector",
              "teams and usage, chunks and vectors, paused agent runs"),
          '<rect x="40" y="660" width="1160" height="150" rx="10" fill="#f5eefa" stroke="#7a3fa0"/>']
    for i, (t, sub) in enumerate((("gateway-budget-alerts", "budget and failover events"),
                                  ("rag-ingestion", "documents in"), ("rag-eval-watch", "daily quality check"),
                                  ("agent-approval", "person clicks a link"),
                                  ("demo-chat", "demo client only"))):
        s.append(box(60 + 228 * i, 700, 212, 58, t, sub, size=14))
    s += ['<text x="1190" y="684" font-size="15" font-weight="700" fill="#7a3fa0" text-anchor="end">n8n, around the edges</text>',
          note(60, 792, "Every flow except demo-chat notifies the demo inbox, a local stand-in for Slack or email (mocked).")]
    for i, t in enumerate(("Streaming", "Semantic caching", "Per-task model routing", "Audit log retention", "Service sign-in")):
        s.append(box(40 + 236 * i, 850, 216, 40, t, status="planned", size=14))
    return "\n".join(s + ["</svg>"])


PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AI production portfolio: system flow</title>
<style>
body{{margin:0;background:#fff;color:#1c2430;font:16px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif}}
main{{max-width:1240px;margin:0 auto;padding:32px 20px 48px}}
h1{{font-size:28px;line-height:1.2;margin:0 0 6px}} h2{{font-size:20px;margin:44px 0 4px}} h3{{font-size:16px;margin:28px 0 4px}}
p{{max-width:70ch;margin:0 0 12px}}
.scroll{{overflow-x:auto}} .system svg{{display:block;width:100%;min-width:900px;height:auto}}
.flow svg{{display:block;max-width:100%;height:auto}}
ul.legend{{list-style:none;display:flex;flex-wrap:wrap;gap:6px 22px;padding:0;margin:14px 0 18px;font-size:14px}}
.legend i{{display:inline-block;width:22px;height:12px;margin-right:7px;vertical-align:-1px;border:2px solid;border-radius:3px;box-sizing:border-box}}
.legend i.line{{height:0;border-width:2px 0 0;border-radius:0;vertical-align:4px}}
footer{{margin-top:44px;padding-top:16px;border-top:1px solid #d5dbe3;font-size:14px;color:#46505c}}
</style></head><body><main>
<h1>AI production portfolio</h1>
<p>Three services share one LLM gateway. n8n handles alerts, ingestion, scheduled checks and approvals.</p>
<ul class="legend">
<li><i style="color:#1f5fbf"></i>Built</li><li><i style="color:#a35a00"></i>Mocked</li>
<li><i style="color:#6b7785;border-style:dashed"></i>Planned</li>
<li><i class="line" style="color:#46505c"></i>Data flow</li>
<li><i class="line" style="color:#7a3fa0;border-style:dashed"></i>Alert, eval and approval loops</li></ul>
<div class="scroll system">{system}</div>
<h2>The five n8n flows</h2>
<p>Drawn from the importable JSON files in <code>n8n/workflows/</code>.</p>
{flows}
<footer>What this system does not do: it holds no real customer data, it uses mock providers by default, its
agent tools only report what they would do, and n8n is not in the request path. It has been run locally, not in production.</footer>
</main></body></html>
"""

if __name__ == "__main__":
    flows = []
    for f in sorted((ROOT / "n8n/workflows").glob("*.json")):
        wf = json.loads(f.read_text())
        names = {n["name"] for n in wf["nodes"]}
        ends = set(wf["connections"]) | {t["node"] for c in wf["connections"].values() for o in c["main"] for t in o}
        assert ends == names, f"{f.name}: unconnected or unknown nodes {ends ^ names}"
        svg = flow_svg(wf)
        (ROOT / f"docs/images/n8n-{wf['name']}.svg").write_text(svg)
        flows.append(f'<h3>{wf["name"]}</h3><div class="scroll flow">{svg}</div>')
        print(f"{wf['name']}: {len(names)} nodes")
    (ROOT / "docs/flow.html").write_text(PAGE.format(system=system_svg(), flows="\n".join(flows)))
