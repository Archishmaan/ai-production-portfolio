# Interview notes

## LLM gateway

**In 60 seconds.** Every model call goes through one proxy. Each team has its own key, monthly budget and rate limit.
If a provider times out or returns a 5xx or 429, the gateway retries once on the next one and records both attempts.
The part I would point to is the budget: I reserve the worst-case cost before the call and settle the real cost
after, so simultaneous requests cannot overspend together.

**Likely questions**

1. *Why not check the budget and then call?* Two requests can both pass the check before either is recorded. The
   reservation happens under a row lock on the team. The cost is that a request can be refused while others are in
   flight, even though they end up cheaper than reserved.
2. *Why a token bucket in a Redis script?* Reading and updating in separate commands lets two requests take the last
   token. The script runs as one step, and it works across replicas. A bucket also allows short bursts, which a
   fixed window handles badly at its edges.
3. *What if a provider is slow rather than down?* Today each call waits for a timeout, up to 20 seconds. The next step
   is a circuit breaker that skips a provider after repeated failures.

4. *How do you avoid alert floods?* My first version sent one alert per failover, and a 45-second load test put about
   105 near-identical messages in the inbox. Now one Redis record per provider tracks the outage, so there is one
   message at the start and one at the end. The end waits for ten quiet seconds, so a flapping provider stays quiet too.
   The limit: recovery is only noticed when a call succeeds, so with no traffic there is no recovery message.

**Failure modes.** Redis or Postgres down: requests fail, which protects the budget but costs availability. A
provider that charged for a call that timed out: the gateway does not see that cost. Crash mid-call: the reservation
expires after five minutes. All requests from one team queue on its row lock for a moment.

## RAG with hybrid search

**In 60 seconds.** Vector search finds meaning and keyword search finds exact terms such as error codes. I merge them by
rank, then a cross-encoder rereads the top ten. Answers must cite a source or they are refused. I measured each stage
on a golden set: reranking gave the largest gain, and fusion alone was worse than vector search at hit-rate@3.

**Likely questions**

1. *Why merge by rank?* Cosine similarity and full-text scores are on different scales. Ranks can be compared without
   tuning weights.
2. *Is that BM25?* No. Postgres `ts_rank_cd` does not weigh rare words more heavily, as BM25 does. It is good enough
   to show the idea, and a BM25 extension or a search engine would be the upgrade.
3. *How far do you trust the evals?* Retrieval numbers are real but come from 18 questions, so one question moves
   them by almost six points. Groundedness only proves the plumbing while the model is a mock. I would add real user
   questions and a judged sample first.

**Failure modes.** Refusing good questions (22% on the golden set). Text inside a document that tries to instruct the
model: the prompt marks sources as data, which reduces the risk but does not remove it. Changing the embedding model
means re-indexing everything. Stale documents: `updated_at` is stored but not used in ranking.

## Multi-agent workflow

**In 60 seconds.** A planner proposes steps, a researcher collects context, a reviewer checks each step against a policy
file, and an executor runs tools. Risky steps pause the run. The state is in Postgres, so it can wait through a
restart. n8n sends me approve and reject links and resumes the run when I click one.

**Likely questions**

1. *Can the model talk its way past the gate?* The gate is ordinary code over structured arguments, and unknown tools
   need approval. The weak point is a wrong argument, so a request that mentions production goes to a person even if
   the plan says staging. A request that avoids the word would still get through that check.
2. *What happens on a double click or a restart?* Approval is one conditional update, so only one click wins. After a
   restart, unfinished runs continue from the last checkpoint and unsent approval requests are sent again.
3. *Is each tool run exactly once?* No. A finished step is logged and not repeated, but a crash after acting and before
   logging would repeat it. Real tools would need an idempotency key.

**Failure modes.** Invalid plan: the run fails before any tool runs. n8n down: the run stays paused, and the request is
re-sent only when the service restarts. Anyone with the link can approve. Recovery assumes one replica.

## If asked about n8n

It suits triggers, schedules, waiting for a person and notifications. Budgets, failover and policy stay in code, where
I can test them. Putting n8n in the request path would add latency and a point of failure.

## An honest summary

"Built and load-tested locally with mock providers." No customers, no production traffic, no claimed savings.
