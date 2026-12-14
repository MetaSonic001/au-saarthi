"""Cache, session memory and rate limiting: in-process locally, Redis/Valkey (ElastiCache) in AWS."""

from __future__ import annotations

import json
import time
from typing import Any, Protocol

import structlog

log = structlog.get_logger(__name__)


class Cache(Protocol):
    async def get(self, key: str) -> Any | None: ...
    async def set(self, key: str, value: Any, ttl: int) -> None: ...
    async def delete(self, key: str) -> None: ...
    async def incr_window(self, key: str, window_s: int) -> int: ...
    async def ping(self) -> bool: ...


class MemoryCache:
    def __init__(self, max_items: int = 20_000) -> None:
        self._d: dict[str, tuple[float, Any]] = {}
        self.max_items = max_items

    def _evict(self) -> None:
        if len(self._d) <= self.max_items:
            return
        now = time.monotonic()
        for k in [k for k, (exp, _) in self._d.items() if exp < now]:
            self._d.pop(k, None)
        while len(self._d) > self.max_items:
            self._d.pop(next(iter(self._d)))

    async def get(self, key: str) -> Any | None:
        item = self._d.get(key)
        if not item:
            return None
        exp, val = item
        if exp < time.monotonic():
            self._d.pop(key, None)
            return None
        return val

    async def set(self, key: str, value: Any, ttl: int) -> None:
        self._d[key] = (time.monotonic() + ttl, value)
        self._evict()

    async def delete(self, key: str) -> None:
        self._d.pop(key, None)

    async def incr_window(self, key: str, window_s: int) -> int:
        bucket = f"{key}:{int(time.time() // window_s)}"
        cur = await self.get(bucket) or 0
        await self.set(bucket, cur + 1, window_s + 1)
        return int(cur + 1)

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
            log.warning("cache.get_failed", error=repr(exc))
            return await self._fallback.get(key)

    async def set(self, key: str, value: Any, ttl: int) -> None:
        try:
            await self._r.set(key, json.dumps(value, default=str), ex=ttl)
        except Exception as exc:
            log.warning("cache.set_failed", error=repr(exc))
            await self._fallback.set(key, value, ttl)

    async def delete(self, key: str) -> None:
        try:
            await self._r.delete(key)
        except Exception:
            await self._fallback.delete(key)

    async def incr_window(self, key: str, window_s: int) -> int:
        bucket = f"rl:{key}:{int(time.time() // window_s)}"
        try:
            pipe = self._r.pipeline()
            pipe.incr(bucket)
            pipe.expire(bucket, window_s + 1)
            n, _ = await pipe.execute()
            return int(n)
        except Exception:
            return await self._fallback.incr_window(key, window_s)

    async def ping(self) -> bool:
        try:
            return bool(await self._r.ping())
        except Exception:
            return False


def build_cache(url: str | None) -> Cache:
    return RedisCache(url) if url else MemoryCache()
