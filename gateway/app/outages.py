"""One alert when a provider starts failing and one when it is stable again.

An alert per failed request would bury everything else in the inbox. The state is
in Redis and changes inside one script, so exactly one request (on any replica)
gets to send each alert.

An outage ends at the first success after `quiet` seconds without a failure. That
stops a provider that fails now and then from sending a stream of down/up pairs.
"""
from redis.asyncio import Redis

FAILED = """
local now = tonumber(redis.call('TIME')[1])
local n = redis.call('HINCRBY', KEYS[1], 'failures', 1)
redis.call('HSET', KEYS[1], 'last', now)
if n == 1 then
  redis.call('HSET', KEYS[1], 'start', now)
  redis.call('EXPIRE', KEYS[1], 86400) -- an outage longer than a day alerts again
end
return n
"""

SUCCEEDED = """
local o = redis.call('HMGET', KEYS[1], 'failures', 'start', 'last')
if not o[1] then return false end
if tonumber(redis.call('TIME')[1]) - tonumber(o[3]) < tonumber(ARGV[1]) then return false end
redis.call('DEL', KEYS[1])
return {tonumber(o[1]), tonumber(o[3]) - tonumber(o[2])}
"""


async def failed(redis: Redis, provider: str) -> bool:
    """True if this failure starts an outage."""
    return await redis.eval(FAILED, 1, f"outage:{provider}") == 1


async def succeeded(redis: Redis, provider: str, quiet: int) -> tuple[int, int] | None:
    """(failed calls, seconds from first to last failure) if this success ends an outage."""
    ended = await redis.eval(SUCCEEDED, 1, f"outage:{provider}", quiet)
    return tuple(ended) if ended else None
