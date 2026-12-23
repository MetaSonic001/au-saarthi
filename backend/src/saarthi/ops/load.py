"""How busy this machine is, without extra packages: CPU share, memory in use and event-loop delay.

A crawl shares the server with customers, so it asks here between steps and waits when the machine is busy.
"""

from __future__ import annotations

import asyncio
import sys
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class Load:
    cpu_pct: float | None  # None where the platform gives no figure
    memory_pct: float | None
    loop_lag_ms: float


def _cpu_times() -> tuple[float, float] | None:
    """(busy, total) since boot, in any unit."""
    if sys.platform.startswith("linux"):
        try:
            with open("/proc/stat", encoding="ascii") as f:
                v = [float(x) for x in f.readline().split()[1:9]]
        except (OSError, ValueError):
            return None
        return sum(v) - v[3] - v[4], sum(v)
    if sys.platform == "win32":
        import ctypes

        idle, kernel, user = (ctypes.c_ulonglong() for _ in range(3))
        if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return None
        total = float(kernel.value + user.value)  # kernel time includes idle time
        return total - idle.value, total
    return None


def memory_pct() -> float | None:
    if sys.platform.startswith("linux"):
        try:
            with open("/proc/meminfo", encoding="ascii") as f:
                kb = {line.split(":")[0]: float(line.split()[1]) for line in f}
            return round(100 * (1 - kb["MemAvailable"] / kb["MemTotal"]), 1)
        except (OSError, ValueError, KeyError, IndexError):
            return None
    if sys.platform == "win32":
        import ctypes

        class _Mem(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), *[(n, ctypes.c_ulonglong) for n in "abcdefg"]]

        m = _Mem()
        m.length = ctypes.sizeof(_Mem)
        return float(m.load) if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)) else None
    return None


async def measure(seconds: float = 0.5) -> Load:
    """CPU over the next `seconds`, memory now, and how late this coroutine was woken (a blocked event loop)."""
    before, t0 = _cpu_times(), time.perf_counter()
    await asyncio.sleep(seconds)
    lag = max(0.0, time.perf_counter() - t0 - seconds) * 1000
    after = _cpu_times()
    cpu = None
    if before and after and after[1] > before[1]:
        cpu = round(100 * (after[0] - before[0]) / (after[1] - before[1]), 1)
    return Load(cpu, memory_pct(), round(lag, 1))
