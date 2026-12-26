# System flow

The same diagram as [flow.html](flow.html), in Mermaid.

```mermaid
flowchart LR
  clients[Clients] --> gw

  subgraph gw[LLM gateway]
    direction TB
    auth[Team API keys] --> rate[Rate limits] --> budget[Monthly budgets] --> fail[Failover]
  end

  gw --> m1[Mock provider, primary]:::mocked
  gw -. retry once .-> m2[Mock provider, secondary]:::mocked
  gw --> real[OpenAI and Anthropic adapters<br/>not run live]

  rag[RAG service] --> gw
  agents[Agents service] --> gw
  agents --> rag
  agents --- gate{{Human approval gate}}:::gate

  gw --> pg[(Postgres + pgvector)]
  rag --> pg
  agents --> pg
  gw --> redis[(Redis)]
  gw --> prom[Prometheus] --> graf[Grafana]

  subgraph n8n[n8n, around the edges]
    f1[gateway-budget-alerts]
    f2[rag-ingestion]
    f3[rag-eval-watch]
    f4[agent-approval]
    f5[demo-chat]
  end

  gw -. events .-> f1
  f2 --> rag
  f3 -. daily evals .-> rag
  gate -. ask .-> f4
  f4 -. approve or reject .-> gate
  f5 --> gw
  f1 & f2 & f3 & f4 --> inbox[Demo inbox]:::mocked

  planned[Planned: streaming, semantic caching,<br/>per-task routing, audit retention, service sign-in]:::planned

  classDef mocked fill:#fdf3e3,stroke:#a35a00,color:#1c2430
  classDef planned fill:#fff,stroke:#6b7785,color:#1c2430,stroke-dasharray:5 4
  classDef gate fill:#b0303a,stroke:#b0303a,color:#fff
```

What this system does not do: it holds no real customer data, it uses mock providers by default, its agent
tools only report what they would do, and n8n is not in the request path.
