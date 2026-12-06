"""(1) A year-less import item must not attach by name to a movie/series whose
confirmed tmdb_id differs from the item's own (it would re-merge separated
same-title films). (2) list_language_mismatches' row limit must count only rows
that survive filtering, not unknown-only rows ahead of them in the query."""

import json

import config


def _first(db):
    p = db.upsert_provider("XC-Test", "http://example.com", "user", "pass")
    db.bulk_import_movies(p, [
        {"name": "Dup Name", "year": 2020, "provider_stream_id": "1",
         "container_extension": "mkv", "tmdb_id": "111"},
    ])
    return p


def test_yearless_item_with_different_tmdb_creates_its_own_row(db):
    p = _first(db)
    result = db.bulk_import_movies(p, [
        {"name": "Dup Name", "year": None, "provider_stream_id": "2",
         "container_extension": "mkv", "tmdb_id": "222"},
    ])
    assert result["movies_created"] == 1
    assert len(db.list_all_movie_ids()) == 2


def test_yearless_item_with_same_tmdb_still_attaches(db):
    p = _first(db)
    result = db.bulk_import_movies(p, [
        {"name": "Dup Name", "year": None, "provider_stream_id": "2",
         "container_extension": "mkv", "tmdb_id": "111"},
    ])
    assert result["movies_matched"] == 1
    assert len(db.list_all_movie_ids()) == 1


def test_yearless_item_with_no_tmdb_still_attaches_to_confirmed_row(db):
    p = _first(db)
    result = db.bulk_import_movies(p, [
        {"name": "Dup Name", "year": None, "provider_stream_id": "2", "container_extension": "mkv"},
    ])
    assert result["movies_matched"] == 1
    assert len(db.list_all_movie_ids()) == 1


def _probed(db, name, configured, tags, probed_at):
    pid = db.upsert_provider("prov", "http://example.com", "user", "pass")
    mid = db.upsert_movie(name, 2020)
    db.add_movie_source(mid, pid, name)
    conn = db._connect()
    sid = conn.execute("SELECT id FROM movie_sources WHERE movie_id=?", (mid,)).fetchone()["id"]
    conn.execute(
        "UPDATE movie_sources SET language=?, language_probe_status='observed', "
        "language_probe_languages=?, language_probed_at=? WHERE id=?",
        (configured, json.dumps(tags), probed_at, sid))
    conn.commit()
    conn.close()
    return sid


def test_mismatch_limit_is_not_eaten_by_unknown_only_rows(db):
    config.save_enabled_languages(["EN", "ES"])
    # Five NEWER unknown-only rows sort ahead of two real, OLDER mismatches.
    for i in range(5):
        _probed(db, f"Unk {i}", "EN", ["UNKNOWN"], f"2026-12-0{i + 1}T00:00:00")
    real = [_probed(db, f"Real {i}", "AR", ["ES", "TR"], f"2026-11-0{i + 1}T00:00:00") for i in range(2)]
    got = db.list_language_mismatches(limit=3)["results"]
    assert sorted(r["source_id"] for r in got) == sorted(real)


def test_mismatch_limit_still_caps_kept_rows(db):
    config.save_enabled_languages(["EN", "ES"])
    for i in range(4):
        _probed(db, f"Real {i}", "AR", ["ES", "TR"], f"2026-11-0{i + 1}T00:00:00")
    assert len(db.list_language_mismatches(limit=3)["results"]) == 3
