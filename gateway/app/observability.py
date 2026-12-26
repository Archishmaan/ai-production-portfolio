import json
import logging
import os
import sys
import time

from prometheus_client import Counter, Gauge, Histogram

REQUESTS = Counter("gateway_requests_total", "Requests", ["team", "provider", "status"])
LATENCY = Histogram("gateway_request_latency_seconds", "End-to-end latency", ["provider"],
                    buckets=(.01, .025, .05, .075, .1, .15, .2, .3, .5, 1, 2.5, 5, 10, 20))
TOKENS = Counter("gateway_tokens_total", "Tokens", ["team", "kind"])
COST = Counter("gateway_estimated_cost_usd_total", "Estimated cost in USD", ["team"])
FAILOVERS = Counter("gateway_failovers_total", "Failovers", ["from_provider", "to_provider"])
REMAINING = Gauge("gateway_budget_remaining_usd", "Budget left this month", ["team"])

logger = logging.getLogger("gateway")


class JSONFormatter(logging.Formatter):
    def format(self, record):
        out = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(record.created)),
               "level": record.levelname, "event": record.getMessage(), **getattr(record, "fields", {})}
        if record.exc_info:
            out["exception"] = self.formatException(record.exc_info)
        return json.dumps(out)


def log(event: str, level: int = logging.INFO, **fields):
    logger.log(level, event, extra={"fields": fields})


def setup():
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(JSONFormatter())
    logger.handlers, logger.propagate = [h], False
    logger.setLevel(logging.INFO)
    if os.getenv("OTEL_ENABLED", "false").lower() == "true":
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
        tp = TracerProvider(resource=Resource.create({"service.name": "llm-gateway"}))
        tp.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        trace.set_tracer_provider(tp)
