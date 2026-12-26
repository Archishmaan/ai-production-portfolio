import os
from functools import lru_cache
from pathlib import Path

import yaml

CONFIG_PATH = Path(os.getenv("GATEWAY_CONFIG", Path(__file__).parent.parent / "config/gateway.yaml"))


@lru_cache
def load_config() -> dict:
    return yaml.safe_load(CONFIG_PATH.read_text())


def price(model_id: str, prompt_tokens: int, completion_tokens: int) -> float:
    p = load_config()["prices"][model_id]
    return (prompt_tokens * p["input"] + completion_tokens * p["output"]) / 1_000_000


def estimate_tokens(text: str) -> int:
    """About four characters per token. Only used before a call; billing uses provider counts."""
    return max(1, len(text) // 4 + 1)
