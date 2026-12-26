"""Stand-in for Slack or email: n8n posts {"text": ...} here and you read it at
http://localhost:8090. Slack incoming webhooks take the same body, so moving to
real Slack means changing one URL in the n8n Notify nodes. Messages are kept in
memory only."""
import html
import json
import re
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MESSAGES = deque(maxlen=200)

PAGE = """<!doctype html><meta charset=utf-8><meta http-equiv=refresh content=5>
<meta name=viewport content="width=device-width"><title>Demo inbox</title>
<style>body{{font:16px/1.5 system-ui;max-width:720px;margin:2rem auto;padding:0 1rem;color:#1c2430}}
article{{border:1px solid #d5dbe3;border-radius:8px;padding:.8rem 1rem;margin:.8rem 0;white-space:pre-wrap;
overflow-wrap:anywhere}}time{{color:#5b6675;font-size:.85rem;display:block}}</style>
<h1>Demo inbox</h1><p>Notifications sent by the n8n flows, newest first.</p>{items}"""


def render(m):
    text = html.escape(m["text"])
    text = re.sub(r"(https?://[^\s<]+)", r'<a href="\1">\1</a>', text)
    return f"<article><time>{m['time']}</time>{text}</article>"


class Handler(BaseHTTPRequestHandler):
    def reply(self, code, body, ctype):
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/messages":
            return self.reply(200, json.dumps(list(MESSAGES)), "application/json")
        items = "".join(render(m) for m in reversed(MESSAGES)) or "<p>Nothing yet.</p>"
        self.reply(200, PAGE.format(items=items), "text/html; charset=utf-8")

    def do_POST(self):
        try:
            raw = self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 65536))
            text = str(json.loads(raw)["text"])
        except (ValueError, KeyError, TypeError):
            return self.reply(400, '{"error":"expected {\\"text\\": ...}"}', "application/json")
        MESSAGES.append({"time": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()), "text": text})
        self.reply(200, '{"ok":true}', "application/json")

    def log_message(self, *args):
        pass


ThreadingHTTPServer(("", 8090), Handler).serve_forever()
