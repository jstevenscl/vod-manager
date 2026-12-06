"""Two movies sharing title+year but carrying DIFFERENT confirmed tmdb_ids are
different films and must never be merged by a manual year/rename/artwork edit
(Discord report, Huldoge, 2026-12-05: entering the year on Movie B made it
vanish into Movie A)."""


def _two_movies(db, tmdb_a="111", tmdb_b="222"):
    p = db.upsert_provider("XC-Test", "http://example.com", "user", "pass")
    db.bulk_import_movies(p, [
        {"name": "Same Title", "year": 2020, "provider_stream_id": "1",
         "container_extension": "mkv", "tmdb_id": tmdb_a},
        {"name": "Other Thing", "year": 2020, "provider_stream_id": "2",
         "container_extension": "mkv", "tmdb_id": tmdb_b},
    ])
    ids = sorted(db.list_all_movie_ids())
    return ids


def _by_tmdb(db, ids):
    return {str(db.get_movie(i)["tmdb_id"]): i for i in ids}


def test_resolve_year_review_keeps_different_tmdb_separate(db):
    ids = _two_movies(db)
    assert len(ids) == 2
    m = _by_tmdb(db, ids)
    db.rename_item("movie", m["222"], "Same Title", None)
    assert len(db.list_all_movie_ids()) == 2
    result = db.resolve_year_review("movie", m["222"], 2020)
    assert "merged_into" not in result
    assert len(db.list_all_movie_ids()) == 2


def test_rename_item_keeps_different_tmdb_separate(db):
    ids = _two_movies(db)
    assert len(ids) == 2
    m = _by_tmdb(db, ids)
    result = db.rename_item("movie", m["222"], "Same Title", 2020)
    assert "merged_into" not in result
    assert len(db.list_all_movie_ids()) == 2


def test_rename_item_still_merges_when_other_has_no_tmdb(db):
    p = db.upsert_provider("XC-Test", "http://example.com", "user", "pass")
    db.bulk_import_movies(p, [
        {"name": "Plain Title", "year": 2020, "provider_stream_id": "1", "container_extension": "mkv"},
        {"name": "Plain Titel", "year": 2021, "provider_stream_id": "2", "container_extension": "mkv"},
    ])
    ids = sorted(db.list_all_movie_ids())
    assert len(ids) == 2
    result = db.rename_item("movie", ids[1], "Plain Title", 2020)
    assert "merged_into" in result
    assert len(db.list_all_movie_ids()) == 1


def test_resolve_missing_artwork_keeps_different_tmdb_separate(db):
    ids = _two_movies(db)
    assert len(ids) == 2
    m = _by_tmdb(db, ids)
    db.rename_item("movie", m["222"], "Same Title", None)
    # Same name+year, but the incoming match carries the OTHER confirmed id.
    result = db.resolve_missing_artwork(
        "movie", m["222"], "http://example.com/p.jpg", tmdb_id="222", name="Same Title", year=2020,
    )
    assert "merged_into" not in result
    assert len(db.list_all_movie_ids()) == 2
