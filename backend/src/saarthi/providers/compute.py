"""One small pool for the local models (question embedding, reranking, finding personal details).

Without it every question starts its own threads and each model asks for every core, so at a busy moment they slow each
other down and the web server stops answering. Here a fixed number of model calls run at once, each with a fixed number
of threads, and the rest wait their turn. Everything else (web, database, the language model) only waits on the network.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any


def split(cores: int, threads: int = 0) -> tuple[int, int]:
    """(calls at once, threads per call). Two threads a call: the sentence model gains little beyond that."""
    per = threads or min(2, cores)
    return max(1, cores // per), per


class Compute:
    def __init__(self, threads: int = 0, cores: int | None = None) -> None:
        self.workers, self.threads = split(cores or os.cpu_count() or 1, threads)
        self._pool = ThreadPoolExecutor(self.workers, thread_name_prefix="model")

    async def run(self, fn: Callable[..., Any], *args: Any) -> Any:
        return await asyncio.get_running_loop().run_in_executor(self._pool, fn, *args)

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)
