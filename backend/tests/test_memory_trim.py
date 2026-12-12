"""The allocator hands freed memory back to the OS on a schedule."""
import asyncio
import memory_trim


def test_trim_returns_a_bool_and_never_raises(monkeypatch):
    assert isinstance(memory_trim.trim_now(), bool)
    monkeypatch.setattr(memory_trim, "_libc", lambda: None)  # no glibc (musl/macOS/Windows)
    assert memory_trim.trim_now() is False


def test_trim_calls_malloc_trim_once_with_zero(monkeypatch):
    calls = []

    class Fake:
        def malloc_trim(self, n):
            calls.append(n)
            return 1

    monkeypatch.setattr(memory_trim, "_libc", lambda: Fake())
    assert memory_trim.trim_now() is True
    assert calls == [0]


def test_loop_trims_each_interval_and_survives_a_failure(monkeypatch):
    runs = {"n": 0}

    def fake_trim():
        runs["n"] += 1
        if runs["n"] == 1:
            raise RuntimeError("boom")
        return True

    monkeypatch.setattr(memory_trim, "trim_now", fake_trim)

    async def go():
        t = asyncio.create_task(memory_trim.trim_loop(interval_seconds=0.01))
        await asyncio.sleep(0.15)
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            pass

    asyncio.run(go())
    assert runs["n"] >= 3  # kept going after the first run raised


def test_interval_is_clamped_to_something_sane():
    assert memory_trim.clamp_interval(0) >= 30
    assert memory_trim.clamp_interval(10**9) <= 3600
    assert memory_trim.clamp_interval(300) == 300
