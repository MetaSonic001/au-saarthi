"""Cache, session memory and rate limiting: in-process locally, Redis/Valkey (ElastiCache) in AWS."""

from __future__ import annotations

import json
import time
from collections import OrderedDict
from typing import Any, Protocol

import structlog

from saarthi.ops import metrics as m

log = structlog.get_logger(__name__)

_LUA_INCR_TTL = """
local v = redis.call('INCR', KEYS[1])
if redis.call('TTL', KEYS[1]) < 0 then
    redis.call('EXPIRE', KEYS[1], ARGV[1])
end
return v
"""

_LUA_INCR_FLOAT = """
local v = redis.call('INCRBYFLOAT', KEYS[1], ARGV[1])
if redis.call('TTL', KEYS[1]) < 0 then
    redis.call('EXPIRE', KEYS[1], ARGV[2])
end
return v
"""


class Cache(Protocol):
    async def get(self, key: str) -> Any | None: ...
    async def set(self, key: str, value: Any, ttl: int) -> None: ...
    async def set_nx(self, key: str, value: Any, ttl: int) -> bool: ...
    async def delete(self, key: str) -> None: ...
    async def incr_window(self, key: str, window_s: int) -> int: ...
    async def incr_ttl(self, key: str, ttl_s: int) -> int: ...
    async def incr_float(self, key: str, amount: float, ttl_s: int) -> float: ...
    async def ping(self) -> bool: ...


class MemoryCache:
    def __init__(self, max_items: int = 20_000) -> None:
        self._d: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self.max_items = max_items
        self._last_sweep = 0.0

    def _evict(self) -> None:
        if len(self._d) <= self.max_items:
            return
        now = time.monotonic()
        if now - self._last_sweep >= 10.0:
            self._last_sweep = now
            for k in [k for k, (exp, _) in self._d.items() if exp < now]:
                self._d.pop(k, None)
        while len(self._d) > self.max_items:
            self._d.popitem(last=False)

    def _get_live(self, key: str) -> tuple[float, Any] | None:
        item = self._d.get(key)
        if not item:
            return None
        exp, val = item
        if exp < time.monotonic():
            self._d.pop(key, None)
            return None
        self._d.move_to_end(key)
        return exp, val

    async def get(self, key: str) -> Any | None:
        item = self._get_live(key)
        return item[1] if item is not None else None

    async def set(self, key: str, value: Any, ttl: int) -> None:
        self._d[key] = (time.monotonic() + ttl, value)
        self._d.move_to_end(key)
        self._evict()

    async def set_nx(self, key: str, value: Any, ttl: int) -> bool:
        if self._get_live(key) is not None:
            return False
        self._d[key] = (time.monotonic() + ttl, value)
        self._d.move_to_end(key)
        self._evict()
        return True

    async def delete(self, key: str) -> None:
        self._d.pop(key, None)

    async def incr_window(self, key: str, window_s: int) -> int:
        bucket = f"{key}:{int(time.time() // window_s)}"
        item = self._get_live(bucket)
        cur = int(item[1]) if item is not None else 0
        nxt = cur + 1
        self._d[bucket] = (time.monotonic() + window_s + 1, nxt)
        self._d.move_to_end(bucket)
        self._evict()
        return nxt

    async def incr_ttl(self, key: str, ttl_s: int) -> int:
        item = self._get_live(key)
        if item is None:
            exp, nxt = time.monotonic() + ttl_s, 1
        else:
            exp, nxt = item[0], int(item[1]) + 1
        self._d[key] = (exp, nxt)
        self._d.move_to_end(key)
        self._evict()
        return nxt

    async def incr_float(self, key: str, amount: float, ttl_s: int) -> float:
        item = self._get_live(key)
        if item is None:
            exp, nxt = time.monotonic() + ttl_s, round(float(amount), 6)
        else:
            exp, nxt = item[0], round(float(item[1]) + float(amount), 6)
        self._d[key] = (exp, nxt)
        self._d.move_to_end(key)
        self._evict()
        return nxt

    async def ping(self) -> bool:
        return True


class RedisCache:
    def __init__(self, url: str) -> None:
        import redis.asyncio as redis

        self._r = redis.from_url(url, decode_responses=True, socket_timeout=1.0, socket_connect_timeout=1.0)
        self._fallback = MemoryCache()

    async def get(self, key: str) -> Any | None:
        try:
            v = await self._r.get(key)
            return json.loads(v) if v is not None else None
        except Exception as exc:
            m.CACHE_ERRORS.labels("get").inc()
            log.warning("cache.get_failed", error=repr(exc))
            return await self._fallback.get(key)

    async def set(self, key: str, value: Any, ttl: int) -> None:
        try:
            await self._r.set(key, json.dumps(value, default=str), ex=ttl)
        except Exception as exc:
            m.CACHE_ERRORS.labels("set").inc()
            log.warning("cache.set_failed", error=repr(exc))
            await self._fallback.set(key, value, ttl)

    async def set_nx(self, key: str, value: Any, ttl: int) -> bool:
        try:
            return bool(await self._r.set(key, json.dumps(value, default=str), ex=ttl, nx=True))
        except Exception as exc:
            m.CACHE_ERRORS.labels("set_nx").inc()
            log.warning("cache.set_nx_failed", error=repr(exc))
            return await self._fallback.set_nx(key, value, ttl)

    async def delete(self, key: str) -> None:
        try:
            await self._r.delete(key)
        except Exception as exc:
            m.CACHE_ERRORS.labels("delete").inc()
            log.warning("cache.delete_failed", error=repr(exc))
            await self._fallback.delete(key)

    async def incr_window(self, key: str, window_s: int) -> int:
        bucket = f"rl:{key}:{int(time.time() // window_s)}"
        try:
            pipe = self._r.pipeline()
            pipe.incr(bucket)
            pipe.expire(bucket, window_s + 1)
            n, _ = await pipe.execute()
            return int(n)
        except Exception as exc:
            m.CACHE_ERRORS.labels("incr_window").inc()
            log.warning("cache.incr_window_failed", error=repr(exc))
            return await self._fallback.incr_window(key, window_s)

    async def incr_ttl(self, key: str, ttl_s: int) -> int:
        try:
            return int(await self._r.eval(_LUA_INCR_TTL, 1, key, ttl_s))
        except Exception as exc:
            m.CACHE_ERRORS.labels("incr_ttl").inc()
            log.warning("cache.incr_ttl_failed", error=repr(exc))
            return await self._fallback.incr_ttl(key, ttl_s)

    async def incr_float(self, key: str, amount: float, ttl_s: int) -> float:
        try:
            res = await self._r.eval(_LUA_INCR_FLOAT, 1, key, f"{float(amount):.6f}", ttl_s)
            return round(float(res), 6)
        except Exception as exc:
            m.CACHE_ERRORS.labels("incr_float").inc()
            log.warning("cache.incr_float_failed", error=repr(exc))
            return await self._fallback.incr_float(key, amount, ttl_s)

    async def ping(self) -> bool:
        try:
            return bool(await self._r.ping())
        except Exception:
            return False


def build_cache(url: str | None) -> Cache:
    return RedisCache(url) if url else MemoryCache()
