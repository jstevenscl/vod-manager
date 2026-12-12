"""The language review report must stay cheap while a person clicks through it."""

import asyncio
import threading
import time

import pytest

import vod_routes


@pytest.fixture()
def counted(db, monkeypatch):
    calls = {"mismatch": 0, "stats": 0}
    state = {"version": 1}
    lock = threading.Lock()

    def mismatches():
        with lock:
            calls["mismatch"] += 1
        version = state["version"]
        time.sleep(0.05)
        return {"enabled_languages": ["EN"], "count": 0, "results": [], "version": version}

    real_stats = db.language_audit_stats

    def stats():
        calls["stats"] += 1
        return real_stats()

    monkeypatch.setattr(db, "list_language_mismatches", mismatches)
    monkeypatch.setattr(db, "language_audit_stats", stats)
    return calls, state


def test_simultaneous_requests_share_the_work(counted):
    calls, _ = counted

    async def burst():
        return await asyncio.gather(*(vod_routes.language_mismatch_report() for _ in range(10)))

    reports = asyncio.run(burst())
    assert len(reports) == 10
    assert calls["mismatch"] <= 2


def test_a_request_made_after_a_change_never_gets_the_older_answer(counted):
    _, state = counted

    async def scenario():
        first = asyncio.create_task(vod_routes.language_mismatch_report())
        await asyncio.sleep(0.01)
        state["version"] = 2
        second = await vod_routes.language_mismatch_report()
        return (await first), second

    first, second = asyncio.run(scenario())
    assert first["version"] == 1
    assert second["version"] == 2


def test_history_statistics_are_reused_for_a_minute(counted):
    calls, _ = counted
    asyncio.run(vod_routes.language_mismatch_report())
    asyncio.run(vod_routes.language_mismatch_report())
    assert calls["mismatch"] == 2
    assert calls["stats"] == 1


@pytest.mark.parametrize("table", ["movie_sources", "episode_sources"])
@pytest.mark.parametrize("where, index", [
    ("language_probe_status='observed' AND language_probe_decision IS NULL", "lang_pending"),
    ("language_probe_status='error'", "lang_error"),
])
def test_pending_and_error_rows_are_found_by_index(db, table, where, index):
    conn = db._connect()
    plan = " ".join(row["detail"] for row in conn.execute(
        f"EXPLAIN QUERY PLAN SELECT id FROM {table} WHERE {where}"))
    conn.close()
    assert f"idx_{table}_{index}" in plan
