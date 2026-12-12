"""A wanted language found in the audio settles the source without a person.

Before: a source whose label differed from its audio waited in the Language
Mismatch Report for a click, even when the audio was a language the user wants.
After: the label is changed to the wanted language, exactly as a manual
approval does. Only audio with no wanted language still needs a decision.
"""

import asyncio

import config
import vod_probe


def _setup(db, wanted=("EN", "ES"), primary="EN"):
    config.save_enabled_languages(list(wanted))
    config.save_primary_language(primary)
    config.save_language_trickle_enabled(True)
    config.save_language_trickle_settings(15, 120, None)
    return db.upsert_provider("prov", "http://example.invalid", "u", "p")


def _movie(db, pid, name, label):
    category_id = db.upsert_category("Movies", "movie")
    movie_id = db.upsert_movie(name, 2020)
    db.place_movie_in_category(movie_id, category_id)
    db.add_movie_source(movie_id, pid, name, "mkv")
    conn = db._connect()
    source_id = conn.execute("SELECT id FROM movie_sources WHERE movie_id=?", (movie_id,)).fetchone()["id"]
    conn.execute("UPDATE movie_sources SET language=? WHERE id=?", (label, source_id))
    conn.commit()
    conn.close()
    return source_id


def _show(db, pid, label, name="Show", episodes=((1, 1), (1, 2), (2, 1)), category="NETFLIX"):
    category_id = db.upsert_category("Series", "series")
    series_id = db.upsert_series(name, 2020)
    db.place_series_in_category(series_id, category_id)
    ids = []
    for season, number in episodes:
        episode_id = db.add_episode(series_id, season, number, f"E{number}")
        source_id = db.add_episode_source(episode_id, pid, f"{name}-{season}-{number}", "mkv",
                                          provider_category_name=category)
        conn = db._connect()
        conn.execute("UPDATE episode_sources SET language=? WHERE id=?", (label, source_id))
        conn.commit()
        conn.close()
        ids.append(source_id)
    return ids


def _row(db, table, source_id):
    conn = db._connect()
    row = dict(conn.execute(f"SELECT * FROM {table} WHERE id=?", (source_id,)).fetchone())
    conn.close()
    return row


def _fake_probe(db, monkeypatch, tags):
    opened = []

    async def probe(kind, source_id, force=False, spacing=None):
        opened.append(source_id)
        observed = tags(source_id)
        db.set_source_language_probe(kind, source_id, observed, "observed" if observed else "unknown",
                                     "embedded_audio_tags", "high" if observed else "none")
        out = vod_probe.language_result_of(db.get_language_probe_source(kind, source_id))
        out["mismatch"] = bool(observed) and not db.languages_match(out["configured_language"], observed)
        return out

    monkeypatch.setattr(vod_probe, "probe_language_source", probe)
    return opened


def _cycle():
    return asyncio.run(vod_probe.run_language_trickle_cycle())


def _pending(db):
    return {r["source_id"] for r in db.list_language_mismatches()["results"]}


def test_a_wanted_language_under_a_different_label_is_relabelled_without_review(db, monkeypatch):
    pid = _setup(db)
    source = _movie(db, pid, "Film", "ES")
    _fake_probe(db, monkeypatch, lambda sid: ["EN"])
    _cycle()
    row = _row(db, "movie_sources", source)
    assert row["language"] == "EN"
    assert row["language_probe_decision"] == "approved"
    assert source not in _pending(db)


def test_the_primary_language_wins_when_several_wanted_languages_are_found(db, monkeypatch):
    pid = _setup(db)
    source = _movie(db, pid, "Film", "JA")
    _fake_probe(db, monkeypatch, lambda sid: ["ES", "EN", "FR"])
    _cycle()
    assert _row(db, "movie_sources", source)["language"] == "EN"


def test_the_secondary_wanted_language_is_used_when_the_primary_is_absent(db, monkeypatch):
    pid = _setup(db)
    source = _movie(db, pid, "Film", "JA")
    _fake_probe(db, monkeypatch, lambda sid: ["ES", "FR"])
    _cycle()
    assert _row(db, "movie_sources", source)["language"] == "ES"


def test_the_label_stays_when_it_is_among_the_languages_found(db, monkeypatch):
    pid = _setup(db)
    source = _movie(db, pid, "Film", "ES")
    _fake_probe(db, monkeypatch, lambda sid: ["EN", "ES"])
    _cycle()
    row = _row(db, "movie_sources", source)
    assert row["language"] == "ES"
    assert row["language_probe_status"] == "auto_approved"


def test_audio_with_no_wanted_language_still_goes_to_review(db, monkeypatch):
    pid = _setup(db)
    source = _movie(db, pid, "Film", "EN")
    _fake_probe(db, monkeypatch, lambda sid: ["JA"])
    _cycle()
    row = _row(db, "movie_sources", source)
    assert row["language"] == "EN"
    assert row["language_probe_decision"] is None
    assert source in _pending(db)


def test_untagged_audio_still_goes_to_the_unknown_screen(db, monkeypatch):
    pid = _setup(db)
    source = _movie(db, pid, "Film", "ES")
    _fake_probe(db, monkeypatch, lambda sid: [])
    _cycle()
    assert _row(db, "movie_sources", source)["language"] == "ES"
    assert source not in _pending(db)
    assert source in {r["source_id"] for r in db.list_language_unknowns()["results"]}


def test_a_relabelled_source_raises_no_review_notice(db, monkeypatch):
    pid = _setup(db)
    _movie(db, pid, "Film", "ES")
    _fake_probe(db, monkeypatch, lambda sid: ["EN"])
    _cycle()
    assert not db.has_open_notice_kind("language_mismatch")


def test_the_history_counts_a_relabel_as_settled_not_as_a_mismatch(db, monkeypatch):
    pid = _setup(db)
    _movie(db, pid, "Film", "ES")
    _fake_probe(db, monkeypatch, lambda sid: ["EN"])
    _cycle()
    conn = db._connect()
    row = conn.execute("SELECT status, mismatch FROM language_probe_runs").fetchone()
    conn.close()
    assert (row["status"], row["mismatch"]) == ("auto_relabeled", 0)


def test_one_english_episode_relabels_the_whole_spanish_labelled_feed(db, monkeypatch):
    pid = _setup(db)
    first, second, third = _show(db, pid, "ES")
    opened = _fake_probe(db, monkeypatch, lambda sid: ["EN"])
    _cycle()
    assert opened == [first]
    for source in (first, second, third):
        row = _row(db, "episode_sources", source)
        assert row["language"] == "EN"
        assert row["language_probe_decision"] == "approved"
    assert _pending(db) == set()


def test_episodes_added_to_a_relabelled_feed_follow_it_without_a_download(db, monkeypatch):
    pid = _setup(db)
    _show(db, pid, "ES", episodes=((1, 1),))
    opened = _fake_probe(db, monkeypatch, lambda sid: ["EN"])
    _cycle()
    later = _show(db, pid, "ES", episodes=((3, 1), (3, 2)))
    opened.clear()
    _cycle()
    assert opened == []
    assert {_row(db, "episode_sources", s)["language"] for s in later} == {"EN"}


def test_a_checked_episode_in_another_language_stops_the_feed_wide_relabel(db, monkeypatch):
    pid = _setup(db)
    first, second, third = _show(db, pid, "ES")
    db.set_source_language_probe("episode", second, ["ES"], "observed", "embedded_audio_tags", "high")
    _fake_probe(db, monkeypatch, lambda sid: ["EN"])
    _cycle()
    for source in (first, third):
        assert _row(db, "episode_sources", source)["language_probe_method"] != "inherited_first_episode"


def test_the_same_show_on_another_provider_is_judged_by_its_own_audio(db, monkeypatch):
    one = _setup(db)
    two = db.upsert_provider("two", "http://two.invalid", "u", "p")
    feed_one = _show(db, one, "ES", category="A")
    feed_two = _show(db, two, "ES", category="B")
    _fake_probe(db, monkeypatch, lambda sid: ["EN"] if sid in feed_one else ["JA"])
    for _ in range(3):
        _cycle()
    assert {_row(db, "episode_sources", s)["language"] for s in feed_one} == {"EN"}
    assert {_row(db, "episode_sources", s)["language"] for s in feed_two} == {"ES"}
    assert _pending(db) == set(feed_two)


def test_multi_audio_keeps_a_wanted_label_without_review(db, monkeypatch):
    pid = _setup(db)
    source = _movie(db, pid, "Film", "EN")
    _fake_probe(db, monkeypatch, lambda sid: ["MULTI"])
    _cycle()
    row = _row(db, "movie_sources", source)
    assert row["language"] == "EN"
    assert row["language_probe_decision"] == "approved"
    assert source not in _pending(db)
    assert not db.has_open_notice_kind("language_mismatch")
    conn = db._connect()
    status = conn.execute("SELECT status, mismatch FROM language_probe_runs").fetchone()
    conn.close()
    assert (status["status"], status["mismatch"]) == ("auto_approved", 0)


def test_multi_audio_alongside_another_language_still_keeps_the_label(db, monkeypatch):
    pid = _setup(db)
    source = _movie(db, pid, "Film", "ES")
    _fake_probe(db, monkeypatch, lambda sid: ["MULTI", "JA"])
    _cycle()
    assert _row(db, "movie_sources", source)["language"] == "ES"
    assert source not in _pending(db)


def test_multi_audio_does_not_rescue_an_unwanted_label(db, monkeypatch):
    pid = _setup(db)
    source = _movie(db, pid, "Film", "JA")
    _fake_probe(db, monkeypatch, lambda sid: ["MULTI"])
    _cycle()
    assert _row(db, "movie_sources", source)["language_probe_decision"] is None
    assert source in _pending(db)


def test_a_multi_audio_first_episode_settles_the_feed_and_keeps_its_label(db, monkeypatch):
    pid = _setup(db)
    first, second, third = _show(db, pid, "EN")
    opened = _fake_probe(db, monkeypatch, lambda sid: ["MULTI"])
    _cycle()
    assert opened == [first]
    for source in (second, third):
        row = _row(db, "episode_sources", source)
        assert row["language"] == "EN"
        assert row["language_probe_decision"] == "approved"
