"""Card source lists must follow playback priority (higher provider priority first,
honoring stream_priority_mode), not provider name; inactive providers last for a single movie."""
import pytest

import vod_db


def _movie_with_sources(db):
    # Names chosen so alphabetical order is the OPPOSITE of priority order.
    mid = db.upsert_movie("Order Movie", 2020)
    ids = {}
    for name, prio, raw in (("Aaa", 1, "Order Movie 720p"), ("Bbb", 5, "Order Movie 2160p 4K"),
                            ("Ccc", 9, "Order Movie 1080p")):
        pid = db.upsert_provider(name, "http://x.invalid", "u", "p")
        db.set_provider_priority(pid, prio)
        db.add_movie_source(mid, pid, name)
        conn = db._connect()
        with conn:
            conn.execute("UPDATE movie_sources SET raw_name=? WHERE movie_id=? AND provider_id=?", (raw, mid, pid))
        conn.close()
        ids[name] = pid
    return mid, ids


def _episode_with_sources(db):
    pid0 = db.upsert_provider("Aaa", "http://x.invalid", "u", "p")
    db.bulk_import_series(pid0, [{"name": "Ord Show", "year": 2020, "provider_series_id": "1",
                                  "provider_category_name": "S", "raw_name": "Ord Show"}])
    conn = db._connect()
    sid = conn.execute("SELECT id FROM series").fetchone()["id"]
    conn.close()
    eid = db.add_episode(sid, 1, 1, "e")
    for name, prio in (("Aaa", 1), ("Bbb", 5), ("Ccc", 9)):
        pid = db.upsert_provider(name, "http://x.invalid", "u", "p")
        db.set_provider_priority(pid, prio)
        db.add_episode_source(eid, pid, "x" + name, "mp4")
    return eid


@pytest.mark.parametrize("mode,expected", [
    ("provider", ["Ccc", "Bbb", "Aaa"]),
    ("provider_then_quality", ["Ccc", "Bbb", "Aaa"]),
    ("quality", ["Bbb", "Ccc", "Aaa"]),
])
def test_movie_sources_in_playback_order(db, monkeypatch, mode, expected):
    mid, _ = _movie_with_sources(db)
    monkeypatch.setattr(vod_db, "get_stream_priority_mode", lambda: mode)
    assert [s["provider_name"] for s in db.list_movie_sources(mid)] == expected
    assert [s["provider_name"] for s in db.list_movie_sources_for_ids([mid])[mid]] == expected


@pytest.mark.parametrize("mode,expected", [
    ("provider", ["Ccc", "Bbb", "Aaa"]),
    ("provider_then_quality", ["Ccc", "Bbb", "Aaa"]),
])
def test_episode_sources_in_playback_order(db, monkeypatch, mode, expected):
    eid = _episode_with_sources(db)
    monkeypatch.setattr(vod_db, "get_stream_priority_mode", lambda: mode)
    assert [s["provider_name"] for s in db.list_episode_sources_for_episode_ids([eid])[eid]] == expected


def test_single_movie_inactive_provider_sorted_last(db, monkeypatch):
    mid, ids = _movie_with_sources(db)
    db.set_provider_active(ids["Ccc"], False)  # highest priority but inactive
    monkeypatch.setattr(vod_db, "get_stream_priority_mode", lambda: "provider")
    assert [s["provider_name"] for s in db.list_movie_sources(mid)] == ["Bbb", "Aaa", "Ccc"]
