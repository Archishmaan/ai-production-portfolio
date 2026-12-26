-- Runs once, when the Postgres volume is first created.
CREATE DATABASE gateway;
CREATE DATABASE gateway_test;
CREATE DATABASE rag;
CREATE DATABASE rag_test;
CREATE DATABASE agents;
CREATE DATABASE agents_test;
CREATE DATABASE ops;

\connect rag
CREATE EXTENSION IF NOT EXISTS vector;
\connect rag_test
CREATE EXTENSION IF NOT EXISTS vector;

-- Tables written by the n8n flows.
\connect ops
CREATE TABLE ingestion_log (
  id bigserial PRIMARY KEY,
  source text NOT NULL,
  chunks int NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE eval_history (
  id bigserial PRIMARY KEY,
  hit_rate double precision NOT NULL,
  groundedness double precision NOT NULL,
  k int NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
