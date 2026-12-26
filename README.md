# AI production portfolio

Calling a model is the easy part. This repo builds what goes around it: cost limits, failover, retrieval you can
measure, and agents that stop and ask a person. It has three services (an **LLM gateway**, a **RAG service** and a
**multi-agent workflow**) and five **n8n** flows for alerts, ingestion, scheduled checks and approvals. It runs on
your machine with mock model providers, so the demo needs no API key and costs nothing.

```mermaid
flowchart LR
  clients[Clients] --> gw[LLM gateway<br/>keys, budgets, rate limits, failover]
  rag[RAG service<br/>hybrid search, citations, evals] --> gw
  agents[Agents service<br/>LangGraph, approval gate] --> gw
  agents --> rag
  gw --> prov[Providers<br/>2 mocks, OpenAI, Anthropic]
  gw -. budget and outage events .-> n8n[n8n flows]
  n8n -. documents, daily evals .-> rag
  agents -. approval request .-> n8n
  n8n -. approve or reject .-> agents
  n8n --> inbox[Demo inbox]
```

All three services store state in Postgres. The gateway also uses Redis for rate limits, and Prometheus and Grafana
for metrics. For the full picture, see [docs/flow.md](docs/flow.md), or download
[docs/flow.html](docs/flow.html) and open it in a browser.

## Run it

You need Docker with Compose, Python 3 and `make`. Allow about 6 GB of memory for Docker.

```bash
make up
```

This creates `.env` with random local keys, builds the images, starts everything and loads the n8n flows. The first
build downloads several GB of images and two small models.

| What | Where |
|---|---|
| Gateway API docs | <http://localhost:8000/docs> |
| RAG API docs | <http://localhost:8001/docs> |
| Agents API docs | <http://localhost:8002/docs> |
| Demo inbox (stand-in for Slack) | <http://localhost:8090> |
| n8n | <http://localhost:5678> (first visit: create a local owner account) |
| Grafana dashboard | <http://localhost:3000/d/llm-gateway> |

`make test` runs all tests, `make check-flows` tests the webhook flows end to end, `make down` stops the stack, and
`make clean` also deletes its data.

## Five-minute demo

Load the keys into your shell first:

```bash
set -a; . ./.env; set +a
```

**1. Failover.** Break the primary provider, then make a call. `gateway.attempts` in the reply shows the failure and
the retry, and an alert appears in the [inbox](http://localhost:8090). Make the call again after ten seconds and a second
message says the provider has recovered.

```bash
curl -s localhost:8000/admin/mock/mock-primary -H "X-Admin-Key: $GATEWAY_ADMIN_KEY" -H 'Content-Type: application/json' -d '{"mode":"fail_first_n","first_n":1}'
```

```bash
curl -s localhost:8000/v1/chat/completions -H "Authorization: Bearer $DEMO_TEAM_KEY" -H 'Content-Type: application/json' -d '{"model":"fast","messages":[{"role":"user","content":"hello"}]}'
```

**2. Budget cut-off.** This team has two cents a month. The status codes change from 200 to 402, and the inbox gets a
warning at 80% and another at the cut-off. It works once a month per database; `make clean` resets it.

```bash
for i in $(seq 40); do curl -s -o /dev/null -w '%{http_code} ' localhost:8000/v1/chat/completions -H "Authorization: Bearer $TINY_TEAM_KEY" -H 'Content-Type: application/json' -d "{\"model\":\"fast\",\"max_tokens\":120,\"messages\":[{\"role\":\"user\",\"content\":\"$(printf 'x%.0s' $(seq 1200))\"}]}"; done
```

**3. Cited answers.** The first question is covered by the documents. The second is not, and is refused. The mock model just copies the
two closest sentences, so the second sentence of an answer can be off-topic.

```bash
curl -s localhost:8001/query -H 'Content-Type: application/json' -d '{"question":"What does error KS-4012 mean?"}'
```

```bash
curl -s localhost:8001/query -H 'Content-Type: application/json' -d '{"question":"What is the parental leave policy?"}'
```

**4. Human approval.** Three requests: one runs, one pauses, one is refused by policy. Open the
[inbox](http://localhost:8090) and click approve. The run resumes and its final status arrives a few seconds later.

```bash
make scenarios
```

**5. Dashboard under load.** Open [Grafana](http://localhost:3000/d/llm-gateway), then start 45 seconds of traffic
with a provider outage in the middle.

```bash
make load
```

## How it works

### Gateway

A request passes five steps: find the team by its hashed key, take a token from its Redis bucket, reserve the
worst-case cost, call the provider, then replace the reservation with the real cost.

- **Reserve, then settle.** If the gateway only checked the money spent so far, many simultaneous requests would all
  pass and overspend together. Reserving first prevents that. A test fires 20 requests at once to prove it.
- **Failover.** A timeout, a 5xx or a 429 gets one retry on the next provider. Other 4xx errors do not, because a bad
  request fails everywhere.
- **Events.** Outage and budget alerts are posted to n8n in the background, so a dead webhook never slows a caller.
- **One alert per outage.** A failing provider sends one message when it goes down and one when it is stable again,
  with the number of failed calls. A provider that fails on and off does not send a stream of alerts.

### RAG

A question goes through vector search (meaning) and Postgres full-text search (exact words). Reciprocal rank fusion
merges the two lists, using ranks because their scores are on different scales. A cross-encoder then rereads the top
ten. `POST /search` returns the score from every stage.

An answer has to pass two checks. Weak search results are refused before the model is called, and an answer that
cites no real source is refused afterwards.

### Agents

A planner proposes steps, a researcher gathers context, a reviewer checks each step against
[policy.yaml](agents/config/policy.yaml), and an executor runs mock tools.

- **Policy is code, not a prompt.** The model can suggest a step but cannot approve one. If a request mentions
  production and the plan does not, a person decides.
- **Pausing is durable.** State is saved in Postgres after every step, so a run can wait and survive a restart.
- **Approvals are single use.** Each request carries a one-time token. A second click gets a 409.

### n8n

n8n handles events around the system, never the live request path. Each flow is explained node by node in
[n8n/workflows/README.md](n8n/workflows/README.md).

![The agent approval flow in n8n](docs/images/n8n-agent-approval.svg)

## Results

These come from runs on one laptop (Apple silicon, Docker given 4 CPUs and 6 GB). They are not production numbers.

**Demo run, 26 December 2026, mock providers.** The primary mock was down for the middle third.

| Phase | Requests | OK | Failed over | p50 ms | p95 ms | Est. cost |
|---|---|---|---|---|---|---|
| healthy | 105 | 105 | 0 | 53 | 59 | $0.0193 |
| primary down | 105 | 105 | 105 | 114 | 124 | $0.0193 |
| recovered | 105 | 105 | 0 | 53 | 56 | $0.0193 |
| total | 315 | 315 | 105 | 54 | 120 | $0.0578 |

Latency here is mostly the mocks' built-in delay of 40 and 60 ms.

![Grafana during the load run](docs/images/grafana.png)

**RAG evals, 26 December 2026.** 18 answerable and 4 unanswerable questions over 7 fictional documents.

| Retrieval stage | hit-rate@1 | hit-rate@3 | MRR |
|---|---|---|---|
| keyword | 72% | 78% | 0.74 |
| dense | 72% | 94% | 0.82 |
| hybrid | 78% | 83% | 0.82 |
| hybrid_rerank | 94% | 94% | 0.94 |

| Answer check | Result |
|---|---|
| Groundedness | 100% |
| Unanswerable questions refused | 100% |
| Answerable questions wrongly refused | 22% |

- Reranking matters most here. Fusion without it did worse than vector search alone at hit-rate@3.
- Refusals are too eager: 22% of answerable questions get no answer. The threshold was set on a separate
  [calibration set](rag/evals/calibration.json), not tuned on these questions.
- The golden set is small, and the same author wrote it and the documents.
- Groundedness is not evidence of answer quality yet. The mock model copies sentences from the sources, so it scores
  100% by design.

`make evals` reruns them and rewrites [rag/evals/results.md](rag/evals/results.md).

## Design decisions

| Decision | Why | Cost |
|---|---|---|
| n8n is not in the request path | It would add latency and another point of failure | Two places to look when following an event |
| Mock providers by default | Anyone can run it free, and failures can be triggered on demand | Says nothing about real model quality |
| Postgres for vectors, keywords and state | One database to run, and a document's chunks change in one transaction | A dedicated search engine would rank keywords better |
| Metrics written by hand, not Ragas | Ragas 0.4.4 installs cleanly, but its main metrics need a real model as judge | Groundedness is a simple word-overlap check |
| No model decides policy | Rules can be read, tested and reviewed | New kinds of request need new rules |

**What production would add:** streaming, semantic caching, routing by task, sign-in for the RAG and agents APIs,
named approvers, audit log retention, secret management and more than one replica.

## What is mocked

- **Models.** The two default providers are rule-based stand-ins, not language models. The OpenAI and Anthropic
  adapters are tested against fake HTTP responses and have never been called for real.
- **Agent tools.** Tickets, access changes and key rotation only report what they would do.
- **Notifications.** The inbox is a small local page in place of Slack or email.
- **Data.** Harborlight and its documents are fictional.

What is real: Postgres, Redis, the embedding and reranking models, LangGraph checkpoints, n8n, Prometheus and Grafana.

To use real models, set a spend cap with the provider, add `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` to `.env` and run
`make up`. They are tried before the mocks. Calls then cost money.

**Security limits.** Ports are open to your machine only. The RAG and agents APIs have no sign-in, apart from the
approval endpoints. Do not deploy this as it is.
