"""Mismatch report: one allowed language among several is proposed; Unknown review takes 3,000."""

import json

import pytest

import config


def _observed(db, name, configured, tags):
    pid = db.upsert_provider("prov", "http://example.com", "user", "pass")
    mid = db.upsert_movie(name, 2020)
    db.add_movie_source(mid, pid, name)
    conn = db._connect()
    sid = conn.execute("SELECT id FROM movie_sources WHERE movie_id=?", (mid,)).fetchone()["id"]
    conn.execute(
        "UPDATE movie_sources SET language=?, language_probe_status='observed', language_probe_languages=? WHERE id=?",
        (configured, json.dumps(tags), sid))
    conn.commit()
    conn.close()
    return sid


def _row(db, source_id):
    return next(r for r in db.list_language_mismatches()["results"] if r["source_id"] == source_id)


@pytest.mark.parametrize("tags,expected", [(["ES", "TR"], "ES"), (["ES", "JA"], "ES"), (["DE", "EN", "FR"], "EN")])
def test_only_allowed_language_among_several_is_proposed(db, tags, expected):
    config.save_enabled_languages(["EN", "ES"])
    row = _row(db, _observed(db, "A", "AR", tags))
    assert row["proposed_language"] == expected
    assert row["safe_to_apply"] is True
    assert row["proposed_archive"] is False
    assert row["wanted_languages"] == [expected]


def test_two_allowed_languages_still_need_a_choice(db):
    config.save_enabled_languages(["EN", "ES"])
    sid = _observed(db, "A", "AR", ["DE", "EN", "ES"])
    row = _row(db, sid)
    assert row["proposed_language"] is None and row["safe_to_apply"] is False
    assert row["wanted_languages"] == ["EN", "ES"]
    assert db.decide_language_mismatch("movie", sid, "approved", "ES")["language"] == "ES"


def test_unwanted_only_stays_an_archive_proposal(db):
    config.save_enabled_languages(["EN", "ES"])
    row = _row(db, _observed(db, "A", "EN", ["DE", "FR"]))
    assert row["proposed_archive"] is True and row["safe_to_apply"] is True
    assert row["proposed_language"] is None and row["wanted_languages"] == []


def test_alias_of_an_allowed_language_counts(db):
    config.save_enabled_languages(["EN", "KR"])
    row = _row(db, _observed(db, "A", "AR", ["JA", "KO"]))
    assert row["proposed_language"] == "KO" and row["wanted_languages"] == ["KR"]


def test_unknown_report_loads_up_to_3000_by_default(db):
    import inspect
    assert inspect.signature(db.list_language_unknowns).parameters["limit"].default == 3000


@pytest.mark.parametrize("count", [3000])
def test_unknown_bulk_limits_accept_3000(db, count):
    # Past the size check, the (nonexistent) ids are what gets rejected.
    with pytest.raises(ValueError, match="no longer exist"):
        db.approve_language_probe_sources(
            [{"kind": "movie", "source_id": i} for i in range(1, count + 1)], "EN")
    with pytest.raises(ValueError, match="no longer exist"):
        db.bulk_archive_language_probe_parents([{"kind": "movie", "item_id": i} for i in range(1, count + 1)])
