"""Give freed heap memory back to the OS on a schedule.

Long-running threaded Python on glibc keeps freed pages inside per-thread
malloc arenas, so the container's memory only ever climbs. malloc_trim(0)
returns the free pages. Harmless (and a no-op) where glibc is not present.
"""
import asyncio
import ctypes
import ctypes.util
import logging

log = logging.getLogger(__name__)

DEFAULT_INTERVAL_SECONDS = 300
_MIN, _MAX = 30, 3600


def clamp_interval(seconds) -> float:
    return max(_MIN, min(_MAX, seconds))


def _libc():
    try:
        lib = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6")
        return lib if lib is not None and hasattr(lib, "malloc_trim") else None
    except Exception:
        return None


def trim_now() -> bool:
    lib = _libc()
    if lib is None:
        return False
    lib.malloc_trim(0)
    return True


async def trim_loop(interval_seconds: float = DEFAULT_INTERVAL_SECONDS) -> None:
    # Tests pass a tiny interval directly; production goes through clamp_interval.
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            await asyncio.get_running_loop().run_in_executor(None, trim_now)
        except Exception:
            log.exception("malloc_trim failed")
