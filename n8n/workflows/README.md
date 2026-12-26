# n8n flows

Five importable workflows, using only standard n8n nodes. Tested on n8n 3.7.6, the version pinned in
`docker-compose.yml`. n8n versions differ: if an import fails on yours, rebuild the flow from the node lists below.

## Import

**Automatic.** `make up` does this for you, and `make n8n-import` repeats it. The script creates the three
credentials from `.env`, imports the five files and publishes them. Then open <http://localhost:5678>. The first
visit asks you to create a local owner account.

**By hand, in the n8n UI.**

1. Create these credentials. Use the exact names, so the nodes are easy to match up.

   | Name | Type | Value |
   |---|---|---|
   | Gateway admin key | Header Auth | Name `X-Admin-Key`, value `GATEWAY_ADMIN_KEY` from `.env` |
   | Gateway demo team key | Header Auth | Name `Authorization`, value `Bearer ` followed by `DEMO_TEAM_KEY` |
   | Portfolio Postgres (ops) | Postgres | Host `postgres`, port 5432, database `ops`, user and password from `.env`, SSL off |

2. Create a workflow, open the menu at the top right, choose **Import from file** and pick a JSON file.
3. Open any node that shows a credential warning and select the matching credential.
4. Publish the workflow. Webhooks and schedules only run once it is published.

**Notifications.** Every Notify node posts `{"text": "..."}` to the demo inbox at <http://localhost:8090>. Slack
incoming webhooks accept the same body, so for Slack you only change the URL. For email or Telegram, swap the node.

## 1. gateway-budget-alerts

![gateway-budget-alerts](../../docs/images/n8n-gateway-budget-alerts.svg)

Cost control with a person in the loop, without n8n touching live traffic.

| Node | What it does |
|---|---|
| Gateway event (Webhook) | Receives `POST /webhook/gateway-events` from the gateway: `provider_down`, `provider_recovered`, `budget_80` or `budget_100` |
| Is it about a provider? (IF) | Picks the message format |
| Format provider alert / Format budget alert (Edit Fields) | Writes one readable line: the provider and its failed calls, or the team and its spend |
| Notify event (HTTP Request) | Sends it |
| Every hour (Schedule) | Starts the second branch |
| Get usage (HTTP Request) | `GET /admin/usage` with the admin key |
| Any team at 80%? (IF) | Stops here if every team is fine |
| Format hourly report, Notify hourly report | Lists the teams and their numbers |

## 2. rag-ingestion

![rag-ingestion](../../docs/images/n8n-rag-ingestion.svg)

| Node | What it does |
|---|---|
| Document received (Webhook) | `POST /webhook/rag-ingest` with `{"text", "source"}` or `{"url", "source"}` |
| Read webhook fields (Edit Fields) | Pulls out url, text and source |
| Run by hand, Sample document | Same path from the editor, with a sample text |
| Is it a URL? (IF) | URLs are downloaded first |
| Download document (HTTP Request) | Fetches plain text or Markdown |
| Ingest into RAG (HTTP Request) | `POST /ingest` |
| Log ingestion (Postgres) | Adds a row to `ingestion_log` |
| Format success / Format failure, Notify result | Reports the chunk count, or the reason it failed |

The webhook downloads any URL it is given, so do not expose it outside your machine without an allow-list.

## 3. rag-eval-watch

![rag-eval-watch](../../docs/images/n8n-rag-eval-watch.svg)

| Node | What it does |
|---|---|
| Every day at 06:00 (Schedule) | Starts the check (UTC) |
| Run evals (HTTP Request) | `POST /evals/run` |
| Save run, read previous (Postgres) | Inserts this run into `eval_history` and returns the previous hit-rate |
| Dropped over 5 points? (IF) | The golden set has 18 answerable questions, so one lost question is about 5.6 points and does alert |
| Format drop, Notify | Sends the before and after numbers |
| Format eval failure | Reports a run that did not complete, so silence never hides a broken check |

## 4. agent-approval

![agent-approval](../../docs/images/n8n-agent-approval.svg)

The human approval gate.

| Node | What it does |
|---|---|
| Approval requested (Webhook) | The agents service posts the run id, step, reason and a single-use approval token |
| Write approval message (Edit Fields) | Summary plus an approve link and a reject link, built from this execution's resume URL |
| Ask for a decision (HTTP Request) | Sends the message |
| Wait for a click (Wait) | Pauses for up to 24 hours. No click counts as a rejection |
| Approved? (IF) | Only `decision=approve` approves. Anything else rejects |
| Approve run / Reject run (HTTP Request) | `POST /runs/{id}/approve` or `/reject`, with the token |
| Let the run finish (Wait), Get final status | Gives the agent three seconds, then reads the result |
| Format final status / Format failed decision, Send final status | Reports how it ended |

Anyone holding the link can decide, and some mail and chat apps open links to preview them. For real use, send
people to a page with a confirm button and a sign-in.

## 5. demo-chat

![demo-chat](../../docs/images/n8n-demo-chat.svg)

**A demo client only, not how production traffic should flow.** Real clients call the gateway directly. n8n in the
request path would add latency and one more thing that can fail.

| Node | What it does |
|---|---|
| Chat message (Webhook) | `POST /webhook/demo-chat` with `{"message": "..."}` |
| Call the gateway (HTTP Request) | `POST /v1/chat/completions` with the demo team key |
| Reply / Reply with error (Respond to Webhook) | The answer with provider, latency and cost, or a 502 |

After editing a workflow in n8n, export it over its JSON file and run `python3 scripts/render_flows.py` to redraw
the pictures.
