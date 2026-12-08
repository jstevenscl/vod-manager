"""purge_orphans must delete sourceless episodes whether or not any series is
orphaned (with no orphaned series the old `NOT IN (NULL)` clause matched nothing)."""


def _healthy_series(db, name="Healthy Show"):
    pid = db.upsert_provider("P-" + name, "http://a.invalid", "u", "p", provider_type="xc")
    db.bulk_import_series(pid, [{"name": name, "year": 2020, "provider_series_id": "s-" + name,
                                 "provider_category_name": "Series", "raw_name": name}])
    conn = db._connect()
    try:
        sid = conn.execute("SELECT id FROM series WHERE name=?", (name,)).fetchone()["id"]
    finally:
        conn.close()
    return pid, sid


def _episode_count(db):
    conn = db._connect()
    try:
        return conn.execute("SELECT COUNT(*) c FROM episodes").fetchone()["c"]
    finally:
        conn.close()


def test_sourceless_episodes_deleted_when_no_orphaned_series(db):
    pid, sid = _healthy_series(db)
    db.add_episode_source(db.add_episode(sid, 1, 1, "kept"), pid, "e1", "mp4")
    db.add_episode(sid, 1, 2, "sourceless a")
    db.add_episode(sid, 1, 3, "sourceless b")
    assert db.find_orphans()["orphaned_series"]["count"] == 0
    result = db.purge_orphans()
    assert result["series_deleted"] == 0
    assert result["episodes_deleted"] == 2
    assert _episode_count(db) == 1


def test_mixed_orphaned_series_and_sourceless_episodes(db):
    pid, sid = _healthy_series(db)
    db.add_episode_source(db.add_episode(sid, 1, 1, "kept"), pid, "e1", "mp4")
    db.add_episode(sid, 1, 2, "sourceless")
    conn = db._connect()
    try:
        with conn:
            conn.execute("INSERT INTO series (name, created_at) VALUES ('Dead', '2026-01-01T00:00:00')")
    finally:
        conn.close()
    result = db.purge_orphans()
    assert result["series_deleted"] == 1
    assert result["episodes_deleted"] == 1
    assert _episode_count(db) == 1


def test_episodes_with_sources_are_untouched(db):
    pid, sid = _healthy_series(db)
    for n in (1, 2):
        db.add_episode_source(db.add_episode(sid, 1, n, f"e{n}"), pid, f"e{n}", "mp4")
    assert db.purge_orphans()["episodes_deleted"] == 0
    assert _episode_count(db) == 2
