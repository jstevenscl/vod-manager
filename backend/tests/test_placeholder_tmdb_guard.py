"""Placeholder / suspect TMDB ids (e.g. a provider stamping 999999 on hundreds
of unrelated shows) must never drive auto-merge, and are surfaced for cleanup."""

import config
import vod_importer


def _import_series(db, provider_id, names, tmdb_id, year=2020):
    for i, name in enumerate(names):
        db.bulk_import_series(provider_id, [
            {"name": name, "year": year, "provider_series_id": f"{tmdb_id}-{name}", "raw_name": name,
             "tmdb_id": tmdb_id, "_has_detail": True}
        ])


def _names(db):
    return sorted(s["name"] for s in db.list_series(limit=1000))


def test_placeholder_pattern():
    for v in (None, "", "0", "-1", "99999", "999999", "9999999", 999999):
        assert vod_importer.vod_db.is_placeholder_tmdb_id(v), v
    for v in ("1396", "95479", "100000", "199999", "99998"):
        assert not vod_importer.vod_db.is_placeholder_tmdb_id(v), v


def test_clean_tmdb_id_drops_placeholders():
    assert vod_importer._clean_tmdb_id("999999") is None
    assert vod_importer._clean_tmdb_id(999999) is None
    assert vod_importer._clean_tmdb_id("1396") == "1396"


def test_placeholder_id_series_do_not_auto_merge_even_with_same_year(db):
    config.save_duplicate_finder_auto_merge_tmdb(True)
    pid = db.upsert_provider("prov1", "http://example.com", "user", "pass")
    names = ["Alpha Show", "Bravo Show", "Charlie Show", "Delta Show"]
    # bypass the import-time cleaning to simulate rows stored before the fix
    _import_series(db, pid, names, tmdb_id=999999)
    ids = [s["id"] for s in db.list_series(limit=1000)]
    for sid in ids:
        db.auto_merge_series_by_tmdb(sid)
    db.auto_merge_series_tmdb_collisions()
    assert _names(db) == sorted(names)


def test_many_unrelated_titles_on_one_real_looking_id_do_not_merge(db):
    config.save_duplicate_finder_auto_merge_tmdb(True)
    pid = db.upsert_provider("prov1", "http://example.com", "user", "pass")
    names = [f"Unrelated Show {c}" for c in "ABCDEFGHI"]
    for i, n in enumerate(names):
        _import_series(db, pid, [n], tmdb_id=4242, year=2000 + i)
    db.auto_merge_series_tmdb_collisions()
    assert _names(db) == sorted(names)


def test_translated_titles_of_one_show_still_merge(db):
    """Seen live: 4 differently-named rows (translations / re-punctuation) on one
    real id are normal and must keep auto-merging."""
    config.save_duplicate_finder_auto_merge_tmdb(True)
    pid = db.upsert_provider("prov1", "http://example.com", "user", "pass")
    _import_series(db, pid, ["Thelma Louise", "Thelma y Louise", "Thelma et Louise", "Thelma und Louise"], tmdb_id=1541, year=1991)
    assert db.list_suspect_tmdb_ids("series")["series"] == []
    db.auto_merge_series_tmdb_collisions()
    assert len(db.list_series(limit=1000)) == 1


def test_real_language_variants_still_auto_merge(db):
    config.save_duplicate_finder_auto_merge_tmdb(True)
    pid = db.upsert_provider("prov1", "http://example.com", "user", "pass")
    _import_series(db, pid, ["Dark", "EN - Dark", "NF - Dark"], tmdb_id=70523, year=2017)
    db.auto_merge_series_tmdb_collisions()
    assert len(db.list_series(limit=1000)) == 1


def test_suspect_queue_lists_and_clear_nulls_the_ids(db):
    pid = db.upsert_provider("prov1", "http://example.com", "user", "pass")
    names = ["Alpha Show", "Bravo Show", "Charlie Show"]
    _import_series(db, pid, names, tmdb_id=999999)
    _import_series(db, pid, ["Solo"], tmdb_id=1396)

    queue = db.list_suspect_tmdb_ids("series")["series"]
    assert [g["tmdb_id"] for g in queue] == ["999999"]
    assert queue[0]["count"] == 3 and queue[0]["reason"] == "placeholder"

    # a non-suspect id is refused
    assert db.clear_suspect_tmdb_ids("series", ["1396"]) == {"cleared": 0}
    assert db.clear_suspect_tmdb_ids("series", ["999999"]) == {"cleared": 3}
    assert db.list_suspect_tmdb_ids("series")["series"] == []
    assert sorted(s["name"] for s in db.list_series(limit=1000)) == sorted(names + ["Solo"])


def test_list_categories_with_counts(db):
    full = db.upsert_category("Full", "movie", False, 0, None)
    db.upsert_category("Empty", "movie", False, 0, None)
    for n in ("A", "B"):
        db.place_movie_in_category(db.upsert_movie(n, 2000), full)
    counts = {c["name"]: c["item_count"] for c in db.list_categories("movie", with_counts=True)}
    assert counts["Full"] == 2 and counts["Empty"] == 0
    assert "item_count" not in db.list_categories("movie")[0]
