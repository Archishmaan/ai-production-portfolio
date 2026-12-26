"""Token bucket per team. The refill and the take happen in one Lua script, so
concurrent requests (or several gateway replicas) cannot both take the last token."""
import math

from redis.asyncio import Redis

LUA = """
local cap = tonumber(ARGV[1])
local rate = cap / 60
local t = redis.call('TIME')
local now = tonumber(t[1]) + tonumber(t[2]) / 1e6
local b = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local tokens = tonumber(b[1]) or cap
local ts = tonumber(b[2]) or now
tokens = math.min(cap, tokens + (now - ts) * rate)
local wait = 0
if tokens >= 1 then tokens = tokens - 1 else wait = (1 - tokens) / rate end
redis.call('HSET', KEYS[1], 'tokens', tostring(tokens), 'ts', tostring(now))
redis.call('EXPIRE', KEYS[1], 120)
return tostring(wait)
"""


async def take(redis: Redis, team_id: int, rpm: int) -> int:
    """Returns 0 when allowed, else the whole seconds to wait."""
    return math.ceil(float(await redis.eval(LUA, 1, f"bucket:{team_id}", rpm)))
