"""A busy database must not lose episodes or mark a show as fetched without them."""

import asyncio
import sqlite3
import threading

import pytest

import vod_importer


def _series(db):
    provider_id = db.upsert_provider("P", "http://example.invalid", "user", "pass")
    db.bulk_import_series(provider_id, [{"name": "Show", "year": 2020, "provider_series_id": "9"}])
    return provider_id, db.list_series(limit=5)[0]["id"]


def _episode(number):
    return {"season_number": 1, "episode_number": number, "name": f"E{number}", "provider_stream_id": f"s{number}"}


def _episode_count(db, series_id):
    conn = db._connect()
    try:
        return conn.execute("SELECT COUNT(*) c FROM episodes WHERE series_id=?", (series_id,)).fetchone()["c"]
    finally:
        conn.close()


def _hold_write_lock(db, seconds):
    other = sqlite3.connect(str(db.DB_PATH), check_same_thread=False)
    other.execute("BEGIN IMMEDIATE")
    timer = threading.Timer(seconds, lambda: (other.rollback(), other.close()))
    timer.start()
    return timer


def test_save_waits_for_another_writer(db):
    provider_id, series_id = _series(db)
    timer = _hold_write_lock(db, 0.5)
    try:
        db.enrich_series_episodes_batch(series_id, provider_id, [_episode(1), _episode(2)])
    finally:
        timer.join()
    assert _episode_count(db, series_id) == 2


def test_save_raises_when_the_database_stays_locked(db, monkeypatch):
    provider_id, series_id = _series(db)
    real_connect = db._connect

    def impatient():
        conn = real_connect()
        conn.execute("PRAGMA busy_timeout=50")
        return conn

    monkeypatch.setattr(db, "_connect", impatient)
    timer = _hold_write_lock(db, 1.0)
    try:
        with pytest.raises(sqlite3.OperationalError):
            db.enrich_series_episodes_batch(series_id, provider_id, [_episode(1)])
    finally:
        timer.join()


def _fake_client(monkeypatch):
    class Client:
        def __init__(self, _provider):
            pass

        async def get_series_info(self, _series_id):
            return {"episodes": {"1": [{"id": "s1", "episode_num": 1, "title": "E1"}]}}

    monkeypatch.setattr(vod_importer, "XCProviderClient", Client)


def _locked(*_args, **_kwargs):
    raise sqlite3.OperationalError("database is locked")


@pytest.mark.parametrize("use_writer", [False, True])
def test_failed_save_leaves_the_source_to_be_fetched_again(db, monkeypatch, use_writer):
    provider_id, series_id = _series(db)
    _fake_client(monkeypatch)
    monkeypatch.setattr(vod_importer.vod_db, "enrich_series_episodes_batch", _locked)

    async def run():
        queue = asyncio.Queue() if use_writer else None
        writer = asyncio.create_task(vod_importer._run_global_writer(queue)) if use_writer else None
        try:
            return await asyncio.wait_for(vod_importer._enrich_one_series_source(
                series_id, db.get_series(series_id), db.list_series_sources(series_id)[0],
                force=True, write_queue=queue, episodes_only=True,
            ), 5)
        finally:
            if writer:
                await queue.put(None)
                await asyncio.wait_for(writer, 5)

    outcome = asyncio.run(run())

    assert outcome["fetched"] is False
    assert [s["series_id"] for s in db.list_pending_series_sources(provider_id)] == [series_id]


def _movie(db):
    provider_id = db.upsert_provider("P", "http://example.invalid", "user", "pass")
    db.bulk_import_movies(provider_id, [
        {"name": "Film", "year": 2020, "provider_stream_id": "m1", "container_extension": "mp4"},
    ])
    return db.list_movies(limit=5)[0]["id"]


def test_movie_detail_save_waits_for_another_writer(db):
    movie_id = _movie(db)
    timer = _hold_write_lock(db, 0.5)
    try:
        db.apply_movie_enrichment_batch([{"movie_id": movie_id, "fields": {"genre": "Drama"}}])
    finally:
        timer.join()
    assert db.get_movie(movie_id)["genre"] == "Drama"


def test_movie_detail_save_gives_up_quietly_when_the_database_stays_locked(db, monkeypatch):
    movie_id = _movie(db)
    real_connect = db._connect

    def impatient():
        conn = real_connect()
        conn.execute("PRAGMA busy_timeout=50")
        return conn

    monkeypatch.setattr(db, "_connect", impatient)
    timer = _hold_write_lock(db, 1.0)
    try:
        db.apply_movie_enrichment_batch([{"movie_id": movie_id, "fields": {"genre": "Drama"}}])
    finally:
        timer.join()
    monkeypatch.setattr(db, "_connect", real_connect)
    assert db.get_movie(movie_id)["last_enriched_at"] is None
