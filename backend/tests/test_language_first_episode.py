"""One confirmed first episode settles the language of a show's feed on that provider."""

import asyncio

import config
import vod_probe


def _setup(db, wanted=("EN", "ES")):
    config.save_enabled_languages(list(wanted))
    config.save_language_trickle_enabled(True)
    config.save_language_trickle_settings(15, 120, None)
    return db.upsert_provider("prov", "http://example.invalid", "u", "p")


def _show(db, pid, name="Show", episodes=((1, 1), (1, 2), (2, 1)), language="EN", tag="feed"):
    """Source ids for one show's feed, in the order given."""
    category_id = db.upsert_category("Series", "series")
    series_id = db.upsert_series(name, 2020)
    db.place_series_in_category(series_id, category_id)
    ids = []
    for season, number in episodes:
        episode_id = db.add_episode(series_id, season, number, f"E{number}")
        source_id = db.add_episode_source(episode_id, pid, f"{name}-{tag}-{season}-{number}", "mkv")
        conn = db._connect()
        conn.execute("UPDATE episode_sources SET language=? WHERE id=?", (language, source_id))
        conn.commit()
        conn.close()
        ids.append(source_id)
    return ids


def _row(db, source_id):
    conn = db._connect()
    row = dict(conn.execute("SELECT * FROM episode_sources WHERE id=?", (source_id,)).fetchone())
    conn.close()
    return row


def _fake_probe(db, monkeypatch, tags):
    """Replace the network read: record which sources were opened."""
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


def test_wanted_first_episode_settles_every_season_without_opening_them(db, monkeypatch):
    pid = _setup(db)
    s1e2, s2e1, s1e1 = _show(db, pid, episodes=((1, 2), (2, 1), (1, 1)))
    opened = _fake_probe(db, monkeypatch, lambda sid: ["EN"])
    _cycle()
    assert opened == [s1e1]
    for source_id in (s1e2, s2e1):
        row = _row(db, source_id)
        assert row["language_probe_status"] == "auto_approved"
        assert row["language_probe_method"] == "inherited_first_episode"
        assert row["language_probed_at"]


def test_episodes_added_later_are_settled_without_being_opened(db, monkeypatch):
    pid = _setup(db)
    _show(db, pid, episodes=((1, 1),))
    opened = _fake_probe(db, monkeypatch, lambda sid: ["EN"])
    _cycle()
    later = _show(db, pid, episodes=((3, 1), (3, 2)), tag="later")
    opened.clear()
    _cycle()
    assert opened == []
    assert {_row(db, s)["language_probe_method"] for s in later} == {"inherited_first_episode"}


def test_a_special_does_not_stand_in_for_the_first_episode(db, monkeypatch):
    pid = _setup(db)
    special, first = _show(db, pid, episodes=((0, 1), (1, 1)))
    opened = _fake_probe(db, monkeypatch, lambda sid: ["EN"])
    _cycle()
    assert opened == [first]


def test_an_unwanted_result_leaves_the_other_episodes_to_be_checked_as_before(db, monkeypatch):
    pid = _setup(db)
    first, second, third = _show(db, pid)
    opened = _fake_probe(db, monkeypatch, lambda sid: ["JA"])
    _cycle()
    assert opened == [first]
    assert _row(db, second)["language_probed_at"] is None
    _cycle()
    assert set(opened) == {first, second, third}


def test_an_untagged_first_episode_settles_nothing(db, monkeypatch):
    pid = _setup(db)
    first, second, third = _show(db, pid)
    _fake_probe(db, monkeypatch, lambda sid: [] if sid == first else ["EN"])
    _cycle()
    assert _row(db, second)["language_probed_at"] is None
    assert _row(db, third)["language_probed_at"] is None


def test_a_confirmed_language_that_is_not_wanted_is_not_spread(db, monkeypatch):
    pid = _setup(db)
    first, second, _ = _show(db, pid, language="JA")
    _fake_probe(db, monkeypatch, lambda sid: ["JA"])
    _cycle()
    assert _row(db, second)["language_probe_method"] != "inherited_first_episode"


def test_each_feed_and_show_is_judged_on_its_own(db, monkeypatch):
    pid = _setup(db)
    english = _show(db, pid, language="EN", tag="en")
    spanish = _show(db, pid, language="ES", tag="es")
    other = _show(db, pid, name="Other")
    opened = _fake_probe(db, monkeypatch, lambda sid: ["ES"] if sid in spanish else ["EN"])
    _cycle()
    assert sorted(opened) == sorted([english[0], spanish[0], other[0]])
    assert _row(db, spanish[1])["language_probe_languages"] == '["ES"]'


def test_one_checked_episode_in_another_language_stops_the_shortcut(db, monkeypatch):
    pid = _setup(db)
    first, second, third = _show(db, pid)
    for source_id, tags in ((first, ["EN"]), (second, ["JA"])):
        db.set_source_language_probe("episode", source_id, tags, "observed", "embedded_audio_tags", "high")
    db.auto_approve_language_probe_source("episode", first, ["EN"])
    opened = _fake_probe(db, monkeypatch, lambda sid: ["EN"])
    _cycle()
    assert opened == [third]


def test_earlier_confirmed_results_cover_the_waiting_backlog(db, monkeypatch):
    pid = _setup(db)
    first, second, third = _show(db, pid)
    db.set_source_language_probe("episode", first, ["EN"], "observed", "embedded_audio_tags", "high")
    db.auto_approve_language_probe_source("episode", first, ["EN"])
    opened = _fake_probe(db, monkeypatch, lambda sid: ["EN"])
    _cycle()
    assert opened == []
    assert _row(db, third)["language_probe_method"] == "inherited_first_episode"






def test_each_provider_carrying_a_show_is_judged_by_its_own_file(db, monkeypatch):
    one = _setup(db)
    two = db.upsert_provider("two", "http://two.invalid", "u", "p")
    three = db.upsert_provider("three", "http://three.invalid", "u", "p")
    feeds = [_show(db, pid, tag=str(pid)) for pid in (one, two, three)]
    found = {**{s: ["EN"] for s in feeds[0]}, **{s: ["JA"] for s in feeds[1]}, **{s: [] for s in feeds[2]}}
    _fake_probe(db, monkeypatch, found.__getitem__)
    for _ in range(3):
        _cycle()
    assert {_row(db, s)["language_probe_status"] for s in feeds[0]} == {"auto_approved"}
    mismatched = {r["source_id"] for r in db.list_language_mismatches()["results"]}
    assert mismatched == set(feeds[1])
    unknown = {r["source_id"] for r in db.list_language_unknowns()["results"]}
    assert unknown == set(feeds[2])


def test_checking_a_filled_in_episode_by_hand_can_still_raise_a_mismatch(db, monkeypatch):
    pid = _setup(db)
    first, second, _ = _show(db, pid)
    _fake_probe(db, monkeypatch, lambda sid: ["EN"])
    _cycle()
    db.set_source_language_probe("episode", second, ["JA"], "observed", "embedded_audio_tags", "high")
    assert [r["source_id"] for r in db.list_language_mismatches()["results"]] == [second]
