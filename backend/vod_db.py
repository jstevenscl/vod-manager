"""
VOD pool database — canonical Movies/TV Shows library, provider sources, and
smart category placements.

Design: content lives in a flat pool (movies, series/episodes), deduped from
whichever real providers offer it. Categories are our own curated/smart
labels, not provider-supplied ones. A single pool item can be placed into
multiple categories; since Dispatcharr's XC ingestion collapses same-account
entries that share the same (name, year), each placement beyond the first is
exported with an invisible zero-width-space marker appended to the name so
it lands as its own distinct catalog entry in Dispatcharr while still
resolving back to the same real provider source.
"""

from contextlib import contextmanager
import datetime
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path

from config import (
    DATA_DIR, get_config, get_duplicate_finder_auto_merge_tmdb,
    get_duplicate_finder_quality_prefix_matching, get_enabled_languages, get_primary_language,
    get_refresh_settings, get_stream_priority_mode, get_vod_xc_account_id,
)
from secrets_util import decrypt_value, encrypt_value, is_encrypted

logger = logging.getLogger(__name__)

DB_PATH = DATA_DIR / "vod_db.sqlite"

# Offset export stream_ids well clear of any real provider's own ID range.
_EXPORT_STREAM_ID_BASE = 900_000_000
_SERIES_EXPORT_BASE = 910_000_000
_EPISODE_EXPORT_BASE = 920_000_000
_ZW_MARKER = "​"


def _connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    # WAL mode lets readers/writers proceed without blocking each other —
    # needed once something (e.g. a Plex library import) writes a real batch
    # while the background enrichment scheduler is also writing continuously;
    # under the default rollback-journal mode that contention raised "database
    # is locked". timeout=60 (raised from 30 2026-09-15, live-tested against a
    # real ~750MB/160k-row catalog under worst-case concurrent load -- full
    # multi-provider bulk import+enrich running at once plus manual /enrich/
    # calls) gives brief contention more room to retry instead of failing
    # immediately; this is a mitigation, not a fix -- see the _WRITE_LOCK
    # audit note near that lock's definition for the actual remaining gap
    # (many write functions, including the highest-frequency ones --
    # upsert_movie/upsert_series -- still don't participate in it).
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False, timeout=60.0)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    conn = _connect()
    try:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS providers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            base_url TEXT NOT NULL,
            username TEXT NOT NULL,
            password TEXT NOT NULL,
            max_streams INTEGER NOT NULL DEFAULT 0,
            is_active INTEGER NOT NULL DEFAULT 1,
            priority INTEGER NOT NULL DEFAULT 0,
            dispatcharr_profile_id INTEGER,
            dispatcharr_live_account_id INTEGER,
            shared_connection_limit INTEGER,
            provider_type TEXT NOT NULL DEFAULT 'xc',
            auto_create_categories INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT
        );

        CREATE TABLE IF NOT EXISTS movies (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            year INTEGER,
            tmdb_id TEXT,
            imdb_id TEXT,
            genre TEXT,
            description TEXT,
            duration_secs INTEGER,
            poster_url TEXT,
            cast_list TEXT,
            director TEXT,
            country TEXT,
            rating TEXT,
            release_date TEXT,
            is_adult INTEGER NOT NULL DEFAULT 0,
            is_adult_manual INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT,
            last_enriched_at TEXT,
            stream_blocked INTEGER NOT NULL DEFAULT 0,
            stream_blocked_at TEXT
        );

        CREATE TABLE IF NOT EXISTS movie_sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            movie_id INTEGER NOT NULL REFERENCES movies(id) ON DELETE CASCADE,
            provider_id INTEGER NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
            provider_stream_id TEXT NOT NULL,
            container_extension TEXT NOT NULL DEFAULT 'mp4',
            provider_category_name TEXT,
            plex_rating_key TEXT,
            bitrate INTEGER,
            raw_name TEXT,
            added_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            UNIQUE(provider_id, provider_stream_id)
        );

        CREATE TABLE IF NOT EXISTS series (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            year INTEGER,
            tmdb_id TEXT,
            imdb_id TEXT,
            genre TEXT,
            description TEXT,
            poster_url TEXT,
            cast_list TEXT,
            director TEXT,
            country TEXT,
            rating TEXT,
            release_date TEXT,
            is_adult INTEGER NOT NULL DEFAULT 0,
            is_adult_manual INTEGER NOT NULL DEFAULT 0,
            import_provider_id INTEGER REFERENCES providers(id) ON DELETE SET NULL,
            import_provider_series_id TEXT,
            provider_category_name TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT,
            last_enriched_at TEXT
        );

        CREATE TABLE IF NOT EXISTS episodes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            series_id INTEGER NOT NULL REFERENCES series(id) ON DELETE CASCADE,
            season_number INTEGER NOT NULL,
            episode_number INTEGER NOT NULL,
            name TEXT NOT NULL,
            description TEXT,
            duration_secs INTEGER,
            created_at TEXT NOT NULL,
            updated_at TEXT
        );

        CREATE TABLE IF NOT EXISTS episode_sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            episode_id INTEGER NOT NULL REFERENCES episodes(id) ON DELETE CASCADE,
            provider_id INTEGER NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
            provider_stream_id TEXT NOT NULL,
            container_extension TEXT NOT NULL DEFAULT 'mp4',
            provider_category_name TEXT,
            plex_rating_key TEXT,
            bitrate INTEGER,
            raw_name TEXT,
            added_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            UNIQUE(provider_id, provider_stream_id)
        );

        -- Multi-provider support for series, mirroring movie_sources --
        -- series.import_provider_id/import_provider_series_id (above) stay
        -- as the "primary"/originally-matched provider for backward compat
        -- (existing code, existing UI), but a second (or third...) provider
        -- matching the same series now gets its own row here instead of
        -- being silently discarded -- enrich_series loops over every row
        -- here to pull episodes from every matching provider.
        CREATE TABLE IF NOT EXISTS series_sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            series_id INTEGER NOT NULL REFERENCES series(id) ON DELETE CASCADE,
            provider_id INTEGER NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
            provider_series_id TEXT NOT NULL,
            provider_category_name TEXT,
            raw_name TEXT,
            consecutive_failures INTEGER NOT NULL DEFAULT 0,
            last_failed_at TEXT,
            added_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            UNIQUE(provider_id, provider_series_id)
        );

        CREATE TABLE IF NOT EXISTS categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            content_type TEXT NOT NULL CHECK(content_type IN ('movie', 'series')),
            is_smart INTEGER NOT NULL DEFAULT 0,
            rule_json TEXT,
            sync_source TEXT,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            UNIQUE(name, content_type)
        );

        CREATE TABLE IF NOT EXISTS metadata_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            content_type TEXT NOT NULL CHECK(content_type IN ('movie', 'series', 'both')),
            field TEXT NOT NULL,
            pattern TEXT NOT NULL,
            replacement TEXT NOT NULL DEFAULT '',
            is_active INTEGER NOT NULL DEFAULT 1,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS movie_category_placements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            movie_id INTEGER NOT NULL REFERENCES movies(id) ON DELETE CASCADE,
            category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
            export_stream_id INTEGER NOT NULL UNIQUE,
            name_suffix TEXT NOT NULL DEFAULT '',
            UNIQUE(movie_id, category_id)
        );

        CREATE TABLE IF NOT EXISTS series_category_placements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            series_id INTEGER NOT NULL REFERENCES series(id) ON DELETE CASCADE,
            category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
            export_series_id INTEGER NOT NULL UNIQUE,
            name_suffix TEXT NOT NULL DEFAULT '',
            UNIQUE(series_id, category_id)
        );

        CREATE TABLE IF NOT EXISTS xc_clients (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            label TEXT NOT NULL,
            username TEXT NOT NULL UNIQUE,
            password TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            ip_allowlist TEXT,
            created_at TEXT NOT NULL,
            last_seen_at TEXT,
            last_seen_ip TEXT
        );

        CREATE TABLE IF NOT EXISTS dispatcharr_connections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            label TEXT NOT NULL,
            url TEXT NOT NULL,
            token TEXT NOT NULL,
            vod_relay_account_id INTEGER,
            created_at TEXT NOT NULL
        );

        -- Library-source TMDB match decisions (see library_matcher.py). match_key
        -- is the file's relative path for movies and the series folder for TV,
        -- so a show resolves once. query is "title|year" as parsed -- if the
        -- path is renamed the stored auto decision no longer applies and is
        -- redone. source='manual' rows (a human's pick) are never overwritten
        -- by a rescan.
        CREATE TABLE IF NOT EXISTS library_matches (
            provider_id INTEGER NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
            match_key TEXT NOT NULL,
            kind TEXT NOT NULL,
            status TEXT NOT NULL,
            tmdb_id TEXT,
            title TEXT,
            year INTEGER,
            confidence TEXT,
            reason TEXT,
            candidates_json TEXT,
            query TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'auto',
            updated_at TEXT NOT NULL,
            PRIMARY KEY (provider_id, match_key, kind)
        );

        CREATE TABLE IF NOT EXISTS provider_live_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider_id INTEGER NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
            dispatcharr_connection_id INTEGER NOT NULL REFERENCES dispatcharr_connections(id) ON DELETE CASCADE,
            dispatcharr_account_id INTEGER NOT NULL,
            dispatcharr_profile_id INTEGER,
            UNIQUE(provider_id, dispatcharr_connection_id)
        );

        -- Native multi-account-per-provider support (vod_manager-4dh): one
        -- provider entry can hold several separate real upstream logins
        -- (Dispatcharr calls these M3U "profiles" under one account -- a
        -- provider selling "5x1" single-connection accounts, for example),
        -- shown/managed as one thing instead of the old workaround of
        -- manually splitting into N separate provider rows. XC-only --
        -- Plex/Emby/Jellyfin have no equivalent multi-login concept.
        -- Deliberately NO aggregate/summed limit anywhere in this table or
        -- providers.shared_connection_limit when sub-accounts exist --
        -- confirmed live by reading Dispatcharr's own source
        -- (apps/channels/models.py Channel.get_stream(),
        -- apps/m3u/connection_pool.py) that IT tracks capacity
        -- independently per profile with automatic failover to the next
        -- profile when one is full, and never has an account-level total.
        -- xc_server's capacity/credential-selection logic mirrors that
        -- exactly: try each active sub-account in sort_order, first one
        -- with a free max_streams slot wins.
        CREATE TABLE IF NOT EXISTS provider_sub_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider_id INTEGER NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
            label TEXT NOT NULL,
            username TEXT NOT NULL,
            password TEXT NOT NULL,
            max_streams INTEGER NOT NULL DEFAULT 0,
            is_active INTEGER NOT NULL DEFAULT 1,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );

        -- Sub-account equivalent of provider_live_accounts -- a separate
        -- table rather than adding a nullable sub_account_id column to
        -- provider_live_accounts and reworking its UNIQUE constraint,
        -- since SQLite can't alter an existing constraint in place without
        -- a full table rebuild (see _migrate_category_name_uniqueness for
        -- what that costs) and this table is already in real use.
        CREATE TABLE IF NOT EXISTS provider_sub_account_live_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sub_account_id INTEGER NOT NULL REFERENCES provider_sub_accounts(id) ON DELETE CASCADE,
            dispatcharr_connection_id INTEGER NOT NULL REFERENCES dispatcharr_connections(id) ON DELETE CASCADE,
            dispatcharr_account_id INTEGER NOT NULL,
            dispatcharr_profile_id INTEGER,
            UNIQUE(sub_account_id, dispatcharr_connection_id)
        );

        CREATE TABLE IF NOT EXISTS provider_sync_profiles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider_id INTEGER NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
            dispatcharr_connection_id INTEGER NOT NULL REFERENCES dispatcharr_connections(id) ON DELETE CASCADE,
            dispatcharr_profile_id INTEGER NOT NULL,
            UNIQUE(provider_id, dispatcharr_connection_id)
        );

        CREATE TABLE IF NOT EXISTS duplicate_ignores (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            content_type TEXT NOT NULL,
            signature TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(content_type, signature)
        );

        -- Phase 2 DVR scheduling. channel_id is required for a new profile
        -- (see vod_routes.create_recording_profile) -- scheduling goes
        -- through dispatcharr_dvr_client.schedule_channel_recordings
        -- (channel-scoped EPG search + a direct Recording per airing), not
        -- Dispatcharr's own Series Rules feature, which is confirmed broken
        -- for channel-scoped matching (dispatch-test v0.27.2 and v0.28.2,
        -- 2026-07-26). tvg_id is still stored -- unused for scheduling now,
        -- but still the key match_recording_profiles uses to route a
        -- completed recording back to the profile(s) that scheduled it.
        CREATE TABLE IF NOT EXISTS dvr_recording_profiles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider_id INTEGER NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
            label TEXT NOT NULL,
            tvg_id TEXT,
            title TEXT NOT NULL,
            title_mode TEXT NOT NULL DEFAULT 'exact',
            description TEXT,
            description_mode TEXT NOT NULL DEFAULT 'contains',
            mode TEXT NOT NULL DEFAULT 'all',
            channel_id INTEGER,
            target_movie_category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
            target_series_category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL
        );

        -- Who has a given DVR-recorded item in their own portal Library --
        -- many-to-many, deliberately separate from movie_sources.
        -- recording_profile_id/dispatcharr_user_id (which stay as informal
        -- "who/what originally created this source" info, unchanged).
        -- Needed because a single physical recording can legitimately be
        -- shared: two people can each have their own recording profile
        -- matching the very same airing (match_recording_profiles' own
        -- docstring already documented this "fan-out" for category
        -- placement), or one person can schedule something another person
        -- already has. Real requirement from the user, 2026-07-28: if Bill
        -- schedules something Emby already recorded, Bill should see it in
        -- his own Library too (attached to the SAME file, not a duplicate
        -- recording) -- and if Emby then removes it from her Library, it
        -- must disappear from HER Library only, not Bill's, and the
        -- underlying file must only actually be deleted from disk once
        -- EVERY owner has removed it (see remove_movie_library_owner /
        -- remove_episode_library_owner). ON DELETE CASCADE so deleting the
        -- source row itself (e.g. the admin's own hard delete) cleans these
        -- up automatically rather than leaving orphans.
        CREATE TABLE IF NOT EXISTS movie_source_owners (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            movie_source_id INTEGER NOT NULL REFERENCES movie_sources(id) ON DELETE CASCADE,
            dispatcharr_user_id INTEGER NOT NULL,
            added_at TEXT NOT NULL,
            UNIQUE(movie_source_id, dispatcharr_user_id)
        );

        CREATE TABLE IF NOT EXISTS episode_source_owners (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            episode_source_id INTEGER NOT NULL REFERENCES episode_sources(id) ON DELETE CASCADE,
            dispatcharr_user_id INTEGER NOT NULL,
            added_at TEXT NOT NULL,
            UNIQUE(episode_source_id, dispatcharr_user_id)
        );

        -- Closes the one remaining gap in the shared-ownership model: Bill
        -- scheduling something Emby's recording of is STILL IN PROGRESS (no
        -- movie_sources/episode_sources row exists yet to attach him to --
        -- attach_portal_user_to_existing_recording can only work once one
        -- does). Rather than PATCHing Dispatcharr's own Recording object
        -- (untested against a live instance, real risk of malforming
        -- someone's actual in-progress recording), this is purely local:
        -- portal_schedule_single stores a claim keyed by the same
        -- (provider, channel, identity) triple find_existing_recording
        -- already uses to find the match in the first place, and
        -- dispatcharr_dvr_importer consumes (reads + deletes) any matching
        -- claims the moment that exact recording actually imports, adding
        -- each claimant as an owner alongside whoever the normal
        -- attribution pass already found. Real requirement from the user,
        -- 2026-07-28. identity_key is dispatcharr_dvr_client.
        -- episode_identity_key's own output -- see its docstring for what
        -- it folds in (season/episode, or onscreen_episode, or sub_title,
        -- or failing all of those the airing's own start/end time).
        CREATE TABLE IF NOT EXISTS pending_recording_claims (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider_id INTEGER NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
            channel_id INTEGER NOT NULL,
            identity_key TEXT NOT NULL,
            dispatcharr_user_id INTEGER NOT NULL,
            created_at TEXT NOT NULL
        );

        -- Dedup for notifications.notify_quota_threshold -- one row per
        -- (person, threshold) they've already been warned about, so the
        -- importer's per-pass quota check doesn't re-email them every
        -- single import cycle. dispatcharr_dvr_importer clears a person's
        -- rows for any threshold their CURRENT usage no longer meets before
        -- checking for new ones, so dropping back under 90% and crossing it
        -- again later re-fires that warning -- this only suppresses
        -- re-sending while they're continuously still at/above a threshold
        -- already warned about.
        CREATE TABLE IF NOT EXISTS quota_warnings_sent (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider_id INTEGER NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
            dispatcharr_user_id INTEGER NOT NULL,
            threshold_pct INTEGER NOT NULL,
            sent_at TEXT NOT NULL,
            UNIQUE(provider_id, dispatcharr_user_id, threshold_pct)
        );

        -- Per-person DVR resource limits, one row per (DVR provider, real
        -- Dispatcharr login user) -- both the stream-concurrency reserve and
        -- the disk quota live together since they're conceptually "this
        -- person's DVR allowance," confirmed 2026-07-26 that Dispatcharr's
        -- own real login Users (apps/accounts/models.py, User.stream_limit)
        -- are never checked for DVR recordings at all (only for authenticated
        -- live/VOD viewing sessions) -- so this is VOD Manager's own,
        -- necessarily predictive, best-effort enforcement, not something
        -- Dispatcharr does for us. dispatcharr_user_id is intentionally not a
        -- local FK -- the person themselves lives in Dispatcharr, VOD Manager
        -- only tracks the limit assigned to them. Opt-in: a person with no
        -- row here has no DVR limit enforced at all.
        CREATE TABLE IF NOT EXISTS dvr_user_limits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider_id INTEGER NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
            dispatcharr_user_id INTEGER NOT NULL,
            dispatcharr_username TEXT NOT NULL,
            stream_reserve INTEGER NOT NULL DEFAULT 0,
            disk_quota_bytes INTEGER,
            retention_max_age_days INTEGER,
            retention_max_episodes_per_show INTEGER,
            created_at TEXT NOT NULL,
            UNIQUE(provider_id, dispatcharr_user_id)
        );

        -- Turns Dispatcharr's real-time-only VOD connection stats (GET
        -- /proxy/stats/, confirmed live 2026-07-27 it carries a real
        -- per-person user_id on every active VOD connection, but
        -- Dispatcharr itself never persists it once the connection ends)
        -- into VOD Manager's own history -- see dispatcharr_dvr_importer.
        -- poll_watch_sessions, which upserts/closes these rows every poll.
        -- client_id is Dispatcharr's own per-connection identifier
        -- (confirmed live it's timestamp-prefixed, e.g.
        -- "vod_1785120140964_6853"), reused as the session key here rather
        -- than inventing a new one. Not DVR-specific -- covers any VOD
        -- content served through a connection's relay, DVR-recorded or
        -- not. dispatcharr_user_id is intentionally not a local FK, same
        -- reasoning as dvr_user_limits above.
        CREATE TABLE IF NOT EXISTS watch_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            dispatcharr_connection_id INTEGER NOT NULL REFERENCES dispatcharr_connections(id) ON DELETE CASCADE,
            client_id TEXT NOT NULL,
            dispatcharr_user_id INTEGER,
            dispatcharr_username TEXT,
            content_type TEXT,
            content_name TEXT,
            content_uuid TEXT,
            client_ip TEXT,
            bytes_sent INTEGER NOT NULL DEFAULT 0,
            position_seconds REAL,
            started_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            ended_at TEXT,
            UNIQUE(dispatcharr_connection_id, client_id)
        );

        -- The DVR Library's missing-episode view's "not found anywhere"
        -- outcome: a canonical (TMDB) episode that's neither already in the
        -- pool (find_pool_backfill_match) nor findable via an unscoped EPG
        -- title search. Per the user's own explicit request, 2026-07-27:
        -- "post it somewhere an admin can see on the backend" instead of
        -- the attempt silently vanishing -- an admin can then go look for
        -- it manually (Plex/Emby/Jellyfin, a different EPG source, etc.).
        -- One row per (series, season, episode); re-checking an already-
        -- flagged episode just refreshes checked_at rather than
        -- duplicating the row.
        CREATE TABLE IF NOT EXISTS dvr_unresolved_missing_episodes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            series_id INTEGER NOT NULL REFERENCES series(id) ON DELETE CASCADE,
            season_number INTEGER NOT NULL,
            episode_number INTEGER NOT NULL,
            episode_name TEXT,
            checked_at TEXT NOT NULL,
            UNIQUE(series_id, season_number, episode_number)
        );

        -- A DVR recording Dispatcharr scheduled, actually attempted, and
        -- genuinely failed (see dispatcharr_dvr_client.list_failed_recordings'
        -- docstring for the exact failure signature) -- Dispatcharr itself
        -- never retries these, so dispatcharr_dvr_importer.
        -- reschedule_failed_recordings is what looks for the same episode's
        -- next airing on any channel and schedules that instead. One row per
        -- (provider, Dispatcharr recording id): outcome 'unresolved' is
        -- re-attempted every poll cycle (a new EPG entry can enter the 7-day
        -- search horizon as time passes, same reason rescan_recording_profiles
        -- itself re-runs every cycle); outcome 'rescheduled' is done and never
        -- touched again. dispatcharr_recording_id is intentionally not a
        -- local FK -- the Recording lives in Dispatcharr, not here.
        CREATE TABLE IF NOT EXISTS dvr_recording_failures (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider_id INTEGER NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
            dispatcharr_recording_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            season_number INTEGER,
            episode_number INTEGER,
            original_channel_id INTEGER,
            interrupted_reason TEXT,
            outcome TEXT NOT NULL,
            replacement_channel_id INTEGER,
            detected_at TEXT NOT NULL,
            UNIQUE(provider_id, dispatcharr_recording_id)
        );

        -- End-user self-service DVR portal login (backend/portal_auth.py,
        -- backend/portal_routes.py) -- deliberately a separate credential
        -- system from both the admin login (config.py's auth_username/
        -- auth_hash) and Dispatcharr's own login, so a portal account being
        -- compromised never exposes admin access or a real Dispatcharr
        -- password. One row per (DVR provider, real Dispatcharr login
        -- user); admin-provisioned only, no self-registration.
        -- dispatcharr_user_id is intentionally not a local FK, same
        -- reasoning as dvr_user_limits below -- the person lives in
        -- Dispatcharr. TOTP MFA is mandatory: totp_secret stays NULL
        -- (totp_enabled 0) until the account's first login completes
        -- enrollment; totp_secret is Fernet-encrypted at rest via
        -- secrets_util, same as every other stored secret in this app.
        CREATE TABLE IF NOT EXISTS portal_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider_id INTEGER NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
            dispatcharr_user_id INTEGER NOT NULL,
            username TEXT NOT NULL UNIQUE,
            password_salt TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            totp_secret TEXT,
            totp_enabled INTEGER NOT NULL DEFAULT 0,
            totp_last_counter INTEGER,
            created_at TEXT NOT NULL,
            UNIQUE(provider_id, dispatcharr_user_id)
        );

        -- Real user request 2026-07-31: a failed playback attempt (every
        -- source exhausted, or a mid-stream relay crash) only ever showed up
        -- in the raw application log -- no way to notice "this user's
        -- stream just failed" without tailing logs. attempts is a JSON list
        -- of {provider, error} for every source tried, not just the last
        -- one, so an admin can tell "every provider is down" from "only
        -- this one flaky provider keeps failing." Deliberately no FK to
        -- movies/series -- a failure for something since renamed/deleted
        -- should still show what it was at the time, not vanish or point at
        -- the wrong row. Pruned to the most recent 500 rows on insert (see
        -- log_stream_failure) -- diagnostic history, not permanent record.
        CREATE TABLE IF NOT EXISTS vod_stream_failures (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL,
            title TEXT NOT NULL,
            username TEXT,
            attempts TEXT NOT NULL,
            final_reason TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        -- TMDB returned 404 for an identity already stored on a pool item.
        -- Intentionally distinct from the no-id/ambiguous-id review queue
        -- (Metadata Review): the item has an explicit identity, but it's no
        -- longer valid upstream and needs a reviewer to correct or clear it.
        CREATE TABLE IF NOT EXISTS tmdb_lookup_failures (
            content_type TEXT NOT NULL CHECK(content_type IN ('movie','series')),
            item_id INTEGER NOT NULL,
            tmdb_id TEXT NOT NULL,
            last_error TEXT NOT NULL,
            first_failed_at TEXT NOT NULL,
            last_failed_at TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY(content_type, item_id)
        );

        -- Durable, administrative import audit.  This is deliberately a
        -- compact run summary rather than another catalog source of truth:
        -- removing a report never changes a movie, series, or source.
        CREATE TABLE IF NOT EXISTS catalog_sync_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider_id INTEGER REFERENCES providers(id) ON DELETE SET NULL,
            provider_name TEXT NOT NULL,
            provider_type TEXT NOT NULL,
            queued_at TEXT NOT NULL,
            started_at TEXT,
            finished_at TEXT,
            status TEXT NOT NULL DEFAULT 'running',
            summary_json TEXT NOT NULL DEFAULT '{}',
            error TEXT,
            created_at TEXT NOT NULL
        );

        -- Per-run snapshot of the catalog cards a sync added or changed (shown
        -- in Curation & Maintenance > Sync History). Report data only: deleting
        -- a run cascades to these rows and never touches the catalog itself.
        -- (Report format by @knmplace.)
        CREATE TABLE IF NOT EXISTS catalog_sync_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER NOT NULL REFERENCES catalog_sync_runs(id) ON DELETE CASCADE,
            content_type TEXT NOT NULL CHECK(content_type IN ('movie','series')),
            content_id INTEGER,
            title TEXT NOT NULL,
            year INTEGER,
            action TEXT NOT NULL,
            detail_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );

        -- Automatic name+year TMDB matching for items with no
        -- tmdb_id (tmdb_automatch). Only undecided outcomes are kept: 'ambiguous'
        -- shows in Metadata Review, 'unmatched' is retried after a while,
        -- 'reviewed' means a person settled it without an ID.
        CREATE TABLE IF NOT EXISTS tmdb_auto_match (
            content_type TEXT NOT NULL CHECK(content_type IN ('movie','series')),
            item_id INTEGER NOT NULL,
            status TEXT NOT NULL,
            reason TEXT,
            candidates_json TEXT,
            attempted_at TEXT NOT NULL,
            PRIMARY KEY(content_type, item_id)
        );

        CREATE INDEX IF NOT EXISTS idx_movies_name_year ON movies(name, year);
        CREATE INDEX IF NOT EXISTS idx_series_name_year ON series(name, year);
        -- list sync / enrichment / auto-merge look items up by tmdb_id one at a time;
        -- without these each lookup was a full table scan.
        CREATE INDEX IF NOT EXISTS idx_movies_tmdb_id ON movies(tmdb_id);
        CREATE INDEX IF NOT EXISTS idx_series_tmdb_id ON series(tmdb_id);
        CREATE INDEX IF NOT EXISTS idx_episodes_series_season_ep ON episodes(series_id, season_number, episode_number);
        -- SQLite never auto-indexes a foreign key column (only the referenced
        -- side's PRIMARY KEY gets one) -- movie_id/episode_id had no index of
        -- their own, only the unrelated (provider_id, provider_stream_id)
        -- UNIQUE constraint. Every _purge_if_sourceless_movie/episode call
        -- (delete_provider's cleanup loop runs one per affected item -- up to
        -- one per movie/episode a deleted provider ever touched) was a full
        -- table scan of movie_sources/episode_sources without these, turning
        -- a provider with a large catalog into a synchronous, unlogged,
        -- event-loop-blocking O(n*m) scan that looked like a hang.
        CREATE INDEX IF NOT EXISTS idx_movie_sources_movie_id ON movie_sources(movie_id);
        CREATE INDEX IF NOT EXISTS idx_episode_sources_episode_id ON episode_sources(episode_id);
        CREATE INDEX IF NOT EXISTS idx_series_sources_series_id ON series_sources(series_id);
        CREATE INDEX IF NOT EXISTS idx_dvr_recording_profiles_provider_id ON dvr_recording_profiles(provider_id);
        CREATE INDEX IF NOT EXISTS idx_dvr_user_limits_provider_id ON dvr_user_limits(provider_id);
        CREATE INDEX IF NOT EXISTS idx_watch_sessions_connection_open ON watch_sessions(dispatcharr_connection_id, ended_at);
        CREATE INDEX IF NOT EXISTS idx_watch_sessions_user ON watch_sessions(dispatcharr_user_id);
        CREATE INDEX IF NOT EXISTS idx_portal_accounts_provider_id ON portal_accounts(provider_id);
        CREATE INDEX IF NOT EXISTS idx_dvr_recording_failures_provider_id ON dvr_recording_failures(provider_id);
        CREATE INDEX IF NOT EXISTS idx_vod_stream_failures_created_at ON vod_stream_failures(created_at);
        CREATE INDEX IF NOT EXISTS idx_tmdb_lookup_failures_type_time ON tmdb_lookup_failures(content_type, last_failed_at);
        CREATE INDEX IF NOT EXISTS idx_catalog_sync_runs_created_at ON catalog_sync_runs(created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_catalog_sync_events_run_id ON catalog_sync_events(run_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_provider_sub_accounts_provider_id ON provider_sub_accounts(provider_id);
        CREATE INDEX IF NOT EXISTS idx_provider_sub_account_live_accounts_sub_account_id ON provider_sub_account_live_accounts(sub_account_id);
        CREATE INDEX IF NOT EXISTS idx_movie_source_owners_source_id ON movie_source_owners(movie_source_id);
        CREATE INDEX IF NOT EXISTS idx_movie_source_owners_user_id ON movie_source_owners(dispatcharr_user_id);
        CREATE INDEX IF NOT EXISTS idx_episode_source_owners_source_id ON episode_source_owners(episode_source_id);
        CREATE INDEX IF NOT EXISTS idx_episode_source_owners_user_id ON episode_source_owners(dispatcharr_user_id);
        CREATE INDEX IF NOT EXISTS idx_pending_recording_claims_lookup
            ON pending_recording_claims(provider_id, channel_id, identity_key);
        CREATE INDEX IF NOT EXISTS idx_quota_warnings_sent_lookup
            ON quota_warnings_sent(provider_id, dispatcharr_user_id);
    """)
        _commit_with_retry(conn)
        _migrate(conn)
        _install_review_queue_cleanup(conn)
        _migrate_category_name_uniqueness(conn)
        _backfill_source_owners(conn)
        backfill_series_sources()
        # dispatcharr_connection_id only exists on `providers` from here on (it's
        # an ALTER TABLE in _migrate, not a base column -- providers predates
        # DVR support) -- this index has to wait until after that call on a
        # genuinely fresh database, not live in the executescript above with the
        # rest of the schema.
        conn.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_providers_one_dvr_per_connection
            ON providers(dispatcharr_connection_id) WHERE provider_type='dispatcharr_dvr'
    """)
        # Same reasoning as the index above -- recording_profile_id/
        # dispatcharr_user_id are ALSO ALTER-added migration columns on
        # movie_sources/episode_sources, not base columns, so these have to
        # wait until after _migrate() too. Real bug found live 2026-07-29: these
        # 4 lines originally sat in the executescript block above (alongside
        # base-column indexes), which crashed init_db() outright on any
        # genuinely fresh database with "no such column: recording_profile_id"
        # -- never caught earlier because every test this session ran against a
        # copy of the already-migrated live DB, never a truly fresh install.
        # Without these, _backfill_source_owners' filtered scans/joins over
        # movie_sources/episode_sources (which can genuinely run into the
        # millions of rows across every provider, not just DVR -- confirmed
        # live 2026-07-28: 1.89M episode_sources rows, mostly ordinary catalog
        # content with these columns always NULL) degrade to full table scans
        # -- measured live at ~30s PER query on a real DB this size.
        conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_movie_sources_recording_profile_id ON movie_sources(recording_profile_id);
    """)
        conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_movie_sources_dispatcharr_user_id ON movie_sources(dispatcharr_user_id);
    """)
        conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_episode_sources_recording_profile_id ON episode_sources(recording_profile_id);
    """)
        conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_episode_sources_dispatcharr_user_id ON episode_sources(dispatcharr_user_id);
    """)
        _commit_with_retry(conn)
        _migrate_primary_dispatcharr_connection(conn)
        _migrate_encrypt_plaintext_credentials(conn)
        _migrate_legacy_catchall_categories(conn)
        _seed_default_categories(conn)
        conn.close()
    finally:
        conn.close()


def _install_review_queue_cleanup(conn: sqlite3.Connection) -> None:
    """Keep persisted auto-match decisions scoped to active unresolved rows.

    ``tmdb_auto_match`` deliberately has a polymorphic key rather than a
    foreign key, so database triggers own its lifecycle for every write path,
    including import-time archives and merges that do not call the review API.
    The one-time DELETE also repairs stale rows created before these triggers
    existed.
    """
    conn.executescript("""
        CREATE TRIGGER IF NOT EXISTS cleanup_movie_auto_match_after_update
        AFTER UPDATE OF review_excluded, tmdb_id ON movies
        WHEN NEW.review_excluded=1 OR NEW.tmdb_id IS NOT NULL
        BEGIN
            DELETE FROM tmdb_auto_match WHERE content_type='movie' AND item_id=NEW.id;
        END;
        CREATE TRIGGER IF NOT EXISTS cleanup_series_auto_match_after_update
        AFTER UPDATE OF review_excluded, tmdb_id ON series
        WHEN NEW.review_excluded=1 OR NEW.tmdb_id IS NOT NULL
        BEGIN
            DELETE FROM tmdb_auto_match WHERE content_type='series' AND item_id=NEW.id;
        END;
        CREATE TRIGGER IF NOT EXISTS cleanup_movie_auto_match_after_delete
        AFTER DELETE ON movies
        BEGIN
            DELETE FROM tmdb_auto_match WHERE content_type='movie' AND item_id=OLD.id;
        END;
        CREATE TRIGGER IF NOT EXISTS cleanup_series_auto_match_after_delete
        AFTER DELETE ON series
        BEGIN
            DELETE FROM tmdb_auto_match WHERE content_type='series' AND item_id=OLD.id;
        END;
    """)
    conn.execute("""
        DELETE FROM tmdb_auto_match
        WHERE (content_type='movie' AND NOT EXISTS (
                   SELECT 1 FROM movies m WHERE m.id=tmdb_auto_match.item_id
                     AND m.review_excluded=0 AND m.tmdb_id IS NULL))
           OR (content_type='series' AND NOT EXISTS (
                   SELECT 1 FROM series s WHERE s.id=tmdb_auto_match.item_id
                     AND s.review_excluded=0 AND s.tmdb_id IS NULL))
    """)


def _migrate_category_name_uniqueness(conn: sqlite3.Connection) -> None:
    """categories.name was originally a single-column UNIQUE constraint,
    which blocks a name like "Kids" or "Documentary" from ever existing as
    both a movie category and a series category at once -- a real
    limitation hit live 2026-07-29: Pink's provider auto-create-categories
    created "Kids" (movie) fine, then hit IntegrityError trying to create
    "Kids" (series), even though every application-level lookup
    (upsert_category, get_category_by_name) already scopes correctly by
    (name, content_type) and expected this to work. SQLite can't ALTER a
    UNIQUE constraint in place, so this recreates the table -- the first
    table-recreation migration in this codebase; every other migration so
    far (see _migrate above) is a plain ALTER TABLE ADD COLUMN, which can
    only add columns, not loosen an existing constraint. Runs immediately
    after _migrate(conn) so every categories.* column _migrate can add
    already exists by the time this copies the table -- and before
    _migrate_legacy_catchall_categories/_seed_default_categories, which
    both write to categories and should see the fixed schema."""
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='categories'").fetchone()
    if not row or "UNIQUE(name, content_type)" in (row["sql"] or ""):
        return  # fresh DB already has the new schema, or already migrated
    conn.commit()  # PRAGMA foreign_keys is a no-op inside a pending transaction
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.executescript("""
        BEGIN;
        CREATE TABLE categories_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            content_type TEXT NOT NULL CHECK(content_type IN ('movie', 'series')),
            is_smart INTEGER NOT NULL DEFAULT 0,
            rule_json TEXT,
            sync_source TEXT,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            ai_description TEXT,
            is_active INTEGER NOT NULL DEFAULT 1,
            schedule_start_mmdd TEXT,
            schedule_end_mmdd TEXT,
            schedule_interval_seconds INTEGER,
            last_evaluated_at TEXT,
            use_ai_evaluation INTEGER NOT NULL DEFAULT 0,
            UNIQUE(name, content_type)
        );
        INSERT INTO categories_new (id, name, content_type, is_smart, rule_json, sync_source, sort_order,
                                     created_at, ai_description, is_active, schedule_start_mmdd, schedule_end_mmdd,
                                     schedule_interval_seconds, last_evaluated_at, use_ai_evaluation)
        SELECT id, name, content_type, is_smart, rule_json, sync_source, sort_order,
               created_at, ai_description, is_active, schedule_start_mmdd, schedule_end_mmdd,
               schedule_interval_seconds, last_evaluated_at, use_ai_evaluation
        FROM categories;
        DROP TABLE categories;
        ALTER TABLE categories_new RENAME TO categories;
        COMMIT;
    """)
    fk_check = conn.execute("PRAGMA foreign_key_check").fetchall()
    conn.execute("PRAGMA foreign_keys=ON")
    if fk_check:
        raise RuntimeError(f"category name-uniqueness migration left dangling foreign key rows: {[dict(r) for r in fk_check]}")
    logger.info("[vod_db] migrated categories.name to a (name, content_type) composite unique constraint")


def _migrate_legacy_catchall_categories(conn: sqlite3.Connection) -> None:
    """One-time (but idempotent -- safe every startup): rewrites any smart
    category whose rule_json is functionally match-everything but predates
    the match_all convention -- a single condition {"field": "name", "op":
    "contains", "value": ""} always matches, since every string contains the
    empty string -- into the real match_all shape.

    Found live 2026-07-29 against a real production DB: its own "All
    Movies"/"All TV Shows" rows were created by an older version using
    exactly this pattern, before match_all existed. Two real consequences
    of leaving it unmigrated: (1) list_catchall_category_ids -- which the
    periodic catch-all sweep (vod_importer.refresh_catchall_categories) uses
    to find what to auto re-evaluate -- only ever recognizes match_all, so
    this category silently never got automatically kept current, only ever
    updating on a manual "Evaluate rule now" click; this is very likely a
    real contributor to "items aren't making it into All Movies" reports,
    not just the seeding regression _seed_default_categories' own docstring
    covers. (2) _seed_default_categories' match_all-only check (before this
    migration existed) didn't recognize this row as an existing catch-all
    either, and tried to INSERT a second category with the same name --
    reproduced live as a categories.name UNIQUE constraint crash that took
    the whole app down on startup. Migrating the existing row in place
    (same id, same placements, nothing re-imported) fixes both at the root
    instead of teaching every downstream check about this one legacy shape.

    exclude_adult is deliberately left OFF: the legacy rule matched
    literally everything including adult content, and this migration must
    not silently remove already-visible items from an admin's export --
    changing what's included is a decision for the admin, not a migration."""
    import json
    rows = conn.execute("SELECT id, rule_json FROM categories WHERE is_smart=1 AND rule_json IS NOT NULL").fetchall()
    for r in rows:
        try:
            rule = json.loads(r["rule_json"])
        except (ValueError, TypeError):
            continue
        if rule.get("match_all"):
            continue
        conditions = rule.get("conditions") or []
        is_legacy_match_all = (
            len(conditions) == 1
            and conditions[0].get("field") == "name"
            and conditions[0].get("op") == "contains"
            and conditions[0].get("value") == ""
        )
        if not is_legacy_match_all:
            continue
        conn.execute(
            "UPDATE categories SET rule_json=? WHERE id=?",
            (json.dumps({"match_all": True, "exclude_adult": False}), r["id"]),
        )
    _commit_with_retry(conn)


def _seed_default_categories(conn: sqlite3.Connection) -> None:
    """Runs on every startup (cheap -- one COUNT-ish scan per content_type),
    not just first-run: an empty category list isn't just unfriendly, it's a
    hard blocker -- Dispatcharr's VOD refresh aborts entirely rather than
    sync when its get_vod_categories call comes back empty (it reads that as
    "something's wrong upstream", not "genuinely no categories configured
    yet"). Seed a smart catch-all per content type so an instance is never
    left in that broken state.

    Checks for an existing match_all category OR an existing category with
    the exact catch-all name, NOT "any category of this content_type" --
    real regression found live 2026-07-29: the earlier version's plain "any
    category already exists, skip" guard meant any install that had even ONE
    custom category before this catch-all feature shipped (i.e. almost
    every real install) permanently never got a catch-all seeded, silently,
    on every subsequent startup -- read by multiple users as "some
    movies/shows never make it into All Movies/All TV Shows" and "something
    changed in this version." Checking for match_all specifically makes this
    self-healing: an upgrader's very next restart seeds the missing
    catch-all instead of staying broken forever.

    The exact-name check is a separate, necessary safety net, NOT redundant
    with match_all: confirmed live against a real production DB (2026-07-29)
    that its "All Movies"/"All TV Shows" rows predate the match_all
    convention entirely -- created by an older version as ordinary smart
    categories with rule_json {"match": "all", "conditions": [{"field":
    "name", "op": "contains", "value": ""}]} (functionally match-everything,
    but not flagged match_all). Checking match_all alone against that real
    row shape doesn't find it, so this function would try to INSERT a
    second category with the identical name and crash the whole app on
    startup on categories.name's UNIQUE constraint -- confirmed by
    reproducing this exact crash against a real backup before this
    exact-name check was added.

    Defaults to excluding 18+ content (safer default for something created
    without the admin's explicit input) -- the first-run prompt lets them
    flip that per category afterward. Marked with match_all in rule_json
    (see _rule_matches) so the periodic catalog refresh can find and
    re-evaluate just these two, keeping them current as new content is
    imported, without making ordinary user-created smart categories
    auto-evaluate too."""
    import json
    for content_type, name in (("movie", "All Movies"), ("series", "All TV Shows")):
        rows = conn.execute(
            "SELECT rule_json FROM categories WHERE content_type=? AND is_smart=1 AND rule_json IS NOT NULL",
            (content_type,),
        ).fetchall()
        has_catchall = False
        for r in rows:
            try:
                if json.loads(r["rule_json"]).get("match_all"):
                    has_catchall = True
                    break
            except (ValueError, TypeError):
                continue
        if not has_catchall:
            has_catchall = conn.execute(
                "SELECT 1 FROM categories WHERE name=? AND content_type=?", (name, content_type),
            ).fetchone() is not None
        if has_catchall:
            continue
        conn.execute(
            "INSERT INTO categories (name, content_type, is_smart, rule_json, sort_order, created_at) VALUES (?,?,?,?,?,?)",
            (name, content_type, 1, json.dumps({"match_all": True, "exclude_adult": True}), 0, _now()),
        )
    _commit_with_retry(conn)


def _migrate_primary_dispatcharr_connection(conn: sqlite3.Connection) -> None:
    """One-time: dispatcharr_connections used to be a single implicit
    connection (config.py's get_config() + get_vod_xc_account_id()) rather
    than a real list. If nothing's been added to the new table yet but that
    old single connection is configured, carry it over as the first row so
    existing setups (already-connected Dispatcharr instances) keep working
    exactly as before without the user needing to redo anything -- including
    each provider's already-synced dispatcharr_profile_id (providers.
    dispatcharr_profile_id was also a single implicit value; carried into
    provider_sync_profiles for this same connection, or the next sync would
    have re-POSTed a duplicate profile instead of PATCHing the existing one)."""
    existing = conn.execute("SELECT COUNT(*) c FROM dispatcharr_connections").fetchone()["c"]
    if existing > 0:
        return
    url, token = get_config()
    if not url or not token:
        return
    cur = conn.execute(
        "INSERT INTO dispatcharr_connections (label, url, token, vod_relay_account_id, created_at) VALUES (?,?,?,?,?)",
        ("Primary", url, encrypt_value(token), get_vod_xc_account_id(), _now()),
    )
    connection_id = cur.lastrowid
    for row in conn.execute("SELECT id, dispatcharr_profile_id FROM providers WHERE dispatcharr_profile_id IS NOT NULL").fetchall():
        conn.execute(
            "INSERT INTO provider_sync_profiles (provider_id, dispatcharr_connection_id, dispatcharr_profile_id) VALUES (?,?,?)",
            (row["id"], connection_id, row["dispatcharr_profile_id"]),
        )
    _commit_with_retry(conn)


def _migrate_encrypt_plaintext_credentials(conn: sqlite3.Connection) -> None:
    """One-time upgrade: encrypt any provider password / Dispatcharr token /
    XC client secret that predates encrypt-at-rest support. Every read path
    already tolerates plaintext via decrypt_value's InvalidToken fallback,
    so this isn't required for correctness -- it's what actually closes the
    gap for installs that already have real credentials sitting in
    plaintext on disk, not just new ones going forward."""
    for table, column in (
        ("providers", "password"),
        ("dispatcharr_connections", "token"),
        ("xc_clients", "password"),
    ):
        rows = conn.execute(f"SELECT id, {column} FROM {table}").fetchall()
        migrated = 0
        for row in rows:
            value = row[column]
            if not value or is_encrypted(value):
                continue
            conn.execute(f"UPDATE {table} SET {column}=? WHERE id=?", (encrypt_value(value), row["id"]))
            migrated += 1
        if migrated:
            logger.info("[vod_db] encrypted %d pre-existing plaintext %s.%s value(s) at rest", migrated, table, column)
    _commit_with_retry(conn)


def _migrate(conn: sqlite3.Connection) -> None:
    """Add columns to pre-existing tables that predate them. CREATE TABLE IF
    NOT EXISTS above only helps fresh databases."""
    # An item the user removed from a category stays out of it even when a smart
    # rule / list sync would place it again; placing it by hand clears the entry.
    conn.execute("""CREATE TABLE IF NOT EXISTS category_exclusions (
        category_id  INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
        content_type TEXT NOT NULL,
        item_id      INTEGER NOT NULL,
        created_at   TEXT,
        PRIMARY KEY (category_id, content_type, item_id)
    )""")
    # Opt-in file downloads (see vod_downloader.py): one row per movie/episode
    # queued for download into the library folder.
    conn.execute("""CREATE TABLE IF NOT EXISTS download_jobs (
        id                 INTEGER PRIMARY KEY AUTOINCREMENT,
        kind               TEXT NOT NULL,           -- 'movie' | 'episode'
        item_id            INTEGER NOT NULL,
        source_id          INTEGER,                 -- exactly this source, or NULL = normal failover order
        prefer_provider_id INTEGER,                 -- try this provider first when source_id is NULL
        title              TEXT NOT NULL,
        preset             TEXT NOT NULL DEFAULT 'original',
        audio_languages    TEXT,                    -- NULL = follow the setting; 'all' or e.g. 'eng,jpn' overrides it
        status             TEXT NOT NULL DEFAULT 'queued',  -- queued|running|done|failed|cancelled
        note               TEXT,
        error              TEXT,
        bytes_done         INTEGER NOT NULL DEFAULT 0,
        total_bytes        INTEGER,
        progress           REAL NOT NULL DEFAULT 0,
        provider_name      TEXT,
        final_path         TEXT,
        final_size         INTEGER,
        next_try_at        REAL NOT NULL DEFAULT 0,
        created_at         TEXT NOT NULL,
        started_at         TEXT,
        finished_at        TEXT
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_download_jobs_status ON download_jobs(status)")
    # persistent notices (notices.py): stay until acknowledged.
    conn.execute("""CREATE TABLE IF NOT EXISTS notices (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        kind            TEXT NOT NULL,
        severity        TEXT NOT NULL DEFAULT 'info',   -- info|warn|error
        title           TEXT NOT NULL,
        body            TEXT,
        job_id          INTEGER,
        created_at      TEXT NOT NULL,
        acknowledged_at TEXT
    )""")
    # One append-only row per language probe.  Source rows keep the latest
    # result for review; this table keeps the daily operational history used by
    # the live report and prevents resolved items from disappearing from the
    # day's totals.
    conn.execute("""CREATE TABLE IF NOT EXISTS language_probe_runs (
        id                  INTEGER PRIMARY KEY AUTOINCREMENT,
        kind                TEXT NOT NULL,
        source_id           INTEGER NOT NULL,
        provider_id         INTEGER,
        checked_at          TEXT NOT NULL,
        status              TEXT NOT NULL,
        configured_language TEXT,
        observed_languages  TEXT,
        wanted_languages    TEXT,
        mismatch            INTEGER NOT NULL DEFAULT 0,
        wanted_match        INTEGER NOT NULL DEFAULT 0,
        error               TEXT
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_language_probe_runs_checked ON language_probe_runs(checked_at)")
    # KNM: 2026-11-05 - every language auto-clean change, so it can be reviewed and reverted.
    conn.execute("""CREATE TABLE IF NOT EXISTS language_autoclean_log (
        id                     INTEGER PRIMARY KEY AUTOINCREMENT,
        kind                   TEXT NOT NULL,
        source_id              INTEGER NOT NULL,
        previous_language      TEXT,
        new_language           TEXT,
        observed_languages     TEXT,
        tmdb_original_language TEXT,
        applied_at             TEXT NOT NULL,
        reverted_at            TEXT
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_language_autoclean_log_source ON language_autoclean_log(kind, source_id)")
    # Persist the small amount of provider-level language-probe state needed
    # for adaptive pacing and a user-visible blocked state.  Provider rows are
    # still the source of truth for which providers are active; this table is
    # deliberately keyed by provider id so adding/removing providers needs no
    # configuration migration.
    conn.execute("""CREATE TABLE IF NOT EXISTS language_probe_provider_state (
        provider_id                  INTEGER PRIMARY KEY,
        effective_budget             INTEGER NOT NULL,
        consecutive_throttle_errors  INTEGER NOT NULL DEFAULT 0,
        gate_level                   INTEGER NOT NULL DEFAULT 0,
        gated_until                  REAL,
        blocked                      INTEGER NOT NULL DEFAULT 0,
        last_code                    TEXT,
        last_detail                  TEXT,
        updated_at                   TEXT NOT NULL
    )""")
    # Per-source visibility for items deferred by a full provider pool.
    conn.execute("""CREATE TABLE IF NOT EXISTS language_probe_capacity_holds (
        provider_id       INTEGER NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
        kind              TEXT NOT NULL,
        source_id         INTEGER NOT NULL,
        first_attempt_at  REAL NOT NULL,
        last_attempt_at   REAL NOT NULL,
        next_retry_at     REAL NOT NULL,
        hold_reason       TEXT NOT NULL,
        attempt_count     INTEGER NOT NULL DEFAULT 1,
        PRIMARY KEY(kind, source_id)
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_language_probe_capacity_provider ON language_probe_capacity_holds(provider_id)")
    # One timer per provider ensures a full account is checked at most every
    # two hours, even when the normal probe batch contains many sources.
    conn.execute("""CREATE TABLE IF NOT EXISTS language_probe_capacity_provider_state (
        provider_id       INTEGER PRIMARY KEY REFERENCES providers(id) ON DELETE CASCADE,
        kind              TEXT NOT NULL,
        source_id         INTEGER NOT NULL,
        first_attempt_at  REAL NOT NULL,
        last_attempt_at   REAL NOT NULL,
        next_retry_at     REAL NOT NULL,
        hold_reason       TEXT NOT NULL,
        attempt_count     INTEGER NOT NULL DEFAULT 1
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_language_probe_capacity_retry ON language_probe_capacity_provider_state(next_retry_at)")
    # In Library badge (library_presence.py): what the user's media
    # servers hold, replaced per server on each scan. Episode rows carry their show's
    # ids/title/year. server='import' rows are items a Radarr/Sonarr import just added.
    conn.execute("""CREATE TABLE IF NOT EXISTS library_presence (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        server      TEXT NOT NULL,
        server_name TEXT NOT NULL,
        library     TEXT,
        kind        TEXT NOT NULL,              -- movie|show|episode
        tmdb_id     TEXT,
        imdb_id     TEXT,
        tvdb_id     TEXT,
        title       TEXT,
        year        INTEGER,
        season      INTEGER,
        episode     INTEGER,
        seen_at     TEXT NOT NULL
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_library_presence_server ON library_presence(server)")
    # Which vod-manager items matched (rebuilt locally from library_presence), so cards,
    # episode lists and the In Library filter read one indexed table.
    conn.execute("""CREATE TABLE IF NOT EXISTS library_presence_items (
        kind    TEXT NOT NULL,                  -- movie|series|episode
        item_id INTEGER NOT NULL,
        label   TEXT NOT NULL,                  -- e.g. "Plex: Movies"
        PRIMARY KEY (kind, item_id)
    )""")
    migrations = [
        ("movies", "last_enriched_at", "TEXT"),
        # 1 = the name was set deliberately (manual edit or "Use TMDB episode
        # titles"), so a provider re-sync must not revert it.
        ("episodes", "name_locked", "INTEGER NOT NULL DEFAULT 0"),
        # auto_episode_titles: the user applied TMDB episode titles to this
        # series, so new placeholder-named episodes are filled in automatically.
        # episode_titles_checked_at: last automatic pass (epoch seconds).
        ("series", "auto_episode_titles", "INTEGER NOT NULL DEFAULT 0"),
        ("series", "episode_titles_checked_at", "REAL"),
        # Consecutive re-enrichments that found nothing new -- backs the movie
        # re-check interval off (see _is_stale / ENRICHMENT_BACKOFF_MAX_STEPS).
        ("movies", "enrich_stable_count", "INTEGER NOT NULL DEFAULT 0"),
        ("movies", "cast_list", "TEXT"),
        ("movies", "director", "TEXT"),
        ("movies", "country", "TEXT"),
        ("series", "last_enriched_at", "TEXT"),
        ("series", "cast_list", "TEXT"),
        ("series", "director", "TEXT"),
        ("series", "country", "TEXT"),
        ("series", "import_provider_id", "INTEGER"),
        ("series", "import_provider_series_id", "TEXT"),
        ("movie_sources", "provider_category_name", "TEXT"),
        ("episode_sources", "provider_category_name", "TEXT"),
        ("providers", "priority", "INTEGER NOT NULL DEFAULT 0"),
        ("movies", "is_adult", "INTEGER NOT NULL DEFAULT 0"),
        ("series", "is_adult", "INTEGER NOT NULL DEFAULT 0"),
        ("movies", "is_adult_manual", "INTEGER NOT NULL DEFAULT 0"),
        ("series", "is_adult_manual", "INTEGER NOT NULL DEFAULT 0"),
        ("categories", "sync_source", "TEXT"),
        ("providers", "dispatcharr_live_account_id", "INTEGER"),
        ("providers", "shared_connection_limit", "INTEGER"),
        ("providers", "provider_type", "TEXT NOT NULL DEFAULT 'xc'"),
        ("movie_sources", "plex_rating_key", "TEXT"),
        ("episode_sources", "plex_rating_key", "TEXT"),
        ("movies", "needs_year_review", "INTEGER NOT NULL DEFAULT 0"),
        ("series", "needs_year_review", "INTEGER NOT NULL DEFAULT 0"),
        ("providers", "custom_user_agent", "TEXT"),
        # per-provider download pacing; NULL = use the global default (see vod_downloader.provider_policy)
        ("download_jobs", "audio_languages", "TEXT"),
        ("providers", "download_speed_limit_mbps", "INTEGER"),
        ("providers", "download_max_concurrent", "INTEGER"),
        ("providers", "download_pause_seconds", "INTEGER"),
        ("providers", "last_catalog_refresh_at", "TEXT"),
        ("xc_clients", "category_allowlist", "TEXT"),
        ("categories", "ai_description", "TEXT"),
        ("movies", "review_excluded", "INTEGER NOT NULL DEFAULT 0"),
        ("series", "review_excluded", "INTEGER NOT NULL DEFAULT 0"),
        ("movies", "review_excluded_manual", "INTEGER NOT NULL DEFAULT 0"),
        ("series", "review_excluded_manual", "INTEGER NOT NULL DEFAULT 0"),
        ("providers", "import_exclude_categories", "TEXT"),
        ("categories", "is_active", "INTEGER NOT NULL DEFAULT 1"),
        ("categories", "schedule_start_mmdd", "TEXT"),
        ("categories", "schedule_end_mmdd", "TEXT"),
        ("providers", "dispatcharr_connection_id", "INTEGER"),
        ("providers", "dvr_local_path", "TEXT"),
        ("providers", "dvr_movie_category_id", "INTEGER"),
        ("providers", "dvr_series_category_id", "INTEGER"),
        ("providers", "dvr_remote_recordings_root", "TEXT"),
        # library_backend distinguishes a provider_type='library' source's real
        # backend: 'local' (default -- a mounted/bind-mounted path, walked and
        # served directly, see library_importer/xc_server's existing branches)
        # vs an rclone-mediated remote (smb/nfs/sftp/s3/gdrive/dropbox/box/
        # mediafire) -- see rclone_client.py. library_remote_config holds the
        # backend-specific fields rclone needs beyond username/password (share
        # name, host, port, bucket, region, endpoint, an OAuth token blob for
        # the token-based backends, ...) as an ENCRYPTED JSON blob (same Fernet
        # key as providers.password) -- some of those fields (an OAuth token,
        # an S3 secret key if not using username/password) are real credentials,
        # not configuration, and must not sit in plaintext in the database any
        # more than providers.password does.
        ("providers", "library_backend", "TEXT NOT NULL DEFAULT 'local'"),
        ("providers", "library_remote_config", "TEXT"),
        ("movie_sources", "local_file_path", "TEXT"),
        ("episode_sources", "local_file_path", "TEXT"),
        ("dvr_recording_profiles", "dispatcharr_user_id", "INTEGER"),
        ("movie_sources", "file_size_bytes", "INTEGER"),
        ("episode_sources", "file_size_bytes", "INTEGER"),
        # On-demand "Check quality" results (vod_probe.py): what the stream really is, measured once and kept.
        ("movie_sources", "probe_width", "INTEGER"),
        ("movie_sources", "probe_height", "INTEGER"),
        ("movie_sources", "probe_codec", "TEXT"),
        ("movie_sources", "probed_at", "TEXT"),
        # Lightweight source-language probe results are deliberately separate
        # from the provider/import language and the quality-probe timestamp.
        ("movie_sources", "language_probe_languages", "TEXT"),
        ("movie_sources", "language_probe_status", "TEXT"),
        ("movie_sources", "language_probe_error", "TEXT"),
        ("movie_sources", "language_probe_method", "TEXT"),
        ("movie_sources", "language_probe_confidence", "TEXT"),
        ("movie_sources", "language_probed_at", "TEXT"),
        ("movie_sources", "language_probe_decision", "TEXT"),
        ("movie_sources", "language_probe_decided_at", "TEXT"),
        ("movie_sources", "language_probe_failures", "INTEGER NOT NULL DEFAULT 0"),
        ("movie_sources", "language_probe_last_failed_at", "TEXT"),
        ("movie_sources", "language_probe_quarantined_at", "TEXT"),
        ("episode_sources", "probe_width", "INTEGER"),
        ("episode_sources", "probe_height", "INTEGER"),
        ("episode_sources", "probe_codec", "TEXT"),
        ("episode_sources", "probed_at", "TEXT"),
        ("episode_sources", "language_probe_languages", "TEXT"),
        ("episode_sources", "language_probe_status", "TEXT"),
        ("episode_sources", "language_probe_error", "TEXT"),
        ("episode_sources", "language_probe_method", "TEXT"),
        ("episode_sources", "language_probe_confidence", "TEXT"),
        ("episode_sources", "language_probed_at", "TEXT"),
        ("episode_sources", "language_probe_decision", "TEXT"),
        ("episode_sources", "language_probe_decided_at", "TEXT"),
        ("episode_sources", "language_probe_failures", "INTEGER NOT NULL DEFAULT 0"),
        ("episode_sources", "language_probe_last_failed_at", "TEXT"),
        ("episode_sources", "language_probe_quarantined_at", "TEXT"),
        ("dvr_user_limits", "retention_max_age_days", "INTEGER"),
        ("dvr_user_limits", "retention_max_episodes_per_show", "INTEGER"),
        ("dvr_recording_profiles", "backfill_mode", "TEXT"),
        ("dvr_recording_profiles", "monitored", "INTEGER NOT NULL DEFAULT 1"),
        ("movie_sources", "recording_profile_id", "INTEGER"),
        ("episode_sources", "recording_profile_id", "INTEGER"),
        ("dvr_user_limits", "default_movie_category_id", "INTEGER"),
        ("dvr_user_limits", "default_series_category_id", "INTEGER"),
        ("movie_sources", "dispatcharr_user_id", "INTEGER"),
        ("episode_sources", "dispatcharr_user_id", "INTEGER"),
        ("portal_accounts", "email", "TEXT"),
        ("dvr_user_limits", "quota_policy", "TEXT NOT NULL DEFAULT 'hard_fail'"),
        ("movies", "rating", "TEXT"),
        ("movies", "release_date", "TEXT"),
        ("series", "rating", "TEXT"),
        ("series", "release_date", "TEXT"),
        # KNM: 2026-11-12 -- per-episode air date (ISO YYYY-MM-DD), served in the XC episode info block.
        ("episodes", "air_date", "TEXT"),
        # GH #82 -- per-episode TMDB still image path (e.g. "/abc.jpg"), served as movie_image in the XC episode info.
        ("episodes", "still_path", "TEXT"),
        ("movie_sources", "bitrate", "INTEGER"),
        ("episode_sources", "bitrate", "INTEGER"),
        ("provider_live_accounts", "dispatcharr_profile_id", "INTEGER"),
        ("categories", "schedule_interval_seconds", "INTEGER"),
        ("categories", "last_evaluated_at", "TEXT"),
        ("categories", "use_ai_evaluation", "INTEGER NOT NULL DEFAULT 0"),
        ("providers", "auto_create_categories", "INTEGER NOT NULL DEFAULT 0"),
        ("movie_sources", "raw_name", "TEXT"),
        ("episode_sources", "raw_name", "TEXT"),
        ("series", "provider_category_name", "TEXT"),
        ("providers", "dvr_delete_after_copy", "INTEGER NOT NULL DEFAULT 0"),
        ("providers", "last_movie_provider_total", "INTEGER"),
        ("providers", "last_series_provider_total", "INTEGER"),
        ("series", "raw_name", "TEXT"),
        # DEFAULT 1 (regex) only matters for rows that already exist -- those
        # are genuine hand-written regex from before this column existed.
        # New rules created after this migration get is_regex=0 (literal)
        # explicitly from create_metadata_rule's own default -- literal
        # matching is the safer default for the common case (e.g. stripping
        # a literal "EN| " prefix), since a missing regex escape (an
        # unescaped "|" turning that into "match EN OR a bare space") can't
        # happen if the pattern was never treated as regex in the first
        # place. Real bug found live 2026-07-31.
        ("metadata_rules", "is_regex", "INTEGER NOT NULL DEFAULT 1"),
        ("movie_sources", "consecutive_failures", "INTEGER NOT NULL DEFAULT 0"),
        ("movie_sources", "last_failed_at", "TEXT"),
        ("movies", "stream_blocked", "INTEGER NOT NULL DEFAULT 0"),
        ("movies", "stream_blocked_at", "TEXT"),
        ("episode_sources", "consecutive_failures", "INTEGER NOT NULL DEFAULT 0"),
        ("episode_sources", "last_failed_at", "TEXT"),
        ("providers", "archive_new_categories", "INTEGER NOT NULL DEFAULT 0"),
        # Set once an Emby-type provider turns out to be a server with no /emby
        # alias (e.g. Jellyfin 12.1): stream/poster URLs then skip the prefix.
        ("providers", "native_api_paths", "INTEGER NOT NULL DEFAULT 0"),
        ("providers", "known_import_categories", "TEXT"),
        ("providers", "auto_archived_categories", "TEXT"),
        # Nullable, ON DELETE SET NULL -- foreign_keys=ON is enforced (see
        # _connect), so a plain REFERENCES without an ON DELETE action would
        # block deleting a movie/episode that still has an old failure row
        # pointing at it. See vod_stream_failures' CREATE TABLE comment: only
        # used to look up *live* "playing from" state while the row still
        # resolves; the stamped title/kind/attempts text is always the
        # source of truth for what a since-deleted item was.
        ("vod_stream_failures", "movie_id", "INTEGER REFERENCES movies(id) ON DELETE SET NULL"),
        ("vod_stream_failures", "episode_id", "INTEGER REFERENCES episodes(id) ON DELETE SET NULL"),
        # GH issue #7: some providers ship movies/series with no category at
        # all -- import_exclude_categories can never match those (it only
        # ever compares an actual category NAME against the exclude list),
        # so this is a separate on/off switch, not another entry in that
        # list. See vod_importer._should_auto_archive.
        ("providers", "import_exclude_uncategorized", "INTEGER NOT NULL DEFAULT 0"),
        # The provider's own "last_modified" for this series, as reported by
        # the cheap bulk get_series list call (refreshed on every catalog
        # sync) -- lets enrich_series tell "this series' episodes might have
        # changed" apart from "nothing's changed, don't bother calling
        # get_series_info again" without needing a blind TTL. See
        # episodes_synced_last_modified below for the other half of that
        # comparison.
        ("series", "provider_last_modified", "TEXT"),
        # Consecutive TTL-fallback re-fetches that found no new episodes --
        # backs the re-check interval off for series whose provider sends no
        # last_modified (see series_needs_enrichment / _is_stale).
        ("series", "enrich_stable_count", "INTEGER NOT NULL DEFAULT 0"),
        # Snapshot of provider_last_modified as of the last time episodes
        # were actually (re)fetched via get_series_info. NULL until the first
        # successful episode fetch. series_needs_enrichment compares this
        # against the current provider_last_modified (kept fresh by every
        # bulk import) to skip the expensive per-series provider call
        # entirely once a series' episodes are already known and the
        # provider hasn't reported any change since.
        ("series", "episodes_synced_last_modified", "TEXT"),
        # US content rating (movies: MPAA G/PG/PG-13/R/NC-17; series: TV-Y/
        # TV-Y7/TV-G/TV-PG/TV-14/TV-MA), from TMDB -- deliberately separate
        # from `rating` (TMDB's numeric vote_average, a popularity score
        # with nothing to do with age-appropriateness). is_adult only ever
        # flags literal porn, never general violence/maturity, so a "kids"
        # smart category had no real field to filter inappropriate content
        # on until this. NULL whenever the item has no confirmed tmdb_id,
        # TMDB has no US certification on file, or it predates this column.
        ("movies", "content_rating", "TEXT"),
        ("series", "content_rating", "TEXT"),
        # Content-mismatch flagging: "this isn't actually what its label
        # says," reported by a human at whichever granularity they actually
        # noticed it -- distinct from needs_year_review (ambiguous year) and
        # review_excluded (language/category exclusion). One flag/reason/at
        # triple per level: whole movie/series, one episode, or one specific
        # provider's copy (a source can be wrong even when every other
        # source of the same movie/episode is correct).
        ("movies", "flagged_mismatch", "INTEGER NOT NULL DEFAULT 0"),
        ("movies", "flagged_reason", "TEXT"),
        ("movies", "flagged_at", "TEXT"),
        ("series", "flagged_mismatch", "INTEGER NOT NULL DEFAULT 0"),
        ("series", "flagged_reason", "TEXT"),
        ("series", "flagged_at", "TEXT"),
        ("episodes", "flagged_mismatch", "INTEGER NOT NULL DEFAULT 0"),
        ("episodes", "flagged_reason", "TEXT"),
        ("episodes", "flagged_at", "TEXT"),
        ("movie_sources", "flagged_mismatch", "INTEGER NOT NULL DEFAULT 0"),
        ("movie_sources", "flagged_reason", "TEXT"),
        ("movie_sources", "flagged_at", "TEXT"),
        ("episode_sources", "flagged_mismatch", "INTEGER NOT NULL DEFAULT 0"),
        ("episode_sources", "flagged_reason", "TEXT"),
        ("episode_sources", "flagged_at", "TEXT"),
        # Failed-streams client attribution: `username` on vod_stream_failures
        # is only the shared VOD-relay/XC-client login (e.g. one whole
        # Dispatcharr instance's credential), never the actual viewer --
        # xc_server._authenticate already resolves the caller's real IP and
        # matched xc_clients row at auth time; these just keep that instead
        # of discarding it right after. xc_client_id deliberately has no FK
        # constraint, same "always a snapshot" contract as movie_id/
        # episode_id's own SET-NULL-on-delete already documents above for
        # *why* a resolvable link is nice-to-have but never load-bearing --
        # here it's simpler still: an xc_clients row can be deleted outright
        # (client revoked) and the failure history should keep showing
        # whatever it can, not lose the row or null out unrelated fields.
        ("vod_stream_failures", "client_ip", "TEXT"),
        ("vod_stream_failures", "xc_client_id", "INTEGER"),
        # Distinguishes a genuine mid-stream break (started playing, then the
        # connection broke -- a LATER successful retry really is the same
        # attempt recovering, safe to clear) from every other failure reason
        # (every source failed before playback ever started at all -- a
        # later successful stream open is a NEW attempt, not this failure
        # resolving, and must stay visible). Found live 2026-09-23 reviewing
        # PR #34: clear_recovered_stream_failures had no such filter and
        # could silently delete genuine terminal outage rows.
        ("vod_stream_failures", "recoverable", "INTEGER NOT NULL DEFAULT 0"),
        # Multi-source category list sync: generalizes the single sync_source
        # column above (kept as a back-compat fallback -- see
        # list_sync_categories) into a JSON array of "kind:ref" strings, so
        # one category can pull from several public lists at once (any
        # provider mix, e.g. a TMDB List and an MDBList list feeding the
        # same category). sync_mode: "add_only" (default -- items are added
        # as they appear in a linked list, but never removed just because
        # they later fall off it) or "mirror" (a sync also removes anything
        # placed here that's no longer in ANY linked list, for a category
        # meant to track a list exactly, e.g. "Top 100 Horror Movies"). See
        # vod_list_sync.sync_category for the actual fetch/match/place/
        # (optionally) remove logic.
        ("categories", "sync_sources", "TEXT"),
        ("categories", "sync_mode", "TEXT NOT NULL DEFAULT 'add_only'"),
        # Per-source detected language (see _source_language), backing the
        # query-time Enabled Playback Languages filter (_enabled_languages_
        # clause) -- independent of the import-time exclusion above, which
        # only gates what gets imported and can't retroactively hide
        # already-imported foreign-tagged rows.
        ("movie_sources", "language", "TEXT"),
        ("episode_sources", "language", "TEXT"),
        ("series_sources", "language", "TEXT"),
        # series_source_needs_enrichment used to read last_seen_at, but that
        # column is ALSO stamped by bulk_import_series's cheap catalog-list
        # upsert (no episode data at all) on every provider refresh -- which
        # runs far more often than a full bulk enrich. That made a source
        # look "recently enriched" and get skipped even when its episodes
        # had never once been successfully fetched. This column is written
        # ONLY by set_series_source_enrichment on a genuine successful
        # episode fetch, never by the catalog import, so the two meanings
        # ("source still exists in the catalog" vs "episodes were actually
        # fetched") can't collide. Starts NULL for every existing row --
        # _is_stale(None) is True, so the next enrichment pass naturally
        # re-attempts every series source once; no backfill needed.
        ("series_sources", "episodes_last_enriched_at", "TEXT"),
        # Provider-supplied trailer (see apply_provider_trailers) -- a bulk
        # XC catalog list commonly includes a "trailer"/"youtube_trailer"
        # field already, so this is captured for free at import time, same
        # spirit as poster_url above. trailer_status/attempts/checked_at/
        # last_error exist for a future TMDB-lookup fallback pass (not yet
        # implemented here -- @Knm's own fork has the schema for one but no
        # wired caller either, confirmed by reading their current main), so
        # they just sit at their defaults until that lands.
        ("movies", "trailer_key", "TEXT"),
        ("movies", "trailer_site", "TEXT"),
        ("movies", "trailer_status", "TEXT NOT NULL DEFAULT 'unknown'"),
        ("movies", "trailer_attempts", "INTEGER NOT NULL DEFAULT 0"),
        ("movies", "trailer_checked_at", "TEXT"),
        ("movies", "trailer_last_error", "TEXT"),
        ("series", "trailer_key", "TEXT"),
        ("series", "trailer_site", "TEXT"),
        ("series", "trailer_status", "TEXT NOT NULL DEFAULT 'unknown'"),
        ("series", "trailer_attempts", "INTEGER NOT NULL DEFAULT 0"),
        ("series", "trailer_checked_at", "TEXT"),
        ("series", "trailer_last_error", "TEXT"),
        # Set when archive_disabled_language_content archived the row, so that
        # sweep only un-archives its own archives. See its docstring.
        ("movies", "review_excluded_language", "INTEGER NOT NULL DEFAULT 0"),
        ("series", "review_excluded_language", "INTEGER NOT NULL DEFAULT 0"),
        # Library handoff (arr_handoff.py): NULL = not handed to Radarr/Sonarr.
        # add|ready|needs_manual|waiting|importing|imported|failed|timed_out
        ("download_jobs", "import_status", "TEXT"),
        ("download_jobs", "import_stage", "INTEGER NOT NULL DEFAULT 0"),   # stall notices already sent
        ("download_jobs", "import_note", "TEXT"),
        ("download_jobs", "arr_id", "INTEGER"),            # Radarr movie id / Sonarr series id
        ("download_jobs", "import_cmd_id", "INTEGER"),
        ("download_jobs", "import_cmd_at", "REAL"),
        ("download_jobs", "import_seen_size", "INTEGER"),  # size-stable check before importing
        ("download_jobs", "import_seen_at", "REAL"),
        ("download_jobs", "import_since", "REAL"),         # start of the stall clock
        # Sync History phase timings (@knmplace's report layout). Additive and
        # nullable: rows written before these existed fall back to
        # started_at/finished_at when read (see _sync_run_out).
        ("catalog_sync_runs", "import_started_at", "TEXT"),
        ("catalog_sync_runs", "import_finished_at", "TEXT"),
        ("catalog_sync_runs", "reconciliation_started_at", "TEXT"),
        ("catalog_sync_runs", "reconciliation_finished_at", "TEXT"),
        ("catalog_sync_runs", "enrichment_started_at", "TEXT"),
        ("catalog_sync_runs", "enrichment_finished_at", "TEXT"),
        ("catalog_sync_runs", "ready_at", "TEXT"),
    ]
    for table, column, coltype in migrations:
        existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {coltype}")
            if column == "review_excluded_language":
                # Existing auto-archives can't be told apart, so keep the old
                # behaviour for them: the sweep may still un-archive them once.
                conn.execute(
                    f"UPDATE {table} SET review_excluded_language=1 "
                    "WHERE review_excluded=1 AND review_excluded_manual=0"
                )

    # Found live 2026-09-15: list_metadata_review's WHERE clause
    # (review_excluded=0 AND (needs_year_review=1 OR (tmdb_id IS NULL AND
    # year IS NULL))) had zero index support, so it fell back to a full
    # table scan -- 8s+ against a real ~115k-row movies table under
    # concurrent bulk-enrichment load. AND distributes over OR here, so
    # `review_excluded=0 AND (A OR B)` == `(review_excluded=0 AND A) OR
    # (review_excluded=0 AND B)` -- these two partial indexes match each
    # side exactly, letting SQLite's OR-optimization use both via an index
    # union instead of scanning every row. Placed after the ALTER TABLE loop
    # above (not in the CREATE TABLE block near the top of init_db) since
    # needs_year_review/review_excluded/tmdb_id are migration-added columns
    # that don't exist yet on a brand-new DB at that earlier point.
    conn.execute("CREATE INDEX IF NOT EXISTS idx_movies_metadata_review_flag ON movies(id) WHERE review_excluded=0 AND needs_year_review=1")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_movies_metadata_review_missing ON movies(id) WHERE review_excluded=0 AND tmdb_id IS NULL AND year IS NULL")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_movies_metadata_review_no_tmdb ON movies(id) WHERE review_excluded=0 AND tmdb_id IS NULL")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_series_metadata_review_flag ON series(id) WHERE review_excluded=0 AND needs_year_review=1")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_series_metadata_review_missing ON series(id) WHERE review_excluded=0 AND tmdb_id IS NULL AND year IS NULL")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_series_metadata_review_no_tmdb ON series(id) WHERE review_excluded=0 AND tmdb_id IS NULL")
    # The language review report only needs the few sources awaiting a decision
    # or in error; without these partial indexes it scans every source.
    for table, parent in (("movie_sources", "movie_id"), ("episode_sources", "episode_id")):
        conn.execute(f"CREATE INDEX IF NOT EXISTS idx_{table}_lang_pending ON {table}({parent}) "
                     "WHERE language_probe_status='observed' AND language_probe_decision IS NULL")
        conn.execute(f"CREATE INDEX IF NOT EXISTS idx_{table}_lang_error ON {table}({parent}) "
                     "WHERE language_probe_status='error'")
    # Heal movies enriched before _release_year_fields existed: held and
    # yearless although TMDB already gave a release date. Archived rows are
    # included so they show their year and a restored card comes back fixed.
    # A no-op once caught up.
    conn.execute("""UPDATE movies SET year=CAST(substr(release_date, 1, 4) AS INTEGER), needs_year_review=0
                    WHERE needs_year_review=1 AND year IS NULL
                      AND tmdb_id IS NOT NULL AND release_date GLOB '[0-9][0-9][0-9][0-9]*'""")

    _commit_with_retry(conn)


def _backfill_source_owners(conn: sqlite3.Connection) -> None:
    """One-time (but idempotent -- safe to run every startup) backfill of
    movie_source_owners/episode_source_owners from the legacy single-owner
    columns (recording_profile_id's own dispatcharr_user_id, or the direct
    dispatcharr_user_id column) that predate the owners tables above. Every
    source that already had exactly one known owner keeps that owner; goes
    from implicit/single to explicit/multi without changing who currently
    sees what. INSERT OR IGNORE against the UNIQUE(*_id, dispatcharr_user_id)
    constraint makes re-running this a no-op once caught up."""
    conn.execute("""
        INSERT OR IGNORE INTO movie_source_owners (movie_source_id, dispatcharr_user_id, added_at)
        SELECT ms.id, p.dispatcharr_user_id, ms.added_at
        FROM movie_sources ms JOIN dvr_recording_profiles p ON p.id = ms.recording_profile_id
        WHERE p.dispatcharr_user_id IS NOT NULL
    """)
    conn.execute("""
        INSERT OR IGNORE INTO movie_source_owners (movie_source_id, dispatcharr_user_id, added_at)
        SELECT ms.id, ms.dispatcharr_user_id, ms.added_at
        FROM movie_sources ms WHERE ms.dispatcharr_user_id IS NOT NULL
    """)
    conn.execute("""
        INSERT OR IGNORE INTO episode_source_owners (episode_source_id, dispatcharr_user_id, added_at)
        SELECT es.id, p.dispatcharr_user_id, es.added_at
        FROM episode_sources es JOIN dvr_recording_profiles p ON p.id = es.recording_profile_id
        WHERE p.dispatcharr_user_id IS NOT NULL
    """)
    conn.execute("""
        INSERT OR IGNORE INTO episode_source_owners (episode_source_id, dispatcharr_user_id, added_at)
        SELECT es.id, es.dispatcharr_user_id, es.added_at
        FROM episode_sources es WHERE es.dispatcharr_user_id IS NOT NULL
    """)
    _commit_with_retry(conn)


def _now() -> str:
    return str(time.time())


def create_catalog_sync_run(provider_id: int | None, provider_name: str, provider_type: str) -> int:
    """Start a durable import report before an adapter begins work."""
    now = _now()
    with _WRITE_LOCK:
        conn = _connect()
        try:
            cur = conn.execute(
                """INSERT INTO catalog_sync_runs
                   (provider_id, provider_name, provider_type, queued_at, started_at, import_started_at, status, created_at)
                   VALUES (CASE WHEN EXISTS (SELECT 1 FROM providers WHERE id=?) THEN ? ELSE NULL END,
                           ?,?,?,?,?,?,?)""",
                (provider_id, provider_id, provider_name, provider_type, now, now, now, "running", now),
            )
            _commit_with_retry(conn)
            return int(cur.lastrowid)
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()


def finish_catalog_sync_run(run_id: int, *, summary: dict | None = None, error: str | None = None) -> None:
    """Close one import report exactly once with a compact, safe summary."""
    now = _now()
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                """UPDATE catalog_sync_runs
                       SET finished_at=?, import_finished_at=?, ready_at=?, status=?, summary_json=?, error=?
                     WHERE id=? AND status='running'""",
                (now, now, now, "failed" if error else "ready", json.dumps(summary or {}, separators=(",", ":")), error, run_id),
            )
            _commit_with_retry(conn)
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()


def close_orphaned_catalog_sync_runs() -> int:
    """Mark reports interrupted by a process restart as final, never live."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            count = conn.execute(
                """UPDATE catalog_sync_runs
                       SET finished_at=?, status='failed', error='interrupted by restart'
                     WHERE status='running'""",
                (_now(),),
            ).rowcount
            _commit_with_retry(conn)
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
    return count


def list_failed_provider_imports() -> list[dict]:
    """Each active provider whose most recent catalog import failed (a later
    successful run clears it), newest failure first -- what the Catalog status
    card names so one failing provider isn't hidden behind another's import."""
    conn = _connect()
    try:
        rows = conn.execute(
            """SELECT r.provider_id, r.provider_name, r.error, r.finished_at
                 FROM catalog_sync_runs r
                WHERE r.provider_id IS NOT NULL AND r.status='failed'
                  AND r.id = (SELECT MAX(id) FROM catalog_sync_runs WHERE provider_id=r.provider_id)
                  AND EXISTS (SELECT 1 FROM providers p WHERE p.id=r.provider_id AND p.is_active=1)
                ORDER BY r.id DESC"""
        ).fetchall()
        return [{**dict(r), "error": (r["error"] or "")[:200]} for r in rows]
    finally:
        conn.close()


def _sync_run_out(row) -> dict:
    """One report row as the API/UI shape.

    Phase timings fall back to the original started_at/finished_at so reports
    written before the phase columns existed (and the non-XC adapters, which
    only record an import phase) still show a sensible duration."""
    item = dict(row)
    try:
        item["summary"] = json.loads(item.pop("summary_json") or "{}")
    except (TypeError, json.JSONDecodeError):
        item["summary"] = {}
    item["run_type"] = item.get("provider_type") or "provider_import"
    if not item.get("import_started_at"):
        item["import_started_at"] = item.get("started_at")
    if not item.get("import_finished_at"):
        item["import_finished_at"] = item.get("finished_at")
    if not item.get("ready_at") and item.get("status") == "ready":
        item["ready_at"] = item.get("finished_at")
    return item


def update_catalog_sync_run(run_id: int, **fields) -> None:
    """Stamp optional phase timings (enrichment / review) on a sync report."""
    allowed = {
        "reconciliation_started_at", "reconciliation_finished_at",
        "enrichment_started_at", "enrichment_finished_at", "ready_at",
    }
    values = {key: value for key, value in fields.items() if key in allowed}
    if not values:
        return
    assignments = ", ".join(f"{key}=?" for key in values)
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(f"UPDATE catalog_sync_runs SET {assignments} WHERE id=?", (*values.values(), run_id))
            _commit_with_retry(conn)
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()


def record_catalog_sync_events(
    run_id: int, *, movie_ids=(), series_ids=(), created_movie_ids=(), created_series_ids=(),
    summary: dict | None = None,
) -> int:
    """Snapshot the catalog cards a sync added or changed into its report.

    Episode-level changes are summarized on the series event; this is a
    report, not an episode review queue. (Design by @knmplace.)"""
    created = {
        "movie": {int(i) for i in created_movie_ids if i is not None},
        "series": {int(i) for i in created_series_ids if i is not None},
    }
    inserted = 0
    with _WRITE_LOCK:
        conn = _connect()
        try:
            now = _now()
            for content_type, ids, table in (("movie", movie_ids, "movies"), ("series", series_ids, "series")):
                ids = sorted({int(i) for i in ids if i is not None})
                for offset in range(0, len(ids), 900):
                    batch = ids[offset:offset + 900]
                    rows = conn.execute(
                        f"SELECT id, name, year, tmdb_id FROM {table} WHERE id IN ({','.join('?' * len(batch))})",
                        batch,
                    ).fetchall()
                    for row in rows:
                        detail = {"tmdb_id": row["tmdb_id"], "summary": summary or {}}
                        conn.execute(
                            """INSERT INTO catalog_sync_events
                               (run_id, content_type, content_id, title, year, action, detail_json, created_at)
                               VALUES (?,?,?,?,?,?,?,?)""",
                            (run_id, content_type, row["id"], row["name"], row["year"],
                             "added" if row["id"] in created[content_type] else "changed",
                             json.dumps(detail, separators=(",", ":")), now),
                        )
                        inserted += 1
            if inserted:
                _commit_with_retry(conn)
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
    return inserted


def list_catalog_sync_runs(limit: int = 100, offset: int = 0) -> list[dict]:
    conn = _connect()
    try:
        rows = conn.execute(
            """SELECT r.*, (SELECT COUNT(*) FROM catalog_sync_events e WHERE e.run_id=r.id) AS event_count
                 FROM catalog_sync_runs r ORDER BY r.id DESC LIMIT ? OFFSET ?""",
            (max(1, min(limit, 500)), max(0, offset)),
        ).fetchall()
        return [_sync_run_out(row) for row in rows]
    finally:
        conn.close()


def get_catalog_sync_run(run_id: int) -> dict | None:
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM catalog_sync_runs WHERE id=?", (run_id,)).fetchone()
        if not row:
            return None
        result = _sync_run_out(row)
        events = conn.execute(
            "SELECT * FROM catalog_sync_events WHERE run_id=? ORDER BY id", (run_id,)
        ).fetchall()
        result["event_count"] = len(events)
        result["events"] = []
        for event in events:
            item = dict(event)
            try:
                item["detail"] = json.loads(item.pop("detail_json") or "{}")
            except (TypeError, json.JSONDecodeError):
                item["detail"] = {}
            result["events"].append(item)
        return result
    finally:
        conn.close()


def delete_catalog_sync_runs(run_ids: list[int]) -> int:
    """Delete reports only -- never any catalog content. Returns rows removed."""
    ids = sorted({int(run_id) for run_id in run_ids})
    if not ids:
        return 0
    placeholders = ",".join("?" * len(ids))
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(f"DELETE FROM catalog_sync_events WHERE run_id IN ({placeholders})", ids)
            removed = conn.execute(f"DELETE FROM catalog_sync_runs WHERE id IN ({placeholders})", ids).rowcount
            _commit_with_retry(conn)
            return removed
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()


def _commit_with_retry(conn: sqlite3.Connection, retries: int = 5) -> None:
    """Retries a commit through transient 'database is locked' contention —
    needed once something writes a real batch (e.g. a Plex library import)
    while the background enrichment scheduler is also writing continuously.
    A single very long transaction is a bad neighbor to that scheduler's
    frequent short writes, so bulk import functions call this every N items
    rather than once at the very end (see bulk_import_plex_movies/series)."""
    for attempt in range(retries):
        try:
            conn.commit()
            return
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower() or attempt == retries - 1:
                raise
            time.sleep(0.5 * (attempt + 1))


_MAX_LOCK_RETRY_DEPTH = 3  # see bulk_import_movies/series's lock_retry_items handling

# SQLite allows exactly one write transaction at a time; under real
# contention (a bulk import running while bulk_enrich_all's ~8 concurrent
# workers are each writing their own item) that's arbitrated by sqlite3's own
# busy-handler, which retries but has no fairness guarantee across many
# competing connections -- confirmed live 2026-07-30: a provider's
# manually-triggered import collided with a concurrent enrichment pass and
# permanently lost ~48% of its items to "database is locked" even after
# every existing safety net (30s busy_timeout, periodic commits, the 3-pass
# lock_retry_items retry above). Reproduced in isolation and confirmed that
# shrinking the commit batch alone (200->25, see bulk_import_movies) did NOT
# fix it -- 8 workers polling for the lock every few ms can still starve a
# 9th out for a full 30s. This lock removes SQLite's own arbitration from the
# equation entirely for the writers actually heavy/frequent enough to matter
# (the bulk importers and the per-item enrichment writes they collide with):
# only one of them ever holds it, so the others simply queue in-process
# instead of racing sqlite3's busy-handler and sometimes losing. Deliberately
# NOT applied to every write function in this file -- rare, low-frequency
# writes (a user editing a rule, provider CRUD) are in no real danger of
# losing that race even without it, and locking them too would only add
# blocking for no measured benefit.
_WRITE_LOCK = threading.RLock()  # RLock: bulk_import_movies/series re-enter it on their own lock_retry_items recursion


@contextmanager
def _item_savepoint(conn: sqlite3.Connection):
    """Isolates one item's writes within a bulk_import_* loop's single shared
    transaction -- a real provider catalog is 1000s of items from a source we
    don't control, and one malformed row (a missing key, an unexpected type)
    must not either lose the whole batch (bulk_import_movies/series commit
    only once, at the very end) or silently leave a half-written item behind
    (an INSERT that succeeded followed by one that raised, in the
    multi-statement plex variants). ROLLBACK TO undoes just this item's
    writes and leaves the rest of the already-processed batch, still
    uncommitted, intact for the final commit."""
    conn.execute("SAVEPOINT item")
    try:
        yield
    except Exception:
        conn.execute("ROLLBACK TO item")
        raise
    finally:
        conn.execute("RELEASE item")


# ── Providers ────────────────────────────────────────────────────────────────

def upsert_provider(
    name: str, base_url: str, username: str, password: str, max_streams: int = 0, priority: int = 0,
    provider_type: str = "xc", library_backend: str = "local", library_remote_config: dict | None = None,
) -> int:
    """For real catalog sources (xc/plex/emby/jellyfin) only -- a DVR
    "provider" row is never created through this path, see
    enable_dvr_for_connection instead. base_url/username are meaningless for
    provider_type='plex' (blank username) and 'emby'/'jellyfin' (both
    blank), same convention every one of those importers already expects."""
    encrypted_password = encrypt_value(password)
    # See the library_backend/library_remote_config column comment (near
    # _ensure_columns) -- an OAuth token or an S3 secret key living in here
    # is a real credential, encrypted the same as password, never plaintext.
    encrypted_remote_config = encrypt_value(json.dumps(library_remote_config)) if library_remote_config else None
    conn = _connect()
    try:
        row = conn.execute("SELECT id FROM providers WHERE name = ?", (name,)).fetchone()
        if row:
            conn.execute(
                """UPDATE providers SET base_url=?, username=?, password=?, max_streams=?, priority=?, provider_type=?,
               library_backend=?, library_remote_config=?, updated_at=? WHERE id=?""",
                (base_url, username, encrypted_password, max_streams, priority, provider_type,
                 library_backend, encrypted_remote_config, _now(), row["id"]),
            )
            provider_id = row["id"]
        else:
            cur = conn.execute(
                """INSERT INTO providers (name, base_url, username, password, max_streams, priority, provider_type,
               library_backend, library_remote_config, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (name, base_url, username, encrypted_password, max_streams, priority, provider_type,
                 library_backend, encrypted_remote_config, _now()),
            )
            provider_id = cur.lastrowid
        _commit_with_retry(conn)
        conn.close()
        return provider_id
    finally:
        conn.close()


def get_library_remote_config(provider: dict) -> dict:
    """Decrypts and parses a library provider's backend-specific config blob
    (see the library_remote_config column comment). Returns {} for a 'local'
    backend or a row with nothing stored, so callers can always .get() from
    the result without a None check. Idempotent: get_provider/list_providers
    already replace the raw encrypted column value with this function's own
    decrypted dict output, so a caller handed one of THEIR rows (rather than
    a bare DB row) can safely call this again without double-decrypting."""
    raw = provider.get("library_remote_config")
    if not raw:
        return {}
    if isinstance(raw, dict):
        return raw
    decrypted = decrypt_value(raw)
    try:
        return json.loads(decrypted) if decrypted else {}
    except (TypeError, ValueError):
        return {}


# ── DVR as a connection capability, not a provider type an admin picks ──────
# A dispatcharr_dvr providers row still has to exist underneath (the pool's
# multi-source failover/export queries -- list_movie_sources_for_streaming
# and friends -- JOIN providers for priority/is_active on every source type,
# DVR included, so that part of the schema stays), but nothing above this
# layer should ever require an admin to think in terms of "add a provider"
# for DVR. These three functions are the only way that row gets created,
# named after the connection itself so it reads naturally everywhere it
# already surfaces (DVR tab, Portal Access, Metrics).

def enable_dvr_for_connection(
    connection_id: int, dvr_local_path: str | None, dvr_movie_category_id: int | None,
    dvr_series_category_id: int | None, dvr_remote_recordings_root: str | None = None,
    priority: int = 0, dvr_delete_after_copy: bool = False,
) -> int:
    """Upserts the one providers row for this connection's DVR -- a second
    call with different settings edits the existing row rather than
    erroring, so the admin UI's enable form and edit form are the same
    submit action. The partial unique index on (dispatcharr_connection_id)
    WHERE provider_type='dispatcharr_dvr' is what actually enforces "one per
    connection" at the DB layer; this function's own SELECT-then-INSERT/
    UPDATE is just how it finds the existing row to update, not the
    enforcement itself.

    dvr_delete_after_copy: opt-in, default off -- real user requirement,
    2026-07-29: neither DVR ingestion mode ever cleaned up the original
    recording on Dispatcharr's own side, so its disk fills up forever with
    content VOD Manager has already safely absorbed. Defaults off so
    turning this on is always a deliberate admin choice, never a surprise
    the moment they update -- see dispatcharr_dvr_importer's own docstring
    for exactly what "safely absorbed" means before this deletes anything."""
    connection = get_dispatcharr_connection(connection_id)
    if not connection:
        raise ValueError(f"Dispatcharr connection {connection_id} not found")
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT id FROM providers WHERE dispatcharr_connection_id=? AND provider_type='dispatcharr_dvr'",
            (connection_id,),
        ).fetchone()
        if row:
            conn.execute(
                """UPDATE providers SET name=?, dvr_local_path=?, dvr_movie_category_id=?, dvr_series_category_id=?,
               dvr_remote_recordings_root=?, priority=?, dvr_delete_after_copy=?, is_active=1, updated_at=? WHERE id=?""",
                (connection["label"], dvr_local_path, dvr_movie_category_id, dvr_series_category_id,
                 dvr_remote_recordings_root, priority, int(dvr_delete_after_copy), _now(), row["id"]),
            )
            provider_id = row["id"]
        else:
            cur = conn.execute(
                """INSERT INTO providers
               (name, base_url, username, password, max_streams, priority, provider_type, is_active,
                dispatcharr_connection_id, dvr_local_path, dvr_movie_category_id, dvr_series_category_id,
                dvr_remote_recordings_root, dvr_delete_after_copy, created_at)
               VALUES (?,'','','',0,?,'dispatcharr_dvr',1,?,?,?,?,?,?,?)""",
                (connection["label"], priority, connection_id, dvr_local_path, dvr_movie_category_id,
                 dvr_series_category_id, dvr_remote_recordings_root, int(dvr_delete_after_copy), _now()),
            )
            provider_id = cur.lastrowid
        _commit_with_retry(conn)
        conn.close()
        return provider_id
    finally:
        conn.close()


def disable_dvr_for_connection(connection_id: int) -> None:
    """Deletes the DVR providers row for this connection -- the existing
    ON DELETE CASCADE on movie_sources/episode_sources/dvr_recording_profiles/
    dvr_user_limits/portal_accounts/dvr_recording_failures already tears
    everything else down, identically to today's admin "Delete provider"."""
    provider = get_dvr_provider_for_connection(connection_id)
    if not provider:
        return
    delete_provider(provider["id"])


def get_dvr_provider_for_connection(connection_id: int) -> dict | None:
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT * FROM providers WHERE dispatcharr_connection_id=? AND provider_type='dispatcharr_dvr'",
            (connection_id,),
        ).fetchone()
        conn.close()
        return dict(row) if row else None
    finally:
        conn.close()


def set_movie_source_local_paths(provider_id: int, path_by_stream_id: dict[str, str]) -> dict[str, int]:
    """Applied as a separate pass after bulk_import_plex_movies (see
    dispatcharr_dvr_importer.py) -- local_file_path is DVR-specific and kept
    out of that shared Plex/Emby function on purpose. Matches movie_sources
    rows by the same (provider_id, provider_stream_id) key the import just
    wrote them under; entries with no matching row (e.g. a series episode's
    stream id, since callers pass one dict covering both movies and
    episodes) are silently skipped. Returns {stream_id: movie_id} rather
    than a bare list of touched ids -- Phase 2's per-recording-profile
    category routing needs to trace a specific recording back to the movie
    row it became, not just know which movies were touched in aggregate;
    callers that only need the touched set can take set(result.values())."""
    with _WRITE_LOCK:
        if not path_by_stream_id:
            return {}
        conn = _connect()
        try:
            movie_id_by_stream_id: dict[str, int] = {}
            for stream_id, local_path in path_by_stream_id.items():
                row = conn.execute(
                    "SELECT movie_id FROM movie_sources WHERE provider_id=? AND provider_stream_id=?",
                    (provider_id, stream_id),
                ).fetchone()
                if not row:
                    continue
                conn.execute(
                    "UPDATE movie_sources SET local_file_path=? WHERE provider_id=? AND provider_stream_id=?",
                    (local_path, provider_id, stream_id),
                )
                movie_id_by_stream_id[stream_id] = row["movie_id"]
            _commit_with_retry(conn)
            conn.close()
            return movie_id_by_stream_id
        finally:
            conn.close()


def get_library_match(provider_id: int, match_key: str, kind: str) -> dict | None:
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT * FROM library_matches WHERE provider_id=? AND match_key=? AND kind=?",
            (provider_id, match_key, kind),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def upsert_library_match(provider_id: int, match_key: str, kind: str, *, status: str, query: str,
                         tmdb_id: str | None = None, title: str | None = None, year: int | None = None,
                         confidence: str | None = None, reason: str | None = None,
                         candidates_json: str | None = None, source: str = "auto") -> bool:
    """Returns False (and writes nothing) when an existing source='manual' row
    would be overwritten by an automatic decision -- a human's correction must
    survive every rescan. A manual write always wins."""
    from datetime import datetime, timezone
    with _WRITE_LOCK:
        conn = _connect()
        try:
            if source != "manual":
                row = conn.execute(
                    "SELECT source FROM library_matches WHERE provider_id=? AND match_key=? AND kind=?",
                    (provider_id, match_key, kind),
                ).fetchone()
                if row and row["source"] == "manual":
                    return False
            conn.execute(
                """INSERT INTO library_matches
                   (provider_id, match_key, kind, status, tmdb_id, title, year, confidence, reason,
                    candidates_json, query, source, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(provider_id, match_key, kind) DO UPDATE SET
                     status=excluded.status, tmdb_id=excluded.tmdb_id, title=excluded.title,
                     year=excluded.year, confidence=excluded.confidence, reason=excluded.reason,
                     candidates_json=excluded.candidates_json, query=excluded.query,
                     source=excluded.source, updated_at=excluded.updated_at""",
                (provider_id, match_key, kind, status, tmdb_id, title, year, confidence, reason,
                 candidates_json, query, source, datetime.now(timezone.utc).isoformat()),
            )
            _commit_with_retry(conn)
            return True
        finally:
            conn.close()


def delete_library_matches_not_in(provider_id: int, kind: str, keep_keys: set[str]) -> int:
    """Prunes decisions for files/folders that no longer exist after a rescan."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT match_key FROM library_matches WHERE provider_id=? AND kind=?", (provider_id, kind)
            ).fetchall()
            stale = [r["match_key"] for r in rows if r["match_key"] not in keep_keys]
            for k in stale:
                conn.execute(
                    "DELETE FROM library_matches WHERE provider_id=? AND match_key=? AND kind=?",
                    (provider_id, k, kind),
                )
            _commit_with_retry(conn)
            return len(stale)
        finally:
            conn.close()


def count_provider_sources(provider_id: int) -> int:
    conn = _connect()
    try:
        return conn.execute(
            "SELECT (SELECT COUNT(*) FROM movie_sources WHERE provider_id=?) + "
            "(SELECT COUNT(*) FROM episode_sources WHERE provider_id=?) AS c", (provider_id, provider_id),
        ).fetchone()["c"]
    finally:
        conn.close()


def remove_stale_episode_sources(provider_id: int, seen_stream_ids: set[str]) -> int:
    """Library sources: drops this provider's episode sources whose file is no
    longer on disk (reconcile_provider_catalog_sources only removes episode
    sources when a WHOLE series disappears, so one deleted episode file in a
    surviving show would otherwise linger as a dead source). Canonical
    episodes/series survive if another provider still supplies them."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT id, episode_id FROM episode_sources WHERE provider_id=? AND provider_stream_id NOT IN "
                "(SELECT value FROM json_each(?))",
                (provider_id, json.dumps(sorted(seen_stream_ids))),
            ).fetchall()
            for r in rows:
                series = conn.execute("SELECT series_id FROM episodes WHERE id=?", (r["episode_id"],)).fetchone()
                conn.execute("DELETE FROM episode_sources WHERE id=?", (r["id"],))
                _purge_if_sourceless_episode(conn, r["episode_id"])
                if series:
                    _purge_if_sourceless_series(conn, series["series_id"])
            _commit_with_retry(conn)
            return len(rows)
        finally:
            conn.close()


def fill_placeholder_episode_names(series_id: int, names: dict[tuple[int, int], str]) -> int:
    """Library sources import episodes as "Episode N" (the filename carries no
    real title). Replaces ONLY those placeholders with TMDB's episode names --
    an episode already named by another provider is left alone."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            n = 0
            rows = conn.execute(
                "SELECT id, season_number, episode_number, name FROM episodes WHERE series_id=?", (series_id,)
            ).fetchall()
            for r in rows:
                new = names.get((r["season_number"], r["episode_number"]))
                if new and r["name"] == f"Episode {r['episode_number']}":
                    conn.execute("UPDATE episodes SET name=?, updated_at=? WHERE id=?", (new, _now(), r["id"]))
                    n += 1
            _commit_with_retry(conn)
            return n
        finally:
            conn.close()


def set_episode_source_local_paths(provider_id: int, path_by_stream_id: dict[str, str]) -> dict[str, int]:
    """Episode counterpart to set_movie_source_local_paths. Returns
    {stream_id: series_id} (not episode_id) -- DVR category placement
    targets a whole series, matching bulk_place_series_in_category's shape,
    the same as every other series import path in this codebase; see
    set_movie_source_local_paths's docstring for why this is a dict now
    rather than a bare list."""
    with _WRITE_LOCK:
        if not path_by_stream_id:
            return {}
        conn = _connect()
        try:
            series_id_by_stream_id: dict[str, int] = {}
            for stream_id, local_path in path_by_stream_id.items():
                row = conn.execute(
                    """SELECT episodes.series_id AS series_id FROM episode_sources
                   JOIN episodes ON episodes.id = episode_sources.episode_id
                   WHERE episode_sources.provider_id=? AND episode_sources.provider_stream_id=?""",
                    (provider_id, stream_id),
                ).fetchone()
                if not row:
                    continue
                conn.execute(
                    "UPDATE episode_sources SET local_file_path=? WHERE provider_id=? AND provider_stream_id=?",
                    (local_path, provider_id, stream_id),
                )
                series_id_by_stream_id[stream_id] = row["series_id"]
            _commit_with_retry(conn)
            conn.close()
            return series_id_by_stream_id
        finally:
            conn.close()


def set_movie_source_recording_profile(provider_id: int, stream_id: str, recording_profile_id: int) -> None:
    """Attributes a just-imported DVR-recorded movie source to the profile
    (and therefore the person, via dvr_recording_profiles.dispatcharr_user_id)
    that scheduled it -- see dispatcharr_dvr_importer.import_dvr_recordings'
    Phase 2, where this is called once per (provider_id, stream_id) after
    set_movie_source_local_paths. A recording can match more than one
    profile (vod_db.match_recording_profiles' fan-out -- e.g. two different
    people each set up their own profile for the same show); this column
    only holds a single owner, so the caller picks one (currently: the
    first match) rather than this being a many-to-many attribution. Good
    enough for "whose portal library does this show up in" without a join
    table, at the cost of a shared recording only ever being attributed to
    one of its matching people."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                "UPDATE movie_sources SET recording_profile_id=? WHERE provider_id=? AND provider_stream_id=?",
                (recording_profile_id, provider_id, stream_id),
            )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_episode_source_recording_profile(provider_id: int, stream_id: str, recording_profile_id: int) -> None:
    """Episode counterpart to set_movie_source_recording_profile -- same
    single-owner caveat applies."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                "UPDATE episode_sources SET recording_profile_id=? WHERE provider_id=? AND provider_stream_id=?",
                (recording_profile_id, provider_id, stream_id),
            )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_movie_source_dispatcharr_user_id(provider_id: int, stream_id: str, dispatcharr_user_id: int) -> None:
    """Fallback attribution for a TRUE single (portal_routes.
    portal_schedule_single's 'Record this episode', no dvr_recording_profiles
    row at all) -- set_movie_source_recording_profile can't apply since
    there's no profile to point at, but the portal library still needs to
    know whose recording this is. Real gap found live 2026-07-28: every
    single ever recorded was invisible in every portal user's own Library,
    since list_portal_library_movies/episodes only ever joined through a
    profile. Only called when dispatcharr_dvr_importer's attribution pass
    found no profile match for this stream_id at all -- a profile-owned
    recording keeps using that path instead, unchanged."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                "UPDATE movie_sources SET dispatcharr_user_id=? WHERE provider_id=? AND provider_stream_id=?",
                (dispatcharr_user_id, provider_id, stream_id),
            )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_episode_source_dispatcharr_user_id(provider_id: int, stream_id: str, dispatcharr_user_id: int) -> None:
    """Episode counterpart to set_movie_source_dispatcharr_user_id."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                "UPDATE episode_sources SET dispatcharr_user_id=? WHERE provider_id=? AND provider_stream_id=?",
                (dispatcharr_user_id, provider_id, stream_id),
            )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def add_movie_source_owner(provider_id: int, stream_id: str, dispatcharr_user_id: int) -> None:
    """Registers one more person as having this recording in their own
    Library -- additive, not exclusive (see movie_source_owners' own table
    comment for why: two people's recording profiles can legitimately match
    the same airing, or one person schedules something another already has).
    INSERT OR IGNORE against the source's UNIQUE(movie_source_id,
    dispatcharr_user_id) constraint, so calling this again for someone
    who's already an owner is a harmless no-op. Silently does nothing if
    this stream_id has no movie_sources row yet (caller ordering issue,
    not this function's problem to raise on)."""
    conn = _connect()
    try:
        conn.execute(
            """INSERT OR IGNORE INTO movie_source_owners (movie_source_id, dispatcharr_user_id, added_at)
           SELECT id, ?, ? FROM movie_sources WHERE provider_id=? AND provider_stream_id=?""",
            (dispatcharr_user_id, _now(), provider_id, stream_id),
        )
        _commit_with_retry(conn)
        conn.close()
    finally:
        conn.close()


def add_episode_source_owner(provider_id: int, stream_id: str, dispatcharr_user_id: int) -> None:
    """Episode counterpart to add_movie_source_owner."""
    conn = _connect()
    try:
        conn.execute(
            """INSERT OR IGNORE INTO episode_source_owners (episode_source_id, dispatcharr_user_id, added_at)
           SELECT id, ?, ? FROM episode_sources WHERE provider_id=? AND provider_stream_id=?""",
            (dispatcharr_user_id, _now(), provider_id, stream_id),
        )
        _commit_with_retry(conn)
        conn.close()
    finally:
        conn.close()


def attach_portal_user_to_existing_recording(provider_id: int, stream_id: str, dispatcharr_user_id: int) -> bool:
    """portal_schedule_single's "someone else already recorded this" path --
    a Dispatcharr Recording with a matching identity already exists, so
    instead of creating a duplicate (Dispatcharr wouldn't allow it anyway)
    or flatly refusing, this attaches the calling person as an additional
    owner of whatever VOD Manager already imported for that same
    provider_stream_id, movie or episode, whichever it turns out to be.
    Returns False (does nothing) if this stream_id hasn't been imported
    yet -- still recording, or completed but not yet swept by the importer
    -- there's no source row to attach ownership to yet; the caller falls
    back to add_pending_recording_claim in that case, so the person still
    gets attached once it does import."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            movie_source = conn.execute(
                "SELECT id FROM movie_sources WHERE provider_id=? AND provider_stream_id=?", (provider_id, stream_id)
            ).fetchone()
            if movie_source:
                conn.execute(
                    "INSERT OR IGNORE INTO movie_source_owners (movie_source_id, dispatcharr_user_id, added_at) VALUES (?,?,?)",
                    (movie_source["id"], dispatcharr_user_id, _now()),
                )
                _commit_with_retry(conn)
                conn.close()
                return True
            episode_source = conn.execute(
                "SELECT id FROM episode_sources WHERE provider_id=? AND provider_stream_id=?", (provider_id, stream_id)
            ).fetchone()
            if episode_source:
                conn.execute(
                    "INSERT OR IGNORE INTO episode_source_owners (episode_source_id, dispatcharr_user_id, added_at) VALUES (?,?,?)",
                    (episode_source["id"], dispatcharr_user_id, _now()),
                )
                _commit_with_retry(conn)
                conn.close()
                return True
            conn.close()
            return False
        finally:
            conn.close()


def add_pending_recording_claim(provider_id: int, channel_id: int, identity_key: str, dispatcharr_user_id: int) -> None:
    """Records that this person also wants whatever recording eventually
    matches this (provider, channel, identity) triple -- see
    pending_recording_claims' own table comment. consume_pending_recording_
    claims (called from dispatcharr_dvr_importer once that recording
    actually imports) is what turns this into a real ownership row."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                "INSERT INTO pending_recording_claims (provider_id, channel_id, identity_key, dispatcharr_user_id, created_at) VALUES (?,?,?,?,?)",
                (provider_id, channel_id, identity_key, dispatcharr_user_id, _now()),
            )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def consume_pending_recording_claims(provider_id: int, channel_id: int, identity_key: str) -> list[int]:
    """Called by dispatcharr_dvr_importer for every recording it just
    imported -- returns every dispatcharr_user_id that claimed this exact
    (provider, channel, identity) triple via add_pending_recording_claim,
    and deletes those claim rows in the same call (single-use: once
    consumed here, the caller is about to add each of these as a real
    owner, so the claim has done its job)."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT id, dispatcharr_user_id FROM pending_recording_claims WHERE provider_id=? AND channel_id=? AND identity_key=?",
                (provider_id, channel_id, identity_key),
            ).fetchall()
            if rows:
                conn.executemany("DELETE FROM pending_recording_claims WHERE id=?", [(r["id"],) for r in rows])
                _commit_with_retry(conn)
            conn.close()
            return [r["dispatcharr_user_id"] for r in rows]
        finally:
            conn.close()


def cleanup_stale_recording_claims(max_age_days: int = 7) -> int:
    """A claim whose target recording never actually completes/imports
    (cancelled, failed, or the person just gave up and never checked back)
    would otherwise sit here forever -- called once per dispatcharr_dvr_
    importer run, cheap (this table stays tiny in practice) and bounded."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            cutoff = str(time.time() - max_age_days * 86400)
            cur = conn.execute("DELETE FROM pending_recording_claims WHERE created_at < ?", (cutoff,))
            _commit_with_retry(conn)
            conn.close()
            return cur.rowcount
        finally:
            conn.close()


def list_owned_movies_oldest_first(provider_id: int, dispatcharr_user_id: int) -> list[dict]:
    """Ordered oldest-first by when THIS person became an owner (their own
    movie_source_owners.added_at), not necessarily the source row's own
    added_at -- for quota_policy='delete_oldest' eviction, "oldest" means
    oldest FOR THIS PERSON, since a shared recording's source could predate
    when they specifically were attached to it (see add_movie_source_owner/
    attach_portal_user_to_existing_recording)."""
    conn = _connect()
    try:
        rows = conn.execute("""
        SELECT m.id AS movie_id, ms.id AS source_id, mso.added_at
        FROM movie_source_owners mso
        JOIN movie_sources ms ON ms.id = mso.movie_source_id
        JOIN movies m ON m.id = ms.movie_id
        WHERE mso.dispatcharr_user_id = ? AND ms.provider_id = ?
        ORDER BY mso.added_at ASC
    """, (dispatcharr_user_id, provider_id)).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def list_owned_episodes_oldest_first(provider_id: int, dispatcharr_user_id: int) -> list[dict]:
    """Episode counterpart to list_owned_movies_oldest_first."""
    conn = _connect()
    try:
        rows = conn.execute("""
        SELECT e.id AS episode_id, es.id AS source_id, eso.added_at
        FROM episode_source_owners eso
        JOIN episode_sources es ON es.id = eso.episode_source_id
        JOIN episodes e ON e.id = es.episode_id
        WHERE eso.dispatcharr_user_id = ? AND es.provider_id = ?
        ORDER BY eso.added_at ASC
    """, (dispatcharr_user_id, provider_id)).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def sync_quota_warnings_sent(provider_id: int, dispatcharr_user_id: int, currently_met_thresholds: set[int]) -> set[int]:
    """Reconciles quota_warnings_sent against which thresholds this
    person's CURRENT usage actually meets -- clears any previously-sent
    threshold no longer met (so crossing it again later re-warns instead of
    staying permanently suppressed) and records every currently-met
    threshold. Returns only the NEWLY crossed thresholds from this call;
    the caller (dispatcharr_dvr_importer) only sends a notification for
    those, not ones already warned about in an earlier pass."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            already = {r["threshold_pct"] for r in conn.execute(
                "SELECT threshold_pct FROM quota_warnings_sent WHERE provider_id=? AND dispatcharr_user_id=?",
                (provider_id, dispatcharr_user_id),
            ).fetchall()}
            for t in already - currently_met_thresholds:
                conn.execute(
                    "DELETE FROM quota_warnings_sent WHERE provider_id=? AND dispatcharr_user_id=? AND threshold_pct=?",
                    (provider_id, dispatcharr_user_id, t),
                )
            newly_crossed = currently_met_thresholds - already
            for t in newly_crossed:
                conn.execute(
                    "INSERT OR IGNORE INTO quota_warnings_sent (provider_id, dispatcharr_user_id, threshold_pct, sent_at) VALUES (?,?,?,?)",
                    (provider_id, dispatcharr_user_id, t, _now()),
                )
            _commit_with_retry(conn)
            conn.close()
            return newly_crossed
        finally:
            conn.close()


def remove_movie_library_owner(movie_id: int, provider_id: int, dispatcharr_user_id: int) -> dict:
    """The portal-facing 'remove from my Library' action -- removes only
    the calling person's own ownership row. The underlying movie_sources
    row (and its file on disk, if any) is only deleted once NO owner
    remains at all, i.e. reference-counted deletion: a recording shared by
    two people via add_movie_source_owner survives on disk for the one who
    keeps it after the other removes theirs. Real requirement from the
    user, 2026-07-28.

    The file is deliberately left alone if any OTHER source row (any
    movie/episode, any provider) still points at that exact path --
    defensive, given a real duplicate-row bug found live this same session
    where two different source rows ended up pointing at the same file; far
    better to leak a file than to delete one a different, unrelated row
    still depends on."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            source = conn.execute(
                "SELECT id, local_file_path FROM movie_sources WHERE movie_id=? AND provider_id=?",
                (movie_id, provider_id),
            ).fetchone()
            if not source:
                conn.close()
                return {"removed": False, "fully_deleted": False}
            source_id = source["id"]
            conn.execute(
                "DELETE FROM movie_source_owners WHERE movie_source_id=? AND dispatcharr_user_id=?",
                (source_id, dispatcharr_user_id),
            )
            remaining = conn.execute(
                "SELECT COUNT(*) c FROM movie_source_owners WHERE movie_source_id=?", (source_id,)
            ).fetchone()["c"]
            file_path = None
            fully_deleted = False
            if remaining == 0:
                fully_deleted = True
                if source["local_file_path"]:
                    other_ref = conn.execute(
                        """SELECT 1 FROM movie_sources WHERE local_file_path=? AND id!=?
                       UNION SELECT 1 FROM episode_sources WHERE local_file_path=? LIMIT 1""",
                        (source["local_file_path"], source_id, source["local_file_path"]),
                    ).fetchone()
                    if not other_ref:
                        file_path = source["local_file_path"]
                conn.execute("DELETE FROM movie_sources WHERE id=?", (source_id,))
                _purge_if_sourceless_movie(conn, movie_id)
            _commit_with_retry(conn)
            conn.close()
            if fully_deleted:
                _delete_file_if_present(file_path)
            return {"removed": True, "fully_deleted": fully_deleted}
        finally:
            conn.close()


def remove_episode_library_owner(episode_id: int, provider_id: int, dispatcharr_user_id: int) -> dict:
    """Episode counterpart to remove_movie_library_owner."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            source = conn.execute(
                "SELECT id, local_file_path FROM episode_sources WHERE episode_id=? AND provider_id=?",
                (episode_id, provider_id),
            ).fetchone()
            if not source:
                conn.close()
                return {"removed": False, "fully_deleted": False}
            source_id = source["id"]
            conn.execute(
                "DELETE FROM episode_source_owners WHERE episode_source_id=? AND dispatcharr_user_id=?",
                (source_id, dispatcharr_user_id),
            )
            remaining = conn.execute(
                "SELECT COUNT(*) c FROM episode_source_owners WHERE episode_source_id=?", (source_id,)
            ).fetchone()["c"]
            file_path = None
            fully_deleted = False
            episode_row = conn.execute("SELECT series_id FROM episodes WHERE id=?", (episode_id,)).fetchone()
            if remaining == 0:
                fully_deleted = True
                if source["local_file_path"]:
                    other_ref = conn.execute(
                        """SELECT 1 FROM episode_sources WHERE local_file_path=? AND id!=?
                       UNION SELECT 1 FROM movie_sources WHERE local_file_path=? LIMIT 1""",
                        (source["local_file_path"], source_id, source["local_file_path"]),
                    ).fetchone()
                    if not other_ref:
                        file_path = source["local_file_path"]
                conn.execute("DELETE FROM episode_sources WHERE id=?", (source_id,))
                _purge_if_sourceless_episode(conn, episode_id)
                if episode_row:
                    _purge_if_sourceless_series(conn, episode_row["series_id"])
            _commit_with_retry(conn)
            conn.close()
            if fully_deleted:
                _delete_file_if_present(file_path)
            return {"removed": True, "fully_deleted": fully_deleted}
        finally:
            conn.close()


# ── DVR recording profiles (Phase 2) ────────────────────────────────────────
# Per-person/per-schedule routing on top of a DVR provider's own default
# categories -- see dispatcharr_dvr_client.schedule_channel_recordings and
# dispatcharr_dvr_importer's profile-matching pass.

def create_recording_profile(
    provider_id: int, label: str, title: str,
    tvg_id: str | None = None, title_mode: str = "exact",
    description: str | None = None, description_mode: str = "contains",
    mode: str = "all", channel_id: int | None = None,
    target_movie_category_id: int | None = None, target_series_category_id: int | None = None,
    dispatcharr_user_id: int | None = None, backfill_mode: str | None = None,
) -> int:
    """backfill_mode is None/'off' (default -- always record via DVR even if
    the title already exists in the pool from another provider), 'pointer'
    (place the existing item into this rule's target category instead of
    recording, no new disk cost -- see vod_db.find_pool_backfill_match /
    dispatcharr_dvr_importer._try_backfill), or 'download' (same match, but
    also pulls a durable local copy from the source provider first, so the
    item survives that provider going down -- per the user's explicit
    reasoning, 2026-07-27, that a pointer-only "recording" a person believes
    is safe could otherwise vanish out from under them)."""
    conn = _connect()
    try:
        cur = conn.execute(
            """INSERT INTO dvr_recording_profiles
           (provider_id, label, tvg_id, title, title_mode, description, description_mode,
            mode, channel_id, target_movie_category_id, target_series_category_id,
            dispatcharr_user_id, backfill_mode, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (provider_id, label, tvg_id or None, title, title_mode, description or None, description_mode,
             mode, channel_id, target_movie_category_id, target_series_category_id,
             dispatcharr_user_id, backfill_mode or None, _now()),
        )
        profile_id = cur.lastrowid
        _commit_with_retry(conn)
        conn.close()
        return profile_id
    finally:
        conn.close()


def list_recording_profiles(provider_id: int | None = None) -> list[dict]:
    conn = _connect()
    try:
        if provider_id is not None:
            rows = conn.execute(
                "SELECT * FROM dvr_recording_profiles WHERE provider_id=? ORDER BY label", (provider_id,)
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM dvr_recording_profiles ORDER BY label").fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_recording_profile(profile_id: int) -> dict | None:
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM dvr_recording_profiles WHERE id=?", (profile_id,)).fetchone()
        conn.close()
        return dict(row) if row else None
    finally:
        conn.close()


def delete_recording_profile(profile_id: int) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("DELETE FROM dvr_recording_profiles WHERE id=?", (profile_id,))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_recording_profile_monitored(profile_id: int, monitored: bool) -> None:
    """Independent of whether the rule still actively schedules recordings
    -- monitored only controls whether this show's gaps surface on the
    dedicated Missing Episodes page. Unmonitoring a rule is how an admin
    opts a show out of that page's clutter without deleting (and thereby
    cancelling) the rule's own real Dispatcharr recordings."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE dvr_recording_profiles SET monitored=? WHERE id=?", (1 if monitored else 0, profile_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def match_recording_profiles(provider_id: int, title: str, tvg_id: str | None) -> list[dict]:
    """Matches a completed recording back to every profile that scheduled it
    -- plural, not singular: two different people can each set up their own
    profile for the same show (one scoped to a specific EPG channel, one
    left blank to match any channel, or simply two blank-tvg_id profiles),
    and a single recording can legitimately satisfy more than one of them.
    The caller places the recording into the union of every matched
    profile's target categories rather than picking just one winner.

    Dispatcharr's own Recording data carries no rule reference at all
    (confirmed via its OpenAPI schema and real captured recordings), but its
    series-rules resource is itself identified purely by (title, tvg_id) --
    its own DELETE endpoint takes exactly those two params, no id -- so
    that's the same pair used here. A profile with no tvg_id set matches
    across any channel (mirrors Dispatcharr's own "blank tvg_id = search all
    channels" behavior); a profile scoped to a specific tvg_id only matches
    a recording that actually aired on that channel.

    Note this is a purely local/VOD-Manager-side fan-out. Confirmed by
    reading Dispatcharr's own evaluate_series_rules_impl (apps/channels/
    tasks.py, dispatch-test v0.27.2, 2026-07-26): it builds ONE
    existing_program_keys set -- keyed by the airing's own (tvg_id,
    start_time, end_time), not by which rule matched it -- shared across
    every rule in the same evaluation pass. So even when both a
    channel-scoped rule and a channel-agnostic rule match the very same
    airing, whichever rule the loop reaches first creates the Recording and
    adds that key; the other rule's query hits the same key and is skipped.
    Exactly one physical recording is ever produced for a given airing
    regardless of how many rules (or VOD Manager profiles) matched it, so
    "multiple profiles matching" here really does mean multiple people
    sharing that one recording's copies-into-categories fan-out, not
    multiple independent recordings or duplicate downloads."""
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT * FROM dvr_recording_profiles WHERE provider_id=? AND title=?", (provider_id, title)
        ).fetchall()
        conn.close()
        candidates = [dict(r) for r in rows]
        return [c for c in candidates if not c["tvg_id"] or c["tvg_id"] == tvg_id]
    finally:
        conn.close()


# ── Multi-source ordering (failover priority) ────────────────────────────────
# Every query that picks/orders a movie's or episode's sources when more than
# one provider has it -- config.get_stream_priority_mode() is user-definable
# (Curation & Maintenance), default "provider" (today's original, unchanged
# behavior: highest provider.priority wins, recency as tiebreak).

_QUALITY_TIER_SQL_TEMPLATE = """CASE
    WHEN ({a}.raw_name LIKE '%4K%' OR {a}.raw_name LIKE '%UHD%' OR {a}.provider_category_name LIKE '%4K%' OR {a}.provider_category_name LIKE '%UHD%') THEN 3
    WHEN ({a}.raw_name LIKE '%FHD%' OR {a}.raw_name LIKE '%1080%' OR {a}.provider_category_name LIKE '%FHD%' OR {a}.provider_category_name LIKE '%1080%') THEN 2
    WHEN ({a}.raw_name LIKE '%HD%' OR {a}.raw_name LIKE '%720%' OR {a}.provider_category_name LIKE '%HD%' OR {a}.provider_category_name LIKE '%720%') THEN 1
    ELSE 0
END"""
# SQLite's LIKE is case-insensitive for ASCII by default, so this matches
# "4k"/"4K"/"UHD"/"uhd" etc. without needing UPPER()/LOWER(). Order matters:
# UHD/4K checked before the bare "HD"/"720" tier, since "HD" is a substring
# of "UHD" -- CASE stops at the first matching WHEN, so a raw_name containing
# "UHD" hits the tier-3 branch and never reaches the plain-HD check.


# A source that has failed this many times in a row (and hasn't succeeded
# since) is real dead weight -- still tried (a provider can come back), but
# last, after every source without that track record, so playback doesn't
# eat a slow doomed connect attempt first on every request. See
# _source_order_by, record_source_failure/record_source_success.
_FAILING_SOURCE_THRESHOLD = 3


def _source_order_by(source_alias: str, provider_alias: str) -> str:
    """Builds the ORDER BY clause for a multi-source query. source_alias is
    the movie_sources/episode_sources table alias (has raw_name,
    provider_category_name, last_seen_at, consecutive_failures);
    provider_alias is the joined providers table alias (has priority)."""
    quality = _QUALITY_TIER_SQL_TEMPLATE.format(a=source_alias)
    failing = f"(CASE WHEN {source_alias}.consecutive_failures >= {_FAILING_SOURCE_THRESHOLD} THEN 1 ELSE 0 END) ASC"
    mode = get_stream_priority_mode()
    if mode == "quality":
        return f"{failing}, {quality} DESC, {source_alias}.last_seen_at DESC"
    if mode == "quality_then_provider":
        return f"{failing}, {quality} DESC, {provider_alias}.priority DESC, {source_alias}.last_seen_at DESC"
    if mode == "provider_then_quality":
        return f"{failing}, {provider_alias}.priority DESC, {quality} DESC, {source_alias}.last_seen_at DESC"
    return f"{failing}, {provider_alias}.priority DESC, {source_alias}.last_seen_at DESC"


def find_pool_backfill_match(title: str, program: dict) -> dict | None:
    """Backfill support (opt-in per rule via dvr_recording_profiles.
    backfill_mode): before scheduling a fresh DVR recording, checks whether
    this exact episode/movie already sits in the pool from a regular
    (non-DVR) provider -- if so, the rule can place the existing item into
    its target category instead of re-recording it (see
    dispatcharr_dvr_importer._try_backfill).

    Matches on _normalize_title_for_dedup'd title, the same forgiving-but-
    bounded comparison the duplicate-detection pass already trusts
    elsewhere in this file -- exact string equality would miss "Show" vs
    "Show:", the same real-world mismatch that motivated
    _normalize_title_for_dedup in the first place.

    program carrying season/episode (custom_properties, same shape
    dispatcharr_dvr_client.episode_identity_key reads) means it's a series
    airing: matches a series by normalized name, then a specific episode by
    season+episode number within it. No season/episode means a movie:
    matches by normalized name alone -- EPG program data essentially never
    carries a reliable year, so year isn't part of this comparison.

    Only ever returns a source whose own provider is itself NOT a
    dispatcharr_dvr provider -- backfilling from another rule's own DVR
    recording isn't "already in the pool from elsewhere," it's just a
    different rule's output, so it's excluded to avoid one rule silently
    eating another's recording instead of doing its own job. Full-table
    scan + Python-side normalization, same tradeoff find_duplicate_groups
    already makes -- pool sizes here are in the thousands, not millions."""
    props = program.get("custom_properties") or {}
    season, episode = props.get("season"), props.get("episode")
    normalized = _normalize_title_for_dedup(title)
    conn = _connect()
    try:
        if season is not None and episode is not None:
            series_rows = conn.execute("SELECT id, name FROM series").fetchall()
            series_id = next((r["id"] for r in series_rows if _normalize_title_for_dedup(r["name"]) == normalized), None)
            if series_id is None:
                conn.close()
                return None
            ep_row = conn.execute(
                "SELECT id FROM episodes WHERE series_id=? AND season_number=? AND episode_number=?",
                (series_id, season, episode),
            ).fetchone()
            if not ep_row:
                conn.close()
                return None
            source = conn.execute(f"""
            SELECT es.id, es.provider_id, es.provider_stream_id, es.container_extension, es.file_size_bytes, es.local_file_path
            FROM episode_sources es JOIN providers p ON p.id = es.provider_id
            WHERE es.episode_id=? AND p.provider_type != 'dispatcharr_dvr' AND p.is_active=1
            ORDER BY {_source_order_by('es', 'p')} LIMIT 1
        """, (ep_row["id"],)).fetchone()
            conn.close()
            return {"type": "series", "series_id": series_id, "episode_id": ep_row["id"], "source": dict(source)} if source else None
        movie_rows = conn.execute("SELECT id, name FROM movies").fetchall()
        movie_id = next((r["id"] for r in movie_rows if _normalize_title_for_dedup(r["name"]) == normalized), None)
        if movie_id is None:
            conn.close()
            return None
        source = conn.execute(f"""
        SELECT ms.id, ms.provider_id, ms.provider_stream_id, ms.container_extension, ms.file_size_bytes, ms.local_file_path
        FROM movie_sources ms JOIN providers p ON p.id = ms.provider_id
        WHERE ms.movie_id=? AND p.provider_type != 'dispatcharr_dvr' AND p.is_active=1
        ORDER BY {_source_order_by('ms', 'p')} LIMIT 1
    """, (movie_id,)).fetchone()
        conn.close()
        return {"type": "movie", "movie_id": movie_id, "source": dict(source)} if source else None
    finally:
        conn.close()


def find_series_by_title(title: str) -> dict | None:
    """Same normalized-title match find_pool_backfill_match already trusts,
    factored out as its own lookup for vod_manager-8p1.2's Portal past-
    seasons backfill: needs the full series row (specifically tmdb_id) up
    front to know whether a canonical episode list is even available to
    diff against, before doing any per-episode work."""
    normalized = _normalize_title_for_dedup(title)
    conn = _connect()
    try:
        row = next(
            (r for r in conn.execute("SELECT id, name FROM series").fetchall()
             if _normalize_title_for_dedup(r["name"]) == normalized),
            None,
        )
        conn.close()
        return get_series(row["id"]) if row else None
    finally:
        conn.close()


def find_recording_profile_for_title(provider_id: int, title: str) -> dict | None:
    """Missing-episode resolve's own backfill_mode/target-category source
    when there's no per-episode rule to ask -- an existing Recording Rule
    for this same show (any channel) is the closest signal for "how would
    the admin normally want this handled," so its own backfill_mode and
    target categories are reused rather than defaulting blind. None when no
    rule exists at all -- the caller falls back to the provider's own
    default dvr_movie_category_id/dvr_series_category_id in that case, same
    fallback the main import pass already uses."""
    normalized = _normalize_title_for_dedup(title)
    conn = _connect()
    try:
        rows = conn.execute("SELECT * FROM dvr_recording_profiles WHERE provider_id=?", (provider_id,)).fetchall()
        conn.close()
        return next((dict(r) for r in rows if _normalize_title_for_dedup(r["title"]) == normalized), None)
    finally:
        conn.close()


def record_unresolved_missing_episode(series_id: int, season_number: int, episode_number: int, episode_name: str | None) -> None:
    conn = _connect()
    try:
        conn.execute(
            """INSERT INTO dvr_unresolved_missing_episodes (series_id, season_number, episode_number, episode_name, checked_at)
           VALUES (?,?,?,?,?)
           ON CONFLICT(series_id, season_number, episode_number) DO UPDATE SET
               episode_name=excluded.episode_name, checked_at=excluded.checked_at""",
            (series_id, season_number, episode_number, episode_name, _now()),
        )
        _commit_with_retry(conn)
        conn.close()
    finally:
        conn.close()


def clear_unresolved_missing_episode(series_id: int, season_number: int, episode_number: int) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                "DELETE FROM dvr_unresolved_missing_episodes WHERE series_id=? AND season_number=? AND episode_number=?",
                (series_id, season_number, episode_number),
            )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def list_unresolved_missing_episodes(series_id: int | None = None) -> list[dict]:
    conn = _connect()
    try:
        if series_id is not None:
            rows = conn.execute(
                """SELECT u.*, s.name AS series_name FROM dvr_unresolved_missing_episodes u
               JOIN series s ON s.id = u.series_id WHERE u.series_id=?
               ORDER BY u.season_number, u.episode_number""",
                (series_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT u.*, s.name AS series_name FROM dvr_unresolved_missing_episodes u
               JOIN series s ON s.id = u.series_id
               ORDER BY u.checked_at DESC""",
            ).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


# ── Failed DVR recording replacements ───────────────────────────────────────
# See dvr_recording_failures' CREATE TABLE comment above and
# dispatcharr_dvr_importer.reschedule_failed_recordings for the full cascade.

def upsert_recording_failure(
    provider_id: int, dispatcharr_recording_id: int, title: str,
    season_number: int | None, episode_number: int | None, original_channel_id: int | None,
    interrupted_reason: str | None, outcome: str, replacement_channel_id: int | None,
) -> None:
    """outcome='unresolved' rows are meant to be called again on a later
    poll cycle (see reschedule_failed_recordings) -- the ON CONFLICT branch
    lets a retry's fresh outcome/replacement_channel_id/detected_at
    overwrite the previous attempt's, so a row that goes unresolved ->
    rescheduled across cycles just updates in place rather than needing a
    separate transition path."""
    conn = _connect()
    try:
        conn.execute(
            """INSERT INTO dvr_recording_failures
           (provider_id, dispatcharr_recording_id, title, season_number, episode_number,
            original_channel_id, interrupted_reason, outcome, replacement_channel_id, detected_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(provider_id, dispatcharr_recording_id) DO UPDATE SET
               outcome=excluded.outcome, replacement_channel_id=excluded.replacement_channel_id,
               detected_at=excluded.detected_at""",
            (provider_id, dispatcharr_recording_id, title, season_number, episode_number,
             original_channel_id, interrupted_reason, outcome, replacement_channel_id, _now()),
        )
        _commit_with_retry(conn)
        conn.close()
    finally:
        conn.close()


def list_recording_failures(provider_id: int | None = None) -> list[dict]:
    conn = _connect()
    try:
        if provider_id is not None:
            rows = conn.execute(
                "SELECT * FROM dvr_recording_failures WHERE provider_id=? ORDER BY detected_at DESC", (provider_id,)
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM dvr_recording_failures ORDER BY detected_at DESC").fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_recording_failure(provider_id: int, dispatcharr_recording_id: int) -> dict | None:
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT * FROM dvr_recording_failures WHERE provider_id=? AND dispatcharr_recording_id=?",
            (provider_id, dispatcharr_recording_id),
        ).fetchone()
        conn.close()
        return dict(row) if row else None
    finally:
        conn.close()


# ── Failed VOD stream playback attempts ─────────────────────────────────────
# See vod_stream_failures' CREATE TABLE comment above and
# xc_server._proxy_vod_stream, the only writer.

_MAX_STORED_STREAM_FAILURES = 500


def log_stream_failure(
    kind: str, title: str, username: str | None, attempts: list[dict], final_reason: str,
    movie_id: int | None = None, episode_id: int | None = None,
    client_ip: str | None = None, xc_client_id: int | None = None, recoverable: bool = False,
) -> None:
    """client_ip/xc_client_id: the caller's real identity, distinct from
    `username` above (only the shared VOD-relay/XC-client login, e.g. one
    whole Dispatcharr instance's credential, never the actual viewer) --
    xc_server._authenticate already resolves both at auth time; this just
    keeps them instead of discarding them right after. xc_client_id is
    deliberately not a DB-level FK, same "always a snapshot" contract as
    title/kind/attempts already have -- resolved back to a label via an
    app-level join in list_stream_failures_grouped."""
    with _WRITE_LOCK:
        import json
        conn = _connect()
        try:
            conn.execute(
                "INSERT INTO vod_stream_failures (kind, title, username, attempts, final_reason, created_at, movie_id, episode_id, client_ip, xc_client_id, recoverable) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (kind, title, username, json.dumps(attempts), final_reason, _now(), movie_id, episode_id, client_ip, xc_client_id, int(recoverable)),
            )
            conn.execute(
                "DELETE FROM vod_stream_failures WHERE id NOT IN "
                "(SELECT id FROM vod_stream_failures ORDER BY created_at DESC, id DESC LIMIT ?)",
                (_MAX_STORED_STREAM_FAILURES,),
            )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def clear_recovered_stream_failures(
    kind: str, title: str, username: str | None,
    movie_id: int | None = None, episode_id: int | None = None,
    client_ip: str | None = None, xc_client_id: int | None = None,
    window_seconds: int = 120,
) -> int:
    """Remove recent RECOVERABLE failure rows (a genuine mid-stream break,
    see log_stream_failure's recoverable param) superseded by a successful
    range request. Never touches a terminal failure (every source failed
    before playback ever started) -- a later successful stream open there is
    a new attempt, not this failure resolving, so that row must stay visible
    in Failed Streams."""
    if movie_id is None and episode_id is None:
        return 0
    cutoff = str(time.time() - max(0, window_seconds))
    clauses = ["kind = ?", "title = ?", "created_at >= ?", "recoverable = 1"]
    params: list = [kind, title, cutoff]
    if movie_id is not None:
        clauses.append("movie_id = ?")
        params.append(movie_id)
    else:
        clauses.append("episode_id = ?")
        params.append(episode_id)
    clauses.append("(username = ? OR (username IS NULL AND ? IS NULL))")
    params.extend([username, username])
    if client_ip is not None:
        clauses.append("(client_ip = ? OR client_ip IS NULL)")
        params.append(client_ip)
    if xc_client_id is not None:
        clauses.append("(xc_client_id = ? OR xc_client_id IS NULL)")
        params.append(xc_client_id)
    with _WRITE_LOCK:
        conn = _connect()
        try:
            cur = conn.execute(
                f"DELETE FROM vod_stream_failures WHERE {' AND '.join(clauses)}", params
            )
            deleted = cur.rowcount
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()
    return deleted


def record_source_failure(kind: str, source_id: int) -> None:
    """Bumps one specific source's own failure streak -- called on every
    per-source failure in xc_server._proxy_vod_stream's failover loop, not
    just when every source is exhausted. Real motivating case (2026-08-01):
    a series airing fine overall because one good provider (e.g. 4KLive)
    covers most episodes masks a second provider (e.g. Mega-OTT) whose
    copies are almost entirely broken -- vod_stream_failures alone would
    never surface that, since fallback to the good provider means no
    request ever actually failed outright. See _source_order_by, which
    reads this to try a source with a live failure streak last instead of
    first, and record_source_success, which clears it."""
    # Runs under _WRITE_LOCK for the same reason record_xc_client_seen does
    # (see its docstring) -- called on every single failed stream attempt in
    # xc_server._proxy_vod_stream's failover loop, so it's exactly the kind
    # of small-but-frequent write that can otherwise race a heavy writer
    # (a bulk import/enrich pass) past sqlite3's busy_timeout and surface as
    # an unhandled 500. Real user report 2026-09-06: this exact race hit
    # record_source_success below (same table, same call site's neighbor)
    # and turned an already-successful upstream connection (status=200) into
    # a dead request -- the video was right there and never got served over
    # a stats update failing.
    table = "movie_sources" if kind == "movie" else "episode_sources"
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                f"UPDATE {table} SET consecutive_failures = consecutive_failures + 1, last_failed_at = ? WHERE id = ?",
                (_now(), source_id),
            )
            if kind == "movie":
                # Hide a movie from client listings the moment every one of its
                # active, enabled-language sources has crossed the failure
                # threshold (ported from knmplace's fork) -- otherwise a movie
                # whose every provider copy is dead still gets advertised as
                # playable, and a client just gets a dead stream with no signal
                # anything is wrong. list_blocked_movies surfaces these for an
                # admin to test/fix; record_source_success below clears the
                # block the moment any source actually works again.
                row = conn.execute("SELECT movie_id FROM movie_sources WHERE id=?", (source_id,)).fetchone()
                if row:
                    lang_clause, lang_params = _enabled_languages_clause("ms.language")
                    conn.execute(f"""
                    UPDATE movies SET stream_blocked=1, stream_blocked_at=?
                    WHERE id=? AND stream_blocked=0
                      AND EXISTS (
                          SELECT 1 FROM movie_sources ms JOIN providers p ON p.id=ms.provider_id
                          WHERE ms.movie_id=? AND p.is_active=1 AND {lang_clause}
                      )
                      AND NOT EXISTS (
                          SELECT 1 FROM movie_sources ms JOIN providers p ON p.id=ms.provider_id
                          WHERE ms.movie_id=? AND p.is_active=1 AND {lang_clause}
                            AND ms.consecutive_failures < {_FAILING_SOURCE_THRESHOLD}
                      )
                """, (_now(), row["movie_id"], row["movie_id"], *lang_params,
                          row["movie_id"], *lang_params))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def record_source_success(kind: str, source_id: int) -> None:
    """Clears a source's failure streak the moment it actually works again --
    a provider that was down can come back, and a source that's currently
    serving successfully shouldn't stay deprioritized on its past record.

    Runs under _WRITE_LOCK -- see record_source_failure's identical note
    just above; this is the specific call site a real user's log confirmed
    losing the race and 500ing an otherwise-successful stream open."""
    table = "movie_sources" if kind == "movie" else "episode_sources"
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                f"UPDATE {table} SET consecutive_failures = 0, last_failed_at = NULL WHERE id = ? AND consecutive_failures != 0",
                (source_id,),
            )
            if kind == "movie":
                conn.execute("""
                UPDATE movies SET stream_blocked=0, stream_blocked_at=NULL
                WHERE id=(SELECT movie_id FROM movie_sources WHERE id=?) AND stream_blocked=1
            """, (source_id,))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def _current_best_source(kind: str, movie_id: int | None, episode_id: int | None) -> dict | None:
    """The source that would actually be tried first right now for this
    specific movie/episode -- reuses list_movie/episode_sources_for_streaming,
    the exact same ordering xc_server._proxy_vod_stream's failover loop uses
    to pick source order, so this can never drift from what actually plays.
    Returns None if the row was since deleted (movie_id/episode_id NULL) or
    has no active-provider source at all."""
    if movie_id:
        sources = list_movie_sources_for_streaming(movie_id)
    elif episode_id:
        sources = list_episode_sources_for_streaming(episode_id)
    else:
        return None
    if not sources:
        return None
    top = sources[0]
    return {
        "provider_name": top["provider_name"],
        "is_failing": top["consecutive_failures"] >= _FAILING_SOURCE_THRESHOLD,
        "consecutive_failures": top["consecutive_failures"],
    }


def _series_providers(series_id: int) -> list[str]:
    """Distinct providers with ANY source across the whole series -- not just
    the one episode a given failure happened on. Providers only ever attach
    at the episode level, so without this an admin has no way to see the
    full picture without opening every episode individually."""
    conn = _connect()
    try:
        rows = conn.execute("""
        SELECT DISTINCT p.name AS provider_name
        FROM episode_sources es
        JOIN episodes e ON e.id = es.episode_id
        JOIN providers p ON p.id = es.provider_id
        WHERE e.series_id = ?
        ORDER BY p.name
    """, (series_id,)).fetchall()
        conn.close()
        return [r["provider_name"] for r in rows]
    finally:
        conn.close()


def list_stream_failures(limit: int = 200) -> list[dict]:
    import json
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT * FROM vod_stream_failures ORDER BY created_at DESC, id DESC LIMIT ?", (limit,)
        ).fetchall()
        conn.close()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["attempts"] = json.loads(d["attempts"])
            except (TypeError, ValueError):
                d["attempts"] = []
            d["current_source"] = _current_best_source(d["kind"], d.get("movie_id"), d.get("episode_id"))
            d["series_providers"] = None
            if d["kind"] == "series" and d.get("episode_id"):
                episode = get_episode(d["episode_id"])
                if episode:
                    d["series_providers"] = _series_providers(episode["series_id"])
            # client_label: who was actually connected, not just the shared
            # VOD-relay/XC-client login `username` above -- see
            # log_stream_failure's docstring. Only set for rows captured after
            # this column existed (older rows show nothing here, same as they
            # show nothing for attempts/providers when that data predates
            # capture); the xc_clients row itself may also since be deleted, in
            # which case this stays None too rather than erroring.
            d["client_label"] = None
            if d.get("xc_client_id"):
                client_conn = _connect()
                try:
                    client_row = client_conn.execute("SELECT label FROM xc_clients WHERE id=?", (d["xc_client_id"],)).fetchone()
                    client_conn.close()
                    if client_row:
                        d["client_label"] = client_row["label"]
                finally:
                    client_conn.close()
            out.append(d)
        return out
    finally:
        conn.close()


def delete_stream_failure(failure_id: int) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("DELETE FROM vod_stream_failures WHERE id=?", (failure_id,))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def clear_stream_failures() -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("DELETE FROM vod_stream_failures")
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def list_blocked_movies() -> list[dict]:
    """Actionable recovery queue for movies hidden after every playable
    fallback repeatedly failed (see record_source_failure's stream_blocked
    logic). Sources remain intact so an admin can test a specific provider
    copy from the Stream Recovery page; record_source_success clears the
    block automatically the moment any source actually works."""
    conn = _connect()
    try:
        movies = conn.execute("""
        SELECT id, name, year, poster_url, stream_blocked_at
        FROM movies WHERE stream_blocked=1
        ORDER BY stream_blocked_at DESC, name
    """).fetchall()
        result = []
        for movie in movies:
            sources = conn.execute("""
            SELECT ms.id AS source_id, ms.provider_id, ms.provider_stream_id,
                   ms.container_extension, ms.consecutive_failures, ms.last_failed_at,
                   p.name AS provider_name
            FROM movie_sources ms JOIN providers p ON p.id=ms.provider_id
            WHERE ms.movie_id=?
            ORDER BY ms.consecutive_failures DESC, p.name
        """, (movie["id"],)).fetchall()
            result.append({**dict(movie), "sources": [dict(source) for source in sources]})
        conn.close()
        return result
    finally:
        conn.close()


# ── DVR per-person resource limits ──────────────────────────────────────────
# Opt-in: a person (a real Dispatcharr login user, identified by their numeric
# id) with no row here has no DVR limit enforced at all. See
# dvr_recording_profiles' dispatcharr_user_id column and vod_routes.py's
# create_recording_profile for how the stream-concurrency check uses this.

def create_dvr_user_limit(
    provider_id: int, dispatcharr_user_id: int, dispatcharr_username: str,
    stream_reserve: int = 0, disk_quota_bytes: int | None = None,
    retention_max_age_days: int | None = None, retention_max_episodes_per_show: int | None = None,
    default_movie_category_id: int | None = None, default_series_category_id: int | None = None,
    quota_policy: str = "hard_fail",
) -> int:
    """quota_policy: 'hard_fail' (new recordings refused once at/over quota,
    see portal_routes.portal_schedule_single/portal_create_recording_rule)
    or 'delete_oldest' (dispatcharr_dvr_importer automatically evicts this
    person's own oldest owned recordings to make room -- reference-counted
    via remove_movie/episode_library_owner, so a recording someone ELSE
    also owns survives). Chosen once at creation per the user's own
    explicit call, 2026-07-28 -- editable later via update_dvr_user_limit
    like every other field here."""
    conn = _connect()
    try:
        cur = conn.execute(
            """INSERT INTO dvr_user_limits
           (provider_id, dispatcharr_user_id, dispatcharr_username, stream_reserve, disk_quota_bytes,
            retention_max_age_days, retention_max_episodes_per_show, default_movie_category_id,
            default_series_category_id, quota_policy, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (provider_id, dispatcharr_user_id, dispatcharr_username, stream_reserve, disk_quota_bytes,
             retention_max_age_days, retention_max_episodes_per_show, default_movie_category_id,
             default_series_category_id, quota_policy, _now()),
        )
        limit_id = cur.lastrowid
        _commit_with_retry(conn)
        conn.close()
        return limit_id
    finally:
        conn.close()


def list_dvr_user_limits(provider_id: int | None = None) -> list[dict]:
    conn = _connect()
    try:
        if provider_id is not None:
            rows = conn.execute(
                "SELECT * FROM dvr_user_limits WHERE provider_id=? ORDER BY dispatcharr_username", (provider_id,)
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM dvr_user_limits ORDER BY dispatcharr_username").fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_dvr_user_limit(provider_id: int, dispatcharr_user_id: int) -> dict | None:
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT * FROM dvr_user_limits WHERE provider_id=? AND dispatcharr_user_id=?",
            (provider_id, dispatcharr_user_id),
        ).fetchone()
        conn.close()
        return dict(row) if row else None
    finally:
        conn.close()


def update_dvr_user_limit(
    limit_id: int, stream_reserve: int, disk_quota_bytes: int | None,
    retention_max_age_days: int | None = None, retention_max_episodes_per_show: int | None = None,
    default_movie_category_id: int | None = None, default_series_category_id: int | None = None,
    quota_policy: str | None = None,
) -> None:
    conn = _connect()
    try:
        if quota_policy is None:
            conn.execute(
                """UPDATE dvr_user_limits SET stream_reserve=?, disk_quota_bytes=?,
               retention_max_age_days=?, retention_max_episodes_per_show=?,
               default_movie_category_id=?, default_series_category_id=? WHERE id=?""",
                (stream_reserve, disk_quota_bytes, retention_max_age_days, retention_max_episodes_per_show,
                 default_movie_category_id, default_series_category_id, limit_id),
            )
        else:
            conn.execute(
                """UPDATE dvr_user_limits SET stream_reserve=?, disk_quota_bytes=?,
               retention_max_age_days=?, retention_max_episodes_per_show=?,
               default_movie_category_id=?, default_series_category_id=?, quota_policy=? WHERE id=?""",
                (stream_reserve, disk_quota_bytes, retention_max_age_days, retention_max_episodes_per_show,
                 default_movie_category_id, default_series_category_id, quota_policy, limit_id),
            )
        _commit_with_retry(conn)
        conn.close()
    finally:
        conn.close()


def delete_dvr_user_limit(limit_id: int) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("DELETE FROM dvr_user_limits WHERE id=?", (limit_id,))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


# ── Portal accounts (end-user self-service DVR login) ──────────────────────
# See the portal_accounts CREATE TABLE comment above for the design
# rationale. Admin-provisioned only -- backend/vod_routes.py's admin-guarded
# CRUD routes call these; backend/portal_routes.py's login flow calls
# get_portal_account_by_username/set_portal_account_totp.

def create_portal_account(
    provider_id: int, dispatcharr_user_id: int, username: str,
    password_salt: str, password_hash: str, email: str | None = None,
) -> int:
    conn = _connect()
    try:
        cur = conn.execute(
            """INSERT INTO portal_accounts
           (provider_id, dispatcharr_user_id, username, password_salt, password_hash, email, created_at)
           VALUES (?,?,?,?,?,?,?)""",
            (provider_id, dispatcharr_user_id, username, password_salt, password_hash, email, _now()),
        )
        account_id = cur.lastrowid
        _commit_with_retry(conn)
        conn.close()
        return account_id
    finally:
        conn.close()


def set_portal_account_email(account_id: int, email: str | None) -> None:
    """Admin edit (Portal Access row) or the person's own self-service
    update (new portal Account tab) both call this -- same underlying
    field, only used for notifications.notify_quota_threshold today
    (see the user's 'Both' call, 2026-07-28: admin always gets warned,
    the person themselves also does if they've set an email here)."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE portal_accounts SET email=? WHERE id=?", (email, account_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def list_portal_accounts(provider_id: int | None = None) -> list[dict]:
    conn = _connect()
    try:
        if provider_id is not None:
            rows = conn.execute(
                "SELECT * FROM portal_accounts WHERE provider_id=? ORDER BY username", (provider_id,)
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM portal_accounts ORDER BY username").fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_portal_account(account_id: int) -> dict | None:
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM portal_accounts WHERE id=?", (account_id,)).fetchone()
        conn.close()
        return dict(row) if row else None
    finally:
        conn.close()


def get_portal_account_by_username(username: str) -> dict | None:
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM portal_accounts WHERE username=?", (username,)).fetchone()
        conn.close()
        return dict(row) if row else None
    finally:
        conn.close()


def set_portal_account_password(account_id: int, password_salt: str, password_hash: str) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                "UPDATE portal_accounts SET password_salt=?, password_hash=? WHERE id=?",
                (password_salt, password_hash, account_id),
            )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_portal_account_totp(account_id: int, totp_secret: str | None, totp_enabled: bool) -> None:
    """Pass totp_secret=None, totp_enabled=False to revoke enrollment (e.g.
    admin-triggered MFA reset) -- the next login forces re-enrollment.
    Resets totp_last_counter -- a fresh/rotated secret invalidates whatever
    counter was tracked against the old one. Use enable_confirmed_totp
    instead when flipping totp_enabled on for the secret that was just
    verified (portal_routes.portal_confirm_mfa) -- that path must NOT wipe
    the counter that same verification just recorded, or the code that
    confirmed enrollment becomes replayable again immediately after."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                "UPDATE portal_accounts SET totp_secret=?, totp_enabled=?, totp_last_counter=NULL WHERE id=?",
                (encrypt_value(totp_secret) if totp_secret else None, int(totp_enabled), account_id),
            )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def enable_confirmed_portal_totp(account_id: int) -> None:
    """Flips totp_enabled=1 for a secret that's already stored (set via
    set_portal_account_totp during enrollment) and already passed
    verification -- deliberately leaves totp_secret and totp_last_counter
    untouched, unlike set_portal_account_totp."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE portal_accounts SET totp_enabled=1 WHERE id=?", (account_id,))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_portal_account_totp_counter(account_id: int, counter: int) -> None:
    """Anti-replay: records the 30s time-step counter of the most recently
    accepted TOTP code so portal_routes._verify_totp_code can reject that
    exact code (or an earlier one) being submitted a second time within its
    own still-valid window -- otherwise a shoulder-surfed/intercepted code
    is usable twice, not just once, for up to ~30s."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE portal_accounts SET totp_last_counter=? WHERE id=?", (counter, account_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def delete_portal_account(account_id: int) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("DELETE FROM portal_accounts WHERE id=?", (account_id,))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


# ── Portal library (completed recordings, scoped to one person) ────────────
# See set_movie_source_recording_profile's docstring for how
# movie_sources.recording_profile_id / episode_sources.recording_profile_id
# get populated (dispatcharr_dvr_importer's Phase 2) and its single-owner
# caveat when a recording matched more than one profile.

def list_portal_library_movies(provider_id: int, dispatcharr_user_id: int) -> list[dict]:
    """category_name is deliberately NOT "whichever VOD category this movie
    happens to sit in" -- a movie can be in the shared curated pool AND be
    this person's DVR recording/backfill at once, with its own unrelated
    category placements from that general import (e.g. an "Emby TV Shows"
    manual category from years ago). Grouping by any-placement-that-wins-a-
    sort_order-tie leaked exactly that kind of irrelevant, un-approved
    category into the portal -- real bug found live 2026-07-29, caught
    before ship. This resolves the actual DVR-relevant category instead:
    the recording rule that captured this specific source
    (dvr_recording_profiles.target_movie_category_id, joined via
    ms.recording_profile_id), or, for a backfilled/pointer source (which
    reuses an existing non-DVR provider's source row and so has no
    recording_profile_id of its own -- see dispatcharr_dvr_importer.
    _apply_pointer_backfill), this person's own configured default
    (dvr_user_limits.default_movie_category_id). Never falls through to the
    general movie_category_placements table at all."""
    conn = _connect()
    try:
        rows = conn.execute("""
        SELECT DISTINCT m.id, m.name, m.year, m.poster_url, m.duration_secs, m.description,
               ms.file_size_bytes, ms.added_at,
               COALESCE(
                   (SELECT c.name FROM dvr_recording_profiles p JOIN categories c ON c.id = p.target_movie_category_id
                    WHERE p.id = ms.recording_profile_id),
                   (SELECT c.name FROM dvr_user_limits ul JOIN categories c ON c.id = ul.default_movie_category_id
                    WHERE ul.provider_id = ? AND ul.dispatcharr_user_id = ?)
               ) AS category_name
        FROM movies m
        JOIN movie_sources ms ON ms.movie_id = m.id
        JOIN movie_source_owners mso ON mso.movie_source_id = ms.id
        WHERE mso.dispatcharr_user_id = ?
        ORDER BY m.name
    """, (provider_id, dispatcharr_user_id, dispatcharr_user_id)).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def list_portal_library_episodes(provider_id: int, dispatcharr_user_id: int) -> list[dict]:
    """category_name: same reasoning and same bug fix as
    list_portal_library_movies -- resolves the DVR-relevant category
    (dvr_recording_profiles.target_series_category_id via
    es.recording_profile_id, falling back to this person's
    dvr_user_limits.default_series_category_id for a backfilled/pointer
    episode), never the general series_category_placements table."""
    conn = _connect()
    try:
        rows = conn.execute("""
        SELECT DISTINCT e.id, e.name, e.description, e.season_number, e.episode_number, e.duration_secs,
               es.file_size_bytes, es.added_at,
               s.id AS series_id, s.name AS series_name, s.poster_url AS series_poster_url, s.description AS series_description,
               COALESCE(
                   (SELECT c.name FROM dvr_recording_profiles p JOIN categories c ON c.id = p.target_series_category_id
                    WHERE p.id = es.recording_profile_id),
                   (SELECT c.name FROM dvr_user_limits ul JOIN categories c ON c.id = ul.default_series_category_id
                    WHERE ul.provider_id = ? AND ul.dispatcharr_user_id = ?)
               ) AS category_name
        FROM episodes e
        JOIN series s ON s.id = e.series_id
        JOIN episode_sources es ON es.episode_id = e.id
        JOIN episode_source_owners eso ON eso.episode_source_id = es.id
        WHERE eso.dispatcharr_user_id = ?
        ORDER BY s.name, e.season_number, e.episode_number
    """, (provider_id, dispatcharr_user_id, dispatcharr_user_id)).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def movie_owned_by_portal_user(movie_id: int, dispatcharr_user_id: int) -> bool:
    conn = _connect()
    try:
        row = conn.execute("""
        SELECT 1 FROM movie_sources ms
        JOIN movie_source_owners mso ON mso.movie_source_id = ms.id
        WHERE ms.movie_id = ? AND mso.dispatcharr_user_id = ? LIMIT 1
    """, (movie_id, dispatcharr_user_id)).fetchone()
        conn.close()
        return row is not None
    finally:
        conn.close()


# A show counts as the user's when any of its episodes is in their library
# (portal poster fallback).
def series_owned_by_portal_user(series_id: int, dispatcharr_user_id: int) -> bool:
    conn = _connect()
    try:
        row = conn.execute("""
        SELECT 1 FROM episodes e
        JOIN episode_sources es ON es.episode_id = e.id
        JOIN episode_source_owners eso ON eso.episode_source_id = es.id
        WHERE e.series_id = ? AND eso.dispatcharr_user_id = ? LIMIT 1
    """, (series_id, dispatcharr_user_id)).fetchone()
        conn.close()
        return row is not None
    finally:
        conn.close()


def episode_owned_by_portal_user(episode_id: int, dispatcharr_user_id: int) -> bool:
    conn = _connect()
    try:
        row = conn.execute("""
        SELECT 1 FROM episode_sources es
        JOIN episode_source_owners eso ON eso.episode_source_id = es.id
        WHERE es.episode_id = ? AND eso.dispatcharr_user_id = ? LIMIT 1
    """, (episode_id, dispatcharr_user_id)).fetchone()
        conn.close()
        return row is not None
    finally:
        conn.close()


def dvr_user_disk_usage_bytes(provider_id: int, dispatcharr_user_id: int) -> dict:
    """A person's usage = sum of file_size_bytes for every movie/episode
    currently placed in any category that any of their profiles targets --
    deliberately reuses movie_category_placements/series_category_placements
    (the same tables Manage Categories/TMDB Lists already read) instead of a
    separate placement-audit table, so usage is directly auditable: whatever
    an admin sees sitting in this person's category is exactly what's being
    summed. Per the fan-out design (c8c6139) and the user's own explicit
    call, a recording shared with someone else's profile still counts in
    full here -- no splitting.

    Splits into actual_bytes (local_file_path IS NOT NULL -- a real local
    copy VOD Manager is actually storing, DVR-recorded or downloaded-for-
    backfill) and virtual_bytes (local_file_path IS NULL -- a backfilled
    pointer into another provider's own stream, nothing stored locally,
    but the explicit design choice -- per the user, 2026-07-27 -- is to
    still count it against quota/retention exactly as if it were real, so
    a person's limit reflects how much library they're accumulating, not
    just how many bytes VOD Manager happens to be storing on their behalf.
    total_bytes (their sum) is what quota enforcement and retention should
    always compare against; actual/virtual are for display, so an admin
    can tell "how much disk is this really costing me" apart from "how
    much library does this person have" when the two diverge."""
    conn = _connect()
    try:
        profiles = conn.execute(
            "SELECT target_movie_category_id, target_series_category_id FROM dvr_recording_profiles "
            "WHERE provider_id=? AND dispatcharr_user_id=?",
            (provider_id, dispatcharr_user_id),
        ).fetchall()
        movie_cat_ids = {p["target_movie_category_id"] for p in profiles if p["target_movie_category_id"]}
        series_cat_ids = {p["target_series_category_id"] for p in profiles if p["target_series_category_id"]}
        # A true single (no profile at all) still lands in this person's own
        # default_movie/series_category_id (dispatcharr_dvr_importer's fallback
        # placement, added 2026-07-28) -- without also counting those categories
        # here, anyone who only ever records singles (e.g. emby, 0 profiles) has
        # movie_cat_ids/series_cat_ids permanently empty and usage always reads
        # 0 no matter how much content is actually sitting in their categories.
        # Real gap found live 2026-07-28 right after the placement fix shipped.
        limit_row = conn.execute(
            "SELECT default_movie_category_id, default_series_category_id FROM dvr_user_limits "
            "WHERE provider_id=? AND dispatcharr_user_id=?",
            (provider_id, dispatcharr_user_id),
        ).fetchone()
        if limit_row:
            if limit_row["default_movie_category_id"]:
                movie_cat_ids.add(limit_row["default_movie_category_id"])
            if limit_row["default_series_category_id"]:
                series_cat_ids.add(limit_row["default_series_category_id"])
        actual, virtual = 0, 0
        if movie_cat_ids:
            placeholders = ",".join("?" * len(movie_cat_ids))
            row = conn.execute(
                f"""SELECT
                    COALESCE(SUM(CASE WHEN ms.local_file_path IS NOT NULL THEN ms.file_size_bytes ELSE 0 END), 0) AS actual,
                    COALESCE(SUM(CASE WHEN ms.local_file_path IS NULL THEN ms.file_size_bytes ELSE 0 END), 0) AS virtual
                FROM movie_category_placements mcp
                JOIN movie_sources ms ON ms.movie_id = mcp.movie_id
                WHERE mcp.category_id IN ({placeholders})""",
                tuple(movie_cat_ids),
            ).fetchone()
            actual += row["actual"]
            virtual += row["virtual"]
        if series_cat_ids:
            placeholders = ",".join("?" * len(series_cat_ids))
            row = conn.execute(
                f"""SELECT
                    COALESCE(SUM(CASE WHEN es.local_file_path IS NOT NULL THEN es.file_size_bytes ELSE 0 END), 0) AS actual,
                    COALESCE(SUM(CASE WHEN es.local_file_path IS NULL THEN es.file_size_bytes ELSE 0 END), 0) AS virtual
                FROM series_category_placements scp
                JOIN episodes e ON e.series_id = scp.series_id
                JOIN episode_sources es ON es.episode_id = e.id
                WHERE scp.category_id IN ({placeholders})""",
                tuple(series_cat_ids),
            ).fetchone()
            actual += row["actual"]
            virtual += row["virtual"]
        conn.close()
        return {"actual_bytes": actual, "virtual_bytes": virtual, "total_bytes": actual + virtual}
    finally:
        conn.close()


def find_retention_candidates(provider_id: int, dispatcharr_user_id: int) -> dict:
    """Dry-run scan for a person's retention policy (dvr_user_limits.
    retention_max_age_days / retention_max_episodes_per_show, opt-in, both
    nullable) -- returns candidates, deletes nothing. See
    apply_retention_deletions for the actual delete step, a deliberately
    separate explicit action (matches the Orphan Checker's scan-then-delete
    pattern already established in this app) so an admin reviews exactly
    what would go before anything does.

    Only ever proposes a movie/episode whose ONLY source is this DVR
    provider -- one that's also available from another provider is left
    alone, since deleting it here would silently orphan this provider's
    placement while a different provider's copy became the sole survivor,
    not something a single person's retention policy should be able to
    trigger on content another provider still actively serves.

    Same category-resolution as dvr_user_disk_usage_bytes above -- a
    person's DVR-managed content is whatever's placed in the categories
    their own recording profiles target, not a separate tracked set."""
    limit_row = get_dvr_user_limit(provider_id, dispatcharr_user_id)
    if not limit_row:
        return {"movies": [], "episodes": []}
    max_age_days = limit_row.get("retention_max_age_days")
    max_episodes_per_show = limit_row.get("retention_max_episodes_per_show")
    if not max_age_days and not max_episodes_per_show:
        return {"movies": [], "episodes": []}

    conn = _connect()
    try:
        profiles = conn.execute(
            "SELECT target_movie_category_id, target_series_category_id FROM dvr_recording_profiles "
            "WHERE provider_id=? AND dispatcharr_user_id=?",
            (provider_id, dispatcharr_user_id),
        ).fetchall()
        movie_cat_ids = {p["target_movie_category_id"] for p in profiles if p["target_movie_category_id"]}
        series_cat_ids = {p["target_series_category_id"] for p in profiles if p["target_series_category_id"]}

        movie_candidates = []
        if max_age_days and movie_cat_ids:
            placeholders = ",".join("?" * len(movie_cat_ids))
            cutoff = str(time.time() - max_age_days * 86400)
            rows = conn.execute(
                f"""SELECT DISTINCT m.id, m.name, m.year, m.created_at,
                       (SELECT COUNT(*) FROM movie_sources WHERE movie_id=m.id) AS source_count,
                       (SELECT ms.id FROM movie_sources ms WHERE ms.movie_id=m.id LIMIT 1) AS source_id,
                       (SELECT ms.provider_id FROM movie_sources ms WHERE ms.movie_id=m.id LIMIT 1) AS source_provider_id
                FROM movies m
                JOIN movie_category_placements mcp ON mcp.movie_id = m.id
                WHERE mcp.category_id IN ({placeholders}) AND m.created_at < ?""",
                (*movie_cat_ids, cutoff),
            ).fetchall()
            for r in rows:
                if r["source_count"] == 1 and r["source_provider_id"] == provider_id:
                    movie_candidates.append({
                        "movie_id": r["id"], "source_id": r["source_id"], "name": r["name"], "year": r["year"],
                        "created_at": r["created_at"], "reason": "age",
                    })

        episode_candidates = []
        if series_cat_ids:
            placeholders = ",".join("?" * len(series_cat_ids))
            series_rows = conn.execute(
                f"SELECT DISTINCT series_id, name FROM series_category_placements scp "
                f"JOIN series s ON s.id = scp.series_id WHERE category_id IN ({placeholders})",
                tuple(series_cat_ids),
            ).fetchall()
            cutoff = str(time.time() - max_age_days * 86400) if max_age_days else None
            for sr in series_rows:
                series_id = sr["series_id"]
                eps = conn.execute(
                    """SELECT e.id, e.name, e.season_number, e.episode_number, e.created_at,
                          (SELECT COUNT(*) FROM episode_sources WHERE episode_id=e.id) AS source_count,
                          (SELECT es.id FROM episode_sources es WHERE es.episode_id=e.id LIMIT 1) AS source_id,
                          (SELECT es.provider_id FROM episode_sources es WHERE es.episode_id=e.id LIMIT 1) AS source_provider_id
                   FROM episodes e WHERE e.series_id=? ORDER BY e.created_at DESC""",
                    (series_id,),
                ).fetchall()
                eligible = [e for e in eps if e["source_count"] == 1 and e["source_provider_id"] == provider_id]
                to_delete_ids = set()
                if max_episodes_per_show and len(eligible) > max_episodes_per_show:
                    to_delete_ids.update(e["id"] for e in eligible[max_episodes_per_show:])
                if cutoff:
                    to_delete_ids.update(e["id"] for e in eligible if e["created_at"] < cutoff)
                for e in eligible:
                    if e["id"] in to_delete_ids:
                        episode_candidates.append({
                            "episode_id": e["id"], "source_id": e["source_id"], "series_name": sr["name"],
                            "season_number": e["season_number"], "episode_number": e["episode_number"],
                            "name": e["name"], "created_at": e["created_at"],
                        })
        conn.close()
        return {"movies": movie_candidates, "episodes": episode_candidates}
    finally:
        conn.close()


def apply_retention_deletions(movies: list[dict], episodes: list[dict]) -> dict:
    """The confirm step after find_retention_candidates -- takes exactly the
    {movie_id, source_id} / {episode_id, source_id} pairs an admin reviewed
    and approved (never re-scans/re-decides here, so what gets deleted is
    exactly what was shown), and removes each one's DVR source via the same
    delete_movie_source/delete_episode_source already used elsewhere --
    both already purge the parent row once it's sourceless (see
    _purge_if_sourceless_movie/_purge_if_sourceless_episode), so there's no
    separate delete-the-row step needed here.

    Does NOT touch the underlying recording file on disk -- only removes
    it from VOD Manager's own catalog. Real filesystem cleanup is a
    separate, not-yet-built concern."""
    for m in movies:
        delete_movie_source(m["movie_id"], m["source_id"])
    for e in episodes:
        delete_episode_source(e["episode_id"], e["source_id"])
    return {"deleted_movies": len(movies), "deleted_episodes": len(episodes)}


def set_provider_priority(provider_id: int, priority: int) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE providers SET priority=?, updated_at=? WHERE id=?", (priority, _now(), provider_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_provider_name(provider_id: int, name: str) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE providers SET name=?, updated_at=? WHERE id=?", (name, _now(), provider_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_provider_base_url(provider_id: int, base_url: str) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE providers SET base_url=?, updated_at=? WHERE id=?", (base_url, _now(), provider_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_provider_max_streams(provider_id: int, max_streams: int) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE providers SET max_streams=?, updated_at=? WHERE id=?", (max_streams, _now(), provider_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_provider_download_limits(provider_id: int, speed_limit_mbps: int | None, max_concurrent: int | None,
                                 pause_seconds: int | None) -> None:
    """None = follow the global download default for that setting."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                "UPDATE providers SET download_speed_limit_mbps=?, download_max_concurrent=?, download_pause_seconds=?, updated_at=? WHERE id=?",
                (speed_limit_mbps, max_concurrent, pause_seconds, _now(), provider_id))
            _commit_with_retry(conn)
        finally:
            conn.close()


def set_provider_shared_limit(provider_id: int, shared_connection_limit: int | None) -> None:
    """The real provider's true total connection cap, shared across every
    live-TV account on any Dispatcharr instance plus our own VOD streaming
    -- see xc_server.py's _try_reserve_capacity(). Which specific live-TV accounts
    count toward it is managed separately (provider_live_accounts, since a
    provider can have one on more than one Dispatcharr instance)."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                "UPDATE providers SET shared_connection_limit=?, updated_at=? WHERE id=?",
                (shared_connection_limit, _now(), provider_id),
            )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_provider_custom_user_agent(provider_id: int, custom_user_agent: str | None) -> None:
    """Overrides the default browser User-Agent (see vod_importer.py's
    _UPSTREAM_HEADERS) for just this provider -- most providers work fine
    with the shared default; this is only needed if one turns out to be
    pickier (blocks even a normal browser UA, or wants something else
    entirely). None/empty clears the override and falls back to the default."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                "UPDATE providers SET custom_user_agent=?, updated_at=? WHERE id=?",
                (custom_user_agent or None, _now(), provider_id),
            )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_provider_auto_create_categories(provider_id: int, enabled: bool) -> None:
    """Opt-in per provider (default off, unchanged behavior for anyone who
    doesn't touch this) -- see vod_importer.auto_create_categories_for_provider
    for what turning it on actually does on the next import."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                "UPDATE providers SET auto_create_categories=?, updated_at=? WHERE id=?",
                (int(enabled), _now(), provider_id),
            )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_provider_import_exclude_categories(provider_id: int, category_names: list[str], exclude_uncategorized: bool = False) -> None:
    """Provider category names (as this provider itself names them, e.g.
    "Movies - Spanish") to auto-archive on import -- unlike the language
    exclusion rules (config.get/save_import_language_exclusion), this is
    per-provider since available categories genuinely differ provider to
    provider. See vod_importer._should_auto_archive.

    exclude_uncategorized (GH issue #7) is a separate switch, not another
    category name -- some providers ship items with no category attached at
    all, which can never appear in category_names since there's no name to
    add."""
    with _WRITE_LOCK:
        import json
        conn = _connect()
        try:
            conn.execute(
                "UPDATE providers SET import_exclude_categories=?, import_exclude_uncategorized=?, updated_at=? WHERE id=?",
                (json.dumps([c.strip() for c in category_names if c.strip()]), int(exclude_uncategorized), _now(), provider_id),
            )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_provider_native_api_paths(provider_id: int, enabled: bool = True) -> None:
    """Remember that this Emby-type provider's server has no /emby/* alias
    (it is really Jellyfin 12.1+), so later URLs are built without the prefix."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE providers SET native_api_paths=?, updated_at=? WHERE id=?",
                         (int(enabled), _now(), provider_id))
            _commit_with_retry(conn)
        finally:
            conn.close()


def set_provider_archive_new_categories(provider_id: int, enabled: bool) -> None:
    """Opt-in per provider (default off, mirrors auto_create_categories): a
    category name never seen before on this provider's own last-known set
    (providers.known_import_categories) gets auto-archived on the import
    that discovers it, same as Dispatcharr's own VOD provider category
    behavior (GH issue #5). See vod_importer.import_provider_catalog."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                "UPDATE providers SET archive_new_categories=?, updated_at=? WHERE id=?",
                (int(enabled), _now(), provider_id),
            )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_provider_auto_archived_categories(provider_id: int, category_names: list[str]) -> None:
    """Categories archive_new_categories has archived on this provider. Kept
    so their content stays archived on later imports (known_import_categories
    alone stops treating them as new after the first run). Separate from
    import_exclude_categories, whose content purge_excluded_archived_content
    deletes rather than archives."""
    with _WRITE_LOCK:
        import json
        conn = _connect()
        try:
            conn.execute(
                "UPDATE providers SET auto_archived_categories=?, updated_at=? WHERE id=?",
                (json.dumps(sorted({c.strip() for c in category_names if c.strip()})), _now(), provider_id),
            )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_provider_known_import_categories(provider_id: int, category_names: list[str]) -> None:
    """Bookkeeping for archive_new_categories -- the full set of category
    names this provider has ever reported, so the next import can tell
    which ones are genuinely new. Written unconditionally every import
    (whether or not archive_new_categories is on) so turning the setting on
    later doesn't retroactively treat the entire existing category list as
    'new' and archive everything."""
    with _WRITE_LOCK:
        import json
        conn = _connect()
        try:
            conn.execute(
                "UPDATE providers SET known_import_categories=?, updated_at=? WHERE id=?",
                (json.dumps(sorted({c.strip() for c in category_names if c.strip()})), _now(), provider_id),
            )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_provider_dispatcharr_profile(provider_id: int, profile_id: int) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE providers SET dispatcharr_profile_id=?, updated_at=? WHERE id=?", (profile_id, _now(), provider_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def _parse_json_list(value: str | None) -> list:
    import json
    if not value:
        return []
    try:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, list) else []
    except (ValueError, TypeError):
        return []


def get_provider(provider_id: int) -> dict | None:
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM providers WHERE id=?", (provider_id,)).fetchone()
        conn.close()
        if not row:
            return None
        d = dict(row)
        d["password"] = decrypt_value(d["password"])
        d["import_exclude_categories"] = _parse_json_list(d.get("import_exclude_categories"))
        d["known_import_categories"] = _parse_json_list(d.get("known_import_categories"))
        d["auto_archived_categories"] = _parse_json_list(d.get("auto_archived_categories"))
        d["library_remote_config"] = get_library_remote_config(d)
        return d
    finally:
        conn.close()


def find_providers_sharing_credentials(provider_id: int) -> list[dict]:
    """Mirrors Dispatcharr's own credential-fingerprint connection pooling
    (confirmed via reading its real source, 2026-07-29:
    apps/m3u/connection_pool.py's server_group_connections:{group_id}:
    {fingerprint} key, where fingerprint = SHA-256(username, password) --
    Dispatcharr pools ITS OWN connection accounting across every M3U
    account/profile that shares one real login, since they're the same
    physical connection pool underneath no matter how many separate
    Dispatcharr-side objects represent it.

    VOD Manager needs the identical treatment for its own multi-provider
    workaround (splitting one real "5x1"-style account into 5 separate
    provider rows, each independently scoped to its own Dispatcharr
    profile, per set_provider_live_account) -- without pooling, each of
    those 5 providers tracks VOD Manager's own concurrent-stream usage
    (xc_server._active_vod_streams) independently, undercounting the real
    shared total the moment more than one of them streams at once, even
    though they're drawing on the exact same real upstream login.

    Fingerprint match is username+password only (not base_url), same scope
    Dispatcharr's own fingerprint uses -- deliberately not widened, so this
    stays a true mirror of behavior already proven live rather than a new
    design. Only returns other ACTIVE providers -- a deactivated sibling
    isn't drawing on the shared pool right now."""
    conn = _connect()
    try:
        rows = conn.execute("SELECT id, username, password FROM providers WHERE is_active=1").fetchall()
        conn.close()
        this = next((dict(r) for r in rows if r["id"] == provider_id), None)
        if not this:
            return []
        this_password = decrypt_value(this["password"])
        siblings = []
        for r in rows:
            if r["id"] == provider_id:
                continue
            if r["username"] != this["username"]:
                continue
            if decrypt_value(r["password"]) == this_password:
                siblings.append(r["id"])
        return [get_provider(pid) for pid in siblings]
    finally:
        conn.close()


_PROVIDER_COUNTS_CACHE: dict = {"counts": None, "computed_at": 0.0}
_PROVIDER_COUNTS_TTL_SECS = 60.0


def _provider_counts(conn) -> dict[int, dict]:
    """Per-provider content/link counts. series_count is DISTINCT series this
    provider carries -- via a series_sources row or an episode it supplies (not "series
    this provider happened to create the row for" via series.import_
    provider_id, which undercounts any series a later provider's episodes
    merged into but didn't originally create) -- episode_count is the raw
    episode_sources row count, a different, larger number by design.

    series_count's join+COUNT(DISTINCT) has no selective filter to index
    against (every episode_sources row participates), so at real catalog
    size it's a multi-second hash join. Provider content counts don't change
    meaningfully faster than imports/enrichment runs do, so a short
    in-process TTL cache turns "every /vod/providers/ call recomputes this"
    into "at most once a minute" without restructuring the query."""
    now = time.time()
    if _PROVIDER_COUNTS_CACHE["counts"] is not None and now - _PROVIDER_COUNTS_CACHE["computed_at"] < _PROVIDER_COUNTS_TTL_SECS:
        return _PROVIDER_COUNTS_CACHE["counts"]

    movie_counts = {r["provider_id"]: r["c"] for r in conn.execute(
        "SELECT provider_id, COUNT(*) c FROM movie_sources GROUP BY provider_id"
    ).fetchall()}
    # series_sources is what a bulk import writes per provider series, while
    # episodes are only fetched later by enrichment -- counting episodes alone
    # showed "0 / 3705" until enrichment reached the provider. The UNION still
    # picks up series that have episodes from a provider with no source row.
    series_counts = {r["provider_id"]: r["c"] for r in conn.execute("""
        SELECT provider_id, COUNT(DISTINCT series_id) c FROM (
            SELECT provider_id, series_id FROM series_sources
            UNION
            SELECT es.provider_id, e.series_id
            FROM episode_sources es
            JOIN episodes e ON e.id = es.episode_id
        ) GROUP BY provider_id
    """).fetchall()}
    episode_counts = {r["provider_id"]: r["c"] for r in conn.execute(
        "SELECT provider_id, COUNT(*) c FROM episode_sources GROUP BY provider_id"
    ).fetchall()}
    synced_counts = {r["provider_id"]: r["c"] for r in conn.execute(
        "SELECT provider_id, COUNT(*) c FROM provider_sync_profiles GROUP BY provider_id"
    ).fetchall()}
    live_account_counts = {r["provider_id"]: r["c"] for r in conn.execute(
        "SELECT provider_id, COUNT(*) c FROM provider_live_accounts GROUP BY provider_id"
    ).fetchall()}
    sub_account_counts = {r["provider_id"]: r["c"] for r in conn.execute(
        "SELECT provider_id, COUNT(*) c FROM provider_sub_accounts GROUP BY provider_id"
    ).fetchall()}

    counts: dict[int, dict] = {}
    for pid in set(movie_counts) | set(series_counts) | set(episode_counts) | set(synced_counts) | set(live_account_counts) | set(sub_account_counts):
        counts[pid] = {
            "movie_count": movie_counts.get(pid, 0),
            "series_count": series_counts.get(pid, 0),
            "episode_count": episode_counts.get(pid, 0),
            "synced_connection_count": synced_counts.get(pid, 0),
            "live_account_count": live_account_counts.get(pid, 0),
            "sub_account_count": sub_account_counts.get(pid, 0),
        }
    _PROVIDER_COUNTS_CACHE["counts"] = counts
    _PROVIDER_COUNTS_CACHE["computed_at"] = now
    return counts


def list_providers() -> list[dict]:
    conn = _connect()
    try:
        rows = [dict(r) for r in conn.execute("SELECT * FROM providers ORDER BY name").fetchall()]
        for r in rows:
            r["password"] = decrypt_value(r["password"])
            r["import_exclude_categories"] = _parse_json_list(r.get("import_exclude_categories"))
            r["library_remote_config"] = get_library_remote_config(r)
        counts = _provider_counts(conn)
        conn.close()
        for p in rows:
            c = counts.get(p["id"], {})
            p["movie_count"] = c.get("movie_count", 0)
            p["series_count"] = c.get("series_count", 0)
            p["episode_count"] = c.get("episode_count", 0)
            p["synced_connection_count"] = c.get("synced_connection_count", 0)
            p["live_account_count"] = c.get("live_account_count", 0)
            p["sub_account_count"] = c.get("sub_account_count", 0)
        return rows
    finally:
        conn.close()


def set_provider_active(provider_id: int, is_active: bool) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE providers SET is_active=?, updated_at=? WHERE id=?", (int(is_active), _now(), provider_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def _is_under_library_root(file_path: str) -> bool:
    """True if file_path is inside any provider_type='library' provider's root
    (stored in base_url). Purely lexical (normalised absolute paths, no
    filesystem access): realpath() here would stat every path component, and
    on a dead hard-mounted NFS/SMB share that blocks the calling thread
    forever. The stored paths are generated by the importer from a walk UNDER
    the root, so a lexical prefix check is exactly right for them."""
    def _norm(p: str) -> str:
        return os.path.normcase(os.path.normpath(os.path.abspath(p)))
    try:
        target = _norm(file_path)
        conn = _connect()
        try:
            roots = [r["base_url"] for r in conn.execute(
                "SELECT base_url FROM providers WHERE provider_type='library'").fetchall()]
        finally:
            conn.close()
    except Exception:
        return True  # fail safe: if we can't tell, don't delete
    for root in roots:
        if not root:
            continue
        nroot = _norm(root)
        if target == nroot or target.startswith(nroot.rstrip("/\\") + os.sep):
            return True
    return False


def _delete_file_if_present(file_path: str | None) -> bool:
    """Actually removes a DVR recording's file from disk -- nothing in this
    codebase did this before 2026-07-28 for ANY delete path, admin or
    portal, so files were silently orphaned on every delete, forever. Only
    ever called with a path a caller has already confirmed (within the same
    transaction) no other movie_sources/episode_sources row still
    references -- deleting the row is what makes this safe to call, never
    the other way around. missing_ok=True since a file can legitimately
    already be gone (a previous partial cleanup, or Phase 1a's shared-mount
    reference having been removed by Dispatcharr itself); a permission or
    other OS-level failure is logged, not raised -- the DB row is already
    gone by the time this runs, and failing the whole delete over a
    filesystem hiccup would leave the DB and disk in a WORSE mismatch, not
    a better one."""
    if not file_path:
        return False
    if _is_under_library_root(file_path):
        # A library source points at the user's OWN media (a NAS share, a
        # mounted folder) -- removing it from the catalog must never touch the
        # file. Only DVR recordings this app copied/downloaded are ours to delete.
        logger.info("[vod_db] not deleting %s: it lives under a library source's root", file_path)
        return False
    try:
        Path(file_path).unlink(missing_ok=True)
        return True
    except OSError as exc:
        logger.warning("[vod_db] couldn't delete file %s: %s", file_path, exc)
        return False


def _purge_if_sourceless_movie(conn: sqlite3.Connection, movie_id: int) -> None:
    """A movie with zero sources from any provider can't actually be played,
    but would still show up as if it were real, available content in
    Dispatcharr's catalog and any downstream IPTV player -- worse than not
    listing it at all. Called after removing what might have been a movie's
    last source, whether that's one source, or a whole provider's worth."""
    remaining = conn.execute("SELECT COUNT(*) c FROM movie_sources WHERE movie_id=?", (movie_id,)).fetchone()["c"]
    if remaining == 0:
        conn.execute("DELETE FROM movies WHERE id=?", (movie_id,))


def _purge_if_sourceless_episode(conn: sqlite3.Connection, episode_id: int) -> None:
    """A specific episode can go sourceless (its one source deleted, or
    belonged to a now-deleted provider) while the series it belongs to
    still has other episodes with real sources from other providers -- the
    series survives, but this one episode is dead weight, same reasoning as
    _purge_if_sourceless_movie."""
    remaining = conn.execute("SELECT COUNT(*) c FROM episode_sources WHERE episode_id=?", (episode_id,)).fetchone()["c"]
    if remaining == 0:
        conn.execute("DELETE FROM episodes WHERE id=?", (episode_id,))


def _purge_if_sourceless_series(conn: sqlite3.Connection, series_id: int, orphaned_provider_id: int | None = None) -> None:
    """Series equivalent of _purge_if_sourceless_movie -- deletes the whole
    series only once none of its episodes have any source left AND it has
    no series_sources row of its own either (see _purge_if_sourceless_
    episode for the per-episode version). The series_sources check matters
    on its own: a series can have a real series-level source from a
    provider before its episodes are lazily fetched (or between two
    episode-level source losses), and that's not sourceless -- only
    checking episode_sources here (pre-ported-fix behavior) could delete a
    series still legitimately known to a provider. If the series survives
    (still has sources from other providers) but its cached
    import_provider_id -- the "ask this provider for episode details"
    reference used by enrich_series, a plain column with no real FK, not a
    real source record -- pointed at the provider that just lost its
    sources, clear it too, so a later enrich attempt fails cleanly instead
    of silently hitting a provider that's no longer there."""
    remaining = conn.execute("""
        SELECT COUNT(*) c FROM episode_sources es
        JOIN episodes e ON e.id = es.episode_id
        WHERE e.series_id=?
    """, (series_id,)).fetchone()["c"]
    remaining_series_sources = conn.execute(
        "SELECT COUNT(*) c FROM series_sources WHERE series_id=?", (series_id,)
    ).fetchone()["c"]
    if remaining == 0 and remaining_series_sources == 0:
        conn.execute("DELETE FROM series WHERE id=?", (series_id,))
    elif orphaned_provider_id is not None:
        conn.execute(
            "UPDATE series SET import_provider_id=NULL, import_provider_series_id=NULL WHERE id=? AND import_provider_id=?",
            (series_id, orphaned_provider_id),
        )


def _remove_provider_sources(
    conn: sqlite3.Connection, provider_id: int, movie_rows: list, series_rows: list,
) -> int:
    """Remove selected provider sources and purge only cards left sourceless.

    Caller owns the transaction. Returns the number of episode source rows
    removed as a consequence of removing the selected series sources.
    """
    for start in range(0, len(movie_rows), 900):
        source_ids = [row["id"] for row in movie_rows[start:start + 900]]
        conn.execute(
            f"DELETE FROM movie_sources WHERE id IN ({','.join('?' * len(source_ids))})",
            source_ids,
        )

    series_by_id: dict[int, set[str]] = {}
    for row in series_rows:
        series_by_id.setdefault(row["series_id"], set()).add(row["provider_series_id"])
    for start in range(0, len(series_rows), 900):
        provider_series_ids = [row["provider_series_id"] for row in series_rows[start:start + 900]]
        conn.execute(
            f"DELETE FROM series_sources WHERE provider_id=? AND provider_series_id IN "
            f"({','.join('?' * len(provider_series_ids))})",
            (provider_id, *provider_series_ids),
        )

    # episode_sources identify their provider but not the parent
    # provider_series_id. Remove them only if no sibling series source from
    # this provider remains for the canonical series.
    series_without_provider_source = [
        series_id for series_id in series_by_id
        if not conn.execute(
            "SELECT 1 FROM series_sources WHERE series_id=? AND provider_id=? LIMIT 1",
            (series_id, provider_id),
        ).fetchone()
    ]
    episode_source_ids: list[int] = []
    affected_episode_ids: set[int] = set()
    for start in range(0, len(series_without_provider_source), 900):
        ids = series_without_provider_source[start:start + 900]
        rows = conn.execute(
            f"SELECT es.id, es.episode_id FROM episode_sources es "
            f"JOIN episodes e ON e.id=es.episode_id "
            f"WHERE es.provider_id=? AND e.series_id IN ({','.join('?' * len(ids))})",
            (provider_id, *ids),
        ).fetchall()
        episode_source_ids.extend(row["id"] for row in rows)
        affected_episode_ids.update(row["episode_id"] for row in rows)
    for start in range(0, len(episode_source_ids), 900):
        ids = episode_source_ids[start:start + 900]
        conn.execute(f"DELETE FROM episode_sources WHERE id IN ({','.join('?' * len(ids))})", ids)

    for movie_id in {row["movie_id"] for row in movie_rows}:
        _purge_if_sourceless_movie(conn, movie_id)
    for episode_id in affected_episode_ids:
        _purge_if_sourceless_episode(conn, episode_id)
    for series_id in series_by_id:
        remaining_source = conn.execute(
            "SELECT provider_id, provider_series_id FROM series_sources "
            "WHERE series_id=? ORDER BY last_seen_at DESC LIMIT 1",
            (series_id,),
        ).fetchone()
        if remaining_source:
            conn.execute(
                "UPDATE series SET import_provider_id=?, import_provider_series_id=? "
                "WHERE id=? AND import_provider_id=?",
                (remaining_source["provider_id"], remaining_source["provider_series_id"], series_id, provider_id),
            )
        else:
            _purge_if_sourceless_series(conn, series_id, orphaned_provider_id=provider_id)

    return len(episode_source_ids)


def reconcile_provider_catalog_sources(
    provider_id: int,
    *,
    seen_movie_stream_ids: set[str],
    seen_series_ids: set[str],
) -> dict[str, int]:
    """Remove this provider's sources absent from a successful full catalog.

    The caller must pass IDs from the provider's raw catalog responses,
    before import filtering. That distinction prevents a source excluded by
    a local language/category policy from being confused with one the
    provider no longer advertises. Canonical movies and series remain intact
    whenever another provider still supplies a playable source."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            movie_rows = conn.execute(
                "SELECT id, movie_id, provider_stream_id FROM movie_sources WHERE provider_id=?",
                (provider_id,),
            ).fetchall()
            stale_movie_rows = [row for row in movie_rows if row["provider_stream_id"] not in seen_movie_stream_ids]

            series_rows = conn.execute(
                "SELECT series_id, provider_series_id FROM series_sources WHERE provider_id=?",
                (provider_id,),
            ).fetchall()
            stale_series_rows = [row for row in series_rows if row["provider_series_id"] not in seen_series_ids]

            episode_sources_removed = _remove_provider_sources(
                conn, provider_id, stale_movie_rows, stale_series_rows,
            )
            _commit_with_retry(conn)
            return {
                "movie_sources_removed": len(stale_movie_rows),
                "series_sources_removed": len(stale_series_rows),
                "episode_sources_removed": episode_sources_removed,
            }
        finally:
            conn.close()


def purge_excluded_category_sources(
    provider_id: int,
    exclude_categories: list[str],
    exclude_uncategorized: bool,
    *,
    dry_run: bool = True,
    sample_limit: int = 20,
) -> dict:
    """Preview or remove one XC provider's sources in saved exclusions.

    Cards backed by another source survive, cards left sourceless are deleted,
    and manually curated cards are never touched. Preview is the default and
    executes the same transaction before rolling it back, so its counts match
    an explicit apply.
    """
    excluded = {c.strip() for c in exclude_categories if c and c.strip()}
    empty = {
        "dry_run": dry_run,
        "movie_sources_removed": 0,
        "series_sources_removed": 0,
        "episode_sources_removed": 0,
        "movies_deleted": 0,
        "series_deleted": 0,
        "sample_movies": [],
        "sample_series": [],
    }
    if not excluded and not exclude_uncategorized:
        return empty

    def _is_excluded(category) -> bool:
        name = (category or "").strip()
        return name in excluded if name else exclude_uncategorized

    with _WRITE_LOCK:
        conn = _connect()
        try:
            movie_rows = [
                row for row in conn.execute(
                    "SELECT ms.id, ms.movie_id, ms.provider_category_name FROM movie_sources ms "
                    "JOIN movies m ON m.id=ms.movie_id "
                    "WHERE ms.provider_id=? AND m.review_excluded_manual=0",
                    (provider_id,),
                ).fetchall()
                if _is_excluded(row["provider_category_name"])
            ]
            series_rows = [
                row for row in conn.execute(
                    "SELECT ss.series_id, ss.provider_series_id, ss.provider_category_name FROM series_sources ss "
                    "JOIN series s ON s.id=ss.series_id "
                    "WHERE ss.provider_id=? AND s.review_excluded_manual=0",
                    (provider_id,),
                ).fetchall()
                if _is_excluded(row["provider_category_name"])
            ]
            movie_ids = sorted({row["movie_id"] for row in movie_rows})
            series_ids = sorted({row["series_id"] for row in series_rows})
            movie_names = {
                item_id: conn.execute("SELECT name FROM movies WHERE id=?", (item_id,)).fetchone()["name"]
                for item_id in movie_ids
            }
            series_names = {
                item_id: conn.execute("SELECT name FROM series WHERE id=?", (item_id,)).fetchone()["name"]
                for item_id in series_ids
            }

            episode_sources_removed = _remove_provider_sources(
                conn, provider_id, movie_rows, series_rows,
            )
            deleted_movies = [
                item_id for item_id in movie_ids
                if not conn.execute("SELECT 1 FROM movies WHERE id=?", (item_id,)).fetchone()
            ]
            deleted_series = [
                item_id for item_id in series_ids
                if not conn.execute("SELECT 1 FROM series WHERE id=?", (item_id,)).fetchone()
            ]
            result = {
                "dry_run": dry_run,
                "movie_sources_removed": len(movie_rows),
                "series_sources_removed": len(series_rows),
                "episode_sources_removed": episode_sources_removed,
                "movies_deleted": len(deleted_movies),
                "series_deleted": len(deleted_series),
                "sample_movies": [movie_names[item_id] for item_id in deleted_movies[:sample_limit]],
                "sample_series": [series_names[item_id] for item_id in deleted_series[:sample_limit]],
            }
            if dry_run:
                conn.rollback()
            else:
                _commit_with_retry(conn)
            return result
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()


def delete_provider(provider_id: int) -> None:
    """Hard delete. movie_sources/episode_sources for this provider cascade
    via FK (ON DELETE CASCADE). Anything left with zero sources from any
    provider afterward is purged too -- see _purge_if_sourceless_movie/
    episode/series.

    series.import_provider_id is the one exception with no ON DELETE
    CASCADE/SET NULL on its FK (an existing schema gap -- fixing the
    constraint itself would need a full table rebuild, since SQLite can't
    ALTER a foreign key in place, too risky to do blindly against a live
    production database). Any series still pointing at this provider as its
    episode-detail source gets explicitly cleared first instead -- the same
    "no working way to fetch episode detail" state _purge_if_sourceless_series
    and bulk_import_series already know how to recover from when a later
    import assigns a new provider.

    Holds _WRITE_LOCK for the whole operation -- this deletes/purges `movies`
    rows, so it must not interleave with bulk_import_movies/bulk_import_series
    (which key their own writes off finding those rows still present). Found
    live 2026-08-19: this used to run lock-free, and a provider delete racing
    a concurrent import of the OTHER providers deleted a shared-title movie
    between the importer's match and its movie_sources insert, producing a
    flood of "FOREIGN KEY constraint failed" errors that silently dropped
    ~30% of that import."""
    with _WRITE_LOCK:
        conn = _connect()
        try:

            # Capture affected movies/episodes/series before the cascade delete
            # removes the only signal (their sources) that would tell us which ones
            # to check.
            affected_movie_ids = [r["movie_id"] for r in conn.execute(
                "SELECT DISTINCT movie_id FROM movie_sources WHERE provider_id=?", (provider_id,)
            ).fetchall()]
            affected_episode_rows = conn.execute("""
            SELECT DISTINCT e.id AS episode_id, e.series_id FROM episode_sources es
            JOIN episodes e ON e.id = es.episode_id
            WHERE es.provider_id=?
        """, (provider_id,)).fetchall()

            conn.execute(
                "UPDATE series SET import_provider_id=NULL, import_provider_series_id=NULL WHERE import_provider_id=?",
                (provider_id,),
            )
            conn.execute("DELETE FROM providers WHERE id=?", (provider_id,))

            logger.info("[vod_db] delete_provider(%s): purging %d movie(s), %d episode(s)",
                        provider_id, len(affected_movie_ids), len(affected_episode_rows))
            for movie_id in affected_movie_ids:
                _purge_if_sourceless_movie(conn, movie_id)
            affected_series_ids = {r["series_id"] for r in affected_episode_rows}
            for row in affected_episode_rows:
                _purge_if_sourceless_episode(conn, row["episode_id"])
            for series_id in affected_series_ids:
                _purge_if_sourceless_series(conn, series_id, orphaned_provider_id=provider_id)

            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()
    logger.info("[vod_db] delete_provider(%s): done", provider_id)


# ── Orphan checker ───────────────────────────────────────────────────────────
# Self-service version of the manual investigation that found the original
# bug this exists to prevent recurring: a provider getting deleted (or, more
# subtly, a source silently losing its movie/episode association -- see the
# ON CONFLICT fixes on the bulk_import_* functions above) can leave dead
# rows behind that _purge_if_sourceless_* would have caught at the time, but
# only if delete_provider/delete_movie_source/delete_episode_source was the
# path taken. This re-derives the same two categories from scratch across
# the whole pool, for whatever slips through (a bug elsewhere, a manual DB
# edit, an upgrade from before these functions existed) rather than assuming
# every future gap will go through the choke points already covered.
#
# Deliberately does NOT flag "series with zero episodes yet" as an orphan --
# that's the overwhelming majority of any freshly bulk-imported pool (XC
# episodes are fetched lazily per-series, on demand, by design) and is
# completely normal, not broken. A series with neither a series_sources row
# nor any episode_sources is unplayable, though, even if its legacy
# import_provider_id still points at a configured provider -- that pointer
# is just a cached "ask this provider for detail" hint (see
# _purge_if_sourceless_series's docstring), not itself a source record, so
# checking only it (pre-ported-fix behavior) missed a series whose provider
# still exists but whose actual sources are all gone.

def find_orphans() -> dict:
    conn = _connect()
    try:
        orphaned_series = [dict(r) for r in conn.execute("""
        SELECT s.id, s.name, s.import_provider_id
        FROM series s
        WHERE NOT EXISTS (SELECT 1 FROM series_sources ss WHERE ss.series_id=s.id)
          AND NOT EXISTS (
              SELECT 1 FROM episode_sources es
              JOIN episodes e ON e.id=es.episode_id
              WHERE e.series_id=s.id
          )
    """).fetchall()]
        sourceless_movies = [dict(r) for r in conn.execute("""
        SELECT m.id, m.name FROM movies m
        LEFT JOIN movie_sources ms ON ms.movie_id = m.id
        WHERE ms.id IS NULL
    """).fetchall()]
        sourceless_episodes = [dict(r) for r in conn.execute("""
        SELECT e.id, e.series_id, e.name FROM episodes e
        LEFT JOIN episode_sources es ON es.episode_id = e.id
        WHERE es.id IS NULL
    """).fetchall()]
        conn.close()

        return {
            "orphaned_series": {"count": len(orphaned_series), "sample": orphaned_series[:20]},
            "sourceless_movies": {"count": len(sourceless_movies), "sample": sourceless_movies[:20]},
            "sourceless_episodes": {"count": len(sourceless_episodes), "sample": sourceless_episodes[:20]},
        }
    finally:
        conn.close()


def find_uncategorized() -> dict:
    """A different concept from find_orphans above (that's sourceless rows;
    this is category-less rows) -- items with real sources that Dispatcharr
    still can't see, because get_movie_export_rows/get_series_export_rows
    inner-join through movie_category_placements/series_category_placements,
    so zero placements means zero export rows, invisible to any XC client
    no matter how many real sources the item has.

    Splits into two buckets because they need different remedies: items the
    catch-all sweep (vod_importer.refresh_catchall_categories) SHOULD have
    caught but hasn't yet (a real gap to fix or wait out), vs. items
    needs_year_review=1 blocks from every placement path entirely, including
    the catch-all, until a human resolves them in the review queue -- no
    sweep can or should silently override that safeguard."""
    conn = _connect()
    try:
        uncategorized_movies = [dict(r) for r in conn.execute("""
        SELECT m.id, m.name, m.year, m.needs_year_review FROM movies m
        LEFT JOIN movie_category_placements p ON p.movie_id = m.id
        WHERE p.id IS NULL AND m.review_excluded = 0
    """).fetchall()]
        uncategorized_series = [dict(r) for r in conn.execute("""
        SELECT s.id, s.name, s.year, s.needs_year_review FROM series s
        LEFT JOIN series_category_placements p ON p.series_id = s.id
        WHERE p.id IS NULL AND s.review_excluded = 0
    """).fetchall()]
        conn.close()

        movies_needing_review = [r for r in uncategorized_movies if r["needs_year_review"]]
        series_needing_review = [r for r in uncategorized_series if r["needs_year_review"]]
        movies_gap = [r for r in uncategorized_movies if not r["needs_year_review"]]
        series_gap = [r for r in uncategorized_series if not r["needs_year_review"]]

        return {
            "movies_needing_year_review": {"count": len(movies_needing_review), "sample": movies_needing_review[:20]},
            "series_needing_year_review": {"count": len(series_needing_review), "sample": series_needing_review[:20]},
            "movies_uncategorized": {"count": len(movies_gap), "sample": movies_gap[:20]},
            "series_uncategorized": {"count": len(series_gap), "sample": series_gap[:20]},
        }
    finally:
        conn.close()


def purge_orphans() -> dict:
    """Holds _WRITE_LOCK for the whole operation -- see delete_provider's
    docstring for why an unlocked `movies`/`series` delete here can race a
    concurrent import and cause its inserts to fail with a FOREIGN KEY error."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            # See find_orphans' identical docstring/query -- same series_sources
            # + episode_sources definition of "orphaned", not the legacy
            # import_provider_id-only check.
            orphaned_series_ids = [r["id"] for r in conn.execute("""
            SELECT s.id
            FROM series s
            WHERE NOT EXISTS (SELECT 1 FROM series_sources ss WHERE ss.series_id=s.id)
              AND NOT EXISTS (
                  SELECT 1 FROM episode_sources es
                  JOIN episodes e ON e.id=es.episode_id
                  WHERE e.series_id=s.id
              )
        """).fetchall()]
            sourceless_movie_ids = [r["id"] for r in conn.execute("""
            SELECT m.id FROM movies m LEFT JOIN movie_sources ms ON ms.movie_id = m.id WHERE ms.id IS NULL
        """).fetchall()]
            # Episodes belonging to a series about to be deleted anyway don't need a
            # separate delete -- ON DELETE CASCADE handles them. Only ones inside an
            # otherwise-healthy series need to be purged individually.
            sourceless_episode_ids = [r["id"] for r in conn.execute("""
            SELECT e.id FROM episodes e
            LEFT JOIN episode_sources es ON es.episode_id = e.id
            WHERE es.id IS NULL AND e.series_id NOT IN ({})
        """.format(",".join("?" * len(orphaned_series_ids)) if orphaned_series_ids else "NULL"),
                orphaned_series_ids,
            ).fetchall()]

            for sid in orphaned_series_ids:
                conn.execute("DELETE FROM series WHERE id=?", (sid,))
            for mid in sourceless_movie_ids:
                conn.execute("DELETE FROM movies WHERE id=?", (mid,))
            for eid in sourceless_episode_ids:
                conn.execute("DELETE FROM episodes WHERE id=?", (eid,))

            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()
    return {
        "series_deleted": len(orphaned_series_ids),
        "movies_deleted": len(sourceless_movie_ids),
        "episodes_deleted": len(sourceless_episode_ids),
    }


# ── Duplicate finder ─────────────────────────────────────────────────────────
# Import matching (bulk_import_movies/bulk_import_series, upsert_movie) keys
# on exact name+year -- a provider that formats the same title slightly
# differently ("Title" vs "Title:") or mislabels the year by one creates a
# second real pool entry instead of matching the existing one (a real case:
# "#AMFAD All My Friends Are Dead" vs "#AMFAD: All My Friends Are Dead",
# both 2024, split into two rows). Same review-before-merge trust pattern as
# Orphan Checker/Needs Review, not an automatic pass -- punctuation
# normalization and year-proximity are high-confidence signals but not
# risk-free, and a bad auto-merge is much harder to notice/undo than a bad
# auto-delete. A confirmed tmdb_id conflict, on the other hand, is treated
# as proof rather than a signal -- see _split_by_tmdb_conflict.

_DUPLICATE_STRIP_RE = re.compile(r"[:;,.'\"’‘“”\-–—]")
_DUPLICATE_WS_RE = re.compile(r"\s+")


def _normalize_title_for_dedup(name: str) -> str:
    stripped = _DUPLICATE_STRIP_RE.sub("", name)
    return _DUPLICATE_WS_RE.sub(" ", stripped).strip().lower()


# Same 4K/UHD/FHD markers _QUALITY_TIER_SQL_TEMPLATE (below) already ranks
# sources by -- here, applied to a title text instead of raw_name, for
# find_duplicate_groups' opt-in quality-prefix matching (config.
# get_duplicate_finder_quality_prefix_matching). Matched AFTER
# _normalize_title_for_dedup has already stripped punctuation (so "4K: Title"
# has become "4k title" by this point, no colon left to anchor on) -- hence a
# plain leading-word match, not a colon-anchored one.
_QUALITY_PREFIX_RE = re.compile(r"^(4k|uhd|fhd)\s+")

# Compound quality+country prefix ("4K-DE - Severance", "UHD-AR - Title") --
# a provider naming convention distinct from the bare "4K: Title" form above.
# Must be matched on the RAW name, before _normalize_title_for_dedup strips
# the dash that anchors it (post-normalization "4kde severance" has no
# boundary left to split on). Reuses _KNOWN_LANGUAGE_CODES so this can never
# fire on an unrelated leading word -- same false-positive concern as
# _LANG_PREFIX_DASH_RE (KNM: added 2026-09-09, see that comment for why
# fuzzy-matching any leading token is unsafe here).
_QUALITY_LANG_DASH_RE = re.compile(r"^(4k|uhd|fhd)-([A-Za-z]{2,6})\s*-\s+", re.IGNORECASE)

# Strip explicit quality labels from the default TMDB lookup only. Requiring
# a separator keeps a real title such as "4K Collection" intact.
_TMDB_RESOLUTION_TOKENS = r"(?:8k|4k|uhd|qhd|fhd|hd|2160p|1440p|1080p|720p|576p|480p)"
_TMDB_RESOLUTION_PREFIX_RE = re.compile(
    rf"^\s*(?:\[\s*{_TMDB_RESOLUTION_TOKENS}\s*\]\s*(?::|\||-|–|—)?\s*"
    rf"|{_TMDB_RESOLUTION_TOKENS}\s*(?::|\||-|–|—)\s*)",
    re.IGNORECASE,
)


def _strip_quality_lang_prefix_for_dedup(name: str) -> str:
    """Strips a leading "<4K/UHD/FHD>-<lang code> - " prefix from a RAW
    (not yet normalized) title, when the code is a known language code --
    e.g. "4K-DE - Severance (2022)" -> "Severance (2022)". Falls back to the
    existing bare dash-prefix code (_dash_prefix_code's allowlist) for
    country-only prefixes with no quality tag ("IR - Severance")."""
    m = _QUALITY_LANG_DASH_RE.match(name)
    if m and m.group(2).upper() in _KNOWN_LANGUAGE_CODES:
        return name[m.end():].strip()
    stripped = _strip_one_lang_prefix(name)
    return stripped if stripped is not None else name


def _strip_quality_prefix_for_dedup(normalized_name: str) -> str:
    return _QUALITY_PREFIX_RE.sub("", normalized_name, count=1)


# Trailing origin-country tag ("Severance (2022) (US)", "Title (UK)") --
# a separate provider convention from the leading language/quality prefixes
# above (measured on live data: US, GB, ES, FR, CA, AU, KR, IT, DE, MX, TR,
# SE, BR, PL, JP, NO, IN, ZA, CO, AR, DK, BE, IL, NL, IE, NZ, FI, TH, IS, PT
# are the common ones). Allowlist-only, same reasoning as _KNOWN_LANGUAGE_
# CODES: a real title can legitimately end in "(Something)" (a subtitle,
# an edition tag), so only a code on this list is ever stripped -- never
# any 2-4 capital letters.
_KNOWN_COUNTRY_SUFFIX_CODES = {
    "US", "GB", "UK", "ES", "FR", "CA", "AU", "KR", "IT", "DE", "MX", "TR",
    "SE", "BR", "PL", "JP", "NO", "IN", "ZA", "CO", "AR", "DK", "BE", "IL",
    "NL", "IE", "NZ", "FI", "TH", "IS", "PT",
}
_COUNTRY_SUFFIX_RE = re.compile(r"\s*\(([A-Za-z]{2,4})\)\s*$")


def _country_suffix_code(name: str) -> str | None:
    """The trailing "(<known country code>)" tag on a title, if any, e.g.
    "Severance (2022) (US)" -> "US". Allowlist-only against
    _KNOWN_COUNTRY_SUFFIX_CODES, same reasoning as that set's own comment --
    a real title can legitimately end in "(Something)" that isn't a country
    tag at all. Shared by _strip_country_suffix_for_dedup (Duplicate Finder
    normalization) and vod_importer._should_auto_archive (Import Country
    Exclusion) so the two features agree on exactly what counts as a
    country-tagged title instead of drifting out of sync with their own
    copies of this check."""
    m = _COUNTRY_SUFFIX_RE.search(name)
    if m and m.group(1).upper() in _KNOWN_COUNTRY_SUFFIX_CODES:
        return m.group(1).upper()
    return None


def _strip_country_suffix_for_dedup(name: str) -> str:
    """Strips a single trailing "(<known country code>)" tag, e.g.
    "Severance (2022) (US)" -> "Severance (2022)". Only removes ONE layer
    -- a title with two stacked tags is not a pattern seen in the data, and
    stripping repeatedly would raise the risk of eating a legitimate
    trailing parenthetical."""
    m = _COUNTRY_SUFFIX_RE.search(name)
    if m and m.group(1).upper() in _KNOWN_COUNTRY_SUFFIX_CODES:
        return name[:m.start()].rstrip()
    return name


def tmdb_review_search_query(name: str | None, q: str | None = None) -> str:
    """Default TMDB search text for review/AI flows.

    A reviewer's own q is used verbatim; otherwise strip one trailing "(US)"
    and one "(YYYY)" tag, then a leading quality label such as "4K:" and any
    leading language code such as "EN|".
    """
    if q and q.strip():
        return q.strip()
    cleaned = _import_match_key_name(name or "") or (name or "").strip()
    quality_language = _QUALITY_LANG_DASH_RE.match(cleaned)
    if quality_language and quality_language.group(2).upper() in _KNOWN_LANGUAGE_CODES:
        cleaned = cleaned[quality_language.end():].strip()
    # Providers tag titles with a language code ("EN| Show", "ES - Show");
    # TMDB has nothing under that literal text, so search the bare title.
    cleaned = _strip_lang_prefixes(cleaned)
    cleaned = _TMDB_RESOLUTION_PREFIX_RE.sub("", cleaned, count=1).strip()
    cleaned = _strip_lang_prefixes(cleaned)
    return cleaned or (name or "").strip()


def _duplicate_ignore_signature(item_ids: list[int]) -> str:
    return ",".join(str(i) for i in sorted(item_ids))


def list_ignored_duplicate_signatures(content_type: str) -> list[str]:
    conn = _connect()
    try:
        rows = conn.execute("SELECT signature FROM duplicate_ignores WHERE content_type=?", (content_type,)).fetchall()
        conn.close()
        return [r["signature"] for r in rows]
    finally:
        conn.close()


def ignore_duplicate_group(content_type: str, item_ids: list[int]) -> None:
    """Dismisses a specific cluster (exact set of item ids) as reviewed and
    NOT actually duplicates -- e.g. two unrelated films that happen to
    share a generic title. Keyed on the id set, not just the name, so it
    stops resurfacing on rescan, but if the pool composition around it
    later changes (a new near-year item joins), that's a genuinely
    different cluster with its own signature and gets reviewed fresh
    rather than silently inheriting an old dismissal."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                "INSERT OR IGNORE INTO duplicate_ignores (content_type, signature, created_at) VALUES (?,?,?)",
                (content_type, _duplicate_ignore_signature(item_ids), _now()),
            )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def _split_by_year_proximity(items: list[dict]) -> list[list[dict]]:
    """Same (normalized) name doesn't mean same real title if the years are
    too far apart -- two items 2+ years apart are almost always different
    films that happen to share a title, so they never cluster together at
    all. A 1-year gap still clusters (the real-world pattern: a provider
    mislabels a film's year by one). Every item here is guaranteed to have
    a real year -- find_duplicate_groups only ever feeds this its `dated`
    subset; null-year rows are handled separately via tmdb_id matching."""
    sorted_items = sorted(items, key=lambda i: i["year"])
    clusters: list[list[dict]] = []
    current: list[dict] = []
    for item in sorted_items:
        if current and abs(item["year"] - current[-1]["year"]) > 1:
            clusters.append(current)
            current = [item]
        else:
            current.append(item)
    if current:
        clusters.append(current)
    return clusters


def _split_by_tmdb_conflict(items: list[dict]) -> list[list[dict]]:
    """A confirmed DIFFERENT tmdb_id across two items is positive proof
    they're different real content -- not ambiguity for a human to review,
    so it splits a cluster apart rather than just getting flagged. Items
    with no tmdb_id at all stay genuinely ambiguous (no evidence either
    way) and fold into every id-having subgroup they could still plausibly
    belong to."""
    with_id = [i for i in items if i.get("tmdb_id")]
    without_id = [i for i in items if not i.get("tmdb_id")]
    by_id: dict[str, list[dict]] = {}
    for i in with_id:
        by_id.setdefault(i["tmdb_id"], []).append(i)
    if len(by_id) <= 1:
        return [items]
    return [group + without_id for group in by_id.values()]


_TRAILING_YEAR_RE = re.compile(r"\s*\(\d{4}\)\s*$")


def _base_name_for_dedup(name: str) -> str:
    return _normalize_title_for_dedup(_TRAILING_YEAR_RE.sub("", name))


def _import_match_key_name(name: str) -> str:
    """Normalizes a title for use as an in-memory/SQL-adjacent LOOKUP KEY
    during import-time matching in bulk_import_movies/bulk_import_series --
    never written back to the `name` column, so display stays exactly what
    providers/rules produced.

    Without this, two providers' rows for the same title/year/language never
    merge whenever one provider's raw title carries extra literal text (a
    trailing "(GB)"/"(PL)"/"(US)" country-of-origin tag, or a redundant
    literal "(YYYY)") that the other's lacks -- e.g. "15 Storeys High"
    (year=2002) vs. "15 Storeys High (2002)" (year=2002) previously created
    two separate rows despite matching on every real signal (confirmed live
    via UI screenshots showing sibling "duplicate" rows like this and "12
    Monkeys (2015)" vs. "12 Monkeys (US)"). Strips one trailing country-code
    tag, then one trailing literal year, so both variants collapse to the
    same key. Only removes ONE layer of each -- a title with two stacked
    country tags, or the country tag before the year instead of after,
    isn't a pattern seen in the data."""
    return _TRAILING_YEAR_RE.sub("", _strip_country_suffix_for_dedup(name)).strip()


def _split_by_language_conflict(content_type: str, items: list[dict]) -> list[list[dict]]:
    """beads-974 (Step 2): a shared tmdb_id is proof two rows are the same
    real title, but NOT proof they should be offered as a single merge
    candidate if they carry zero overlapping source language -- that's
    exactly a provider language/dub variant pair (see auto_merge_movie_by_
    tmdb / auto_merge_series_by_tmdb's identical Step 1 gate), and merging
    them is the cross-language-failover risk this whole bead exists to
    prevent. Movies/series have no language column of their own -- language
    lives on their _sources rows -- so this groups by the same COALESCE-to-
    EN source-language SET used by the auto-merge gate, then splits apart
    any two language-groups that share no language at all. A row with no
    sources yet reads as {"EN"} (see _source_languages), so it stays
    grouped with other EN/untagged rows -- same backward-compatible default
    as Step 1.

    Union-style grouping, not exact-set-equality: three rows respectively
    tagged {EN}, {EN, ES}, {ES} should all end up in ONE group (the middle
    row bridges them), not three separate ones -- only a row/group with
    ZERO overlap to every other group gets split off."""
    if len(items) <= 1:
        return [items]

    sources_table = "movie_sources" if content_type == "movie" else "series_sources"
    fk_column = "movie_id" if content_type == "movie" else "series_id"

    conn = _connect()
    try:
        try:
            langs_by_id = {i["id"]: _source_languages(conn, sources_table, fk_column, i["id"]) for i in items}
        finally:
            conn.close()

        groups: list[dict] = []  # each: {"langs": set[str], "items": list[dict]}
        for item in items:
            item_langs = langs_by_id[item["id"]]
            joined = False
            for g in groups:
                if _languages_overlap(g["langs"], item_langs):
                    g["items"].append(item)
                    g["langs"] |= item_langs
                    joined = True
                    break
            if not joined:
                groups.append({"langs": set(item_langs), "items": [item]})

        if len(groups) <= 1:
            return [items]
        return [g["items"] for g in groups]
    finally:
        conn.close()


def find_duplicate_groups(content_type: str) -> list[dict]:
    """Groups pool entries into candidate duplicate clusters, in three
    passes: (1) same name once cosmetic punctuation/whitespace is stripped
    ("Title" vs "Title:") -- import matching keys on exact name+year, so a
    provider formatting the same title slightly differently creates a
    second real pool entry instead of matching the existing one; (2) within
    that, same-year or adjacent-year, never 2+ years apart (see
    _split_by_year_proximity); (3) within that, split apart again by any
    CONFIRMED tmdb_id conflict (see _split_by_tmdb_conflict). Only rows with
    a real year feed the year-proximity pass -- pairing on name alone would
    be a much weaker signal and belongs to needs_year_review instead, not
    this scan. A cluster a human already reviewed and dismissed (see
    duplicate_ignores) never resurfaces.

    Pass (1)'s normalization also strips a leading "4K:"/"UHD:"/"FHD:"
    quality-tier prefix, separately a compound quality+country prefix
    ("4K-DE - ") or a bare known-language-code dash prefix ("IR - ", reusing
    _KNOWN_LANGUAGE_CODES), and a trailing known-country-code parenthetical
    ("Severance (2022) (US)" -> "Severance (2022)", see
    _KNOWN_COUNTRY_SUFFIX_CODES) when config.get_duplicate_finder_quality_
    prefix_matching() is on (opt-in, default off -- see that setting's own
    docstring) -- so "4K: Predator", "4K-DE - Predator", "Predator (US)",
    and "Predator" all surface as one candidate group instead of
    permanently-separate pool entries. All of the country/language
    stripping is allowlist-only (same pattern as _KNOWN_LANGUAGE_CODES +
    exception-set guard used by _strip_lang_prefixes) so it never fires on
    an unrelated leading or trailing word. Grouping only; the actual merge
    still goes through the normal review/confirm flow below, same as any
    other candidate this function surfaces.

    A same-name row with NO year (year IS NULL) never enters the
    year-proximity pass -- there's no year to compare. But if it shares a
    tmdb_id with a row that DID make it into a cluster, that shared id is
    already proof (same standard _split_by_tmdb_conflict uses to split
    clusters apart), so it's folded into that cluster after the fact rather
    than silently dropped. This is exactly the real case that motivated it:
    a provider's "12 Strong" row importing with no year sitting right next
    to a dated "12 Strong (2018)" row, both same tmdb_id, never clustering
    because the null-year row never got as far as the year-proximity check.

    Pass (4), after every name-key bucket above has been processed: any row
    that never joined a same-name cluster (its bucket's lone dated row, or
    an undated row whose tmdb_id never matched a cluster) is a candidate for
    one final CROSS-bucket tmdb_id match. Two rows can carry a genuinely
    different name-key -- a doubled year ("Title (2020) (2020)"), a
    leftover prefix/suffix the cosmetic-normalize pass doesn't cover --
    while still being the same confirmed title, and pass (1)-(3) never put
    them in the same bucket to compare in the first place. Same tmdb_id
    proof standard as pass (3) (_split_by_tmdb_conflict), just applied
    across bucket boundaries instead of within one (beads-cd4).

    Pass (5), after pass (4): any row STILL unclustered is grouped purely by
    year-stripped base name (_base_name_for_dedup -- same punctuation
    normalization as pass (1), plus stripping a trailing "(YYYY)"), and kept
    as a candidate ONLY if the group mixes at least one confirmed-tmdb_id row
    with at least one no-tmdb_id row -- exactly the case passes (1)-(4) can
    never catch, since there's no shared name-key bucket (year-suffix
    formatting differs, e.g. "Crashing" vs "Crashing (2016)") and no shared
    tmdb_id to cross-bucket-match on (one side has none). Unlike pass (4),
    same-base-name is a WEAKER signal than a shared tmdb_id -- it's not proof,
    just a plausible pairing for a human to confirm -- so this pass can only
    ever produce a manual-review candidate; it is never read by either
    auto-merge path (auto_merge_movie_by_tmdb / auto_merge_series_by_tmdb),
    which both require a confirmed tmdb_id shared by BOTH sides and never
    call this function.

    A final language-conflict split (beads-974 Step 2) runs after every pass
    above has finished building candidate_groups: a shared tmdb_id or name
    match is proof of same-title, but not proof a pairing should be offered
    as a single merge candidate if the two sides carry zero overlapping
    source language -- see _split_by_language_conflict's docstring for the
    same reasoning as the auto-merge gate's identical Step 1 check."""
    table = "movies" if content_type == "movie" else "series"
    id_col = "movie_id" if content_type == "movie" else "series_id"
    placements_table = "movie_category_placements" if content_type == "movie" else "series_category_placements"

    conn = _connect()
    try:
        rows = conn.execute(
            f"SELECT id, name, year, tmdb_id, poster_url FROM {table} WHERE review_excluded=0"
        ).fetchall()

        # Suspect/placeholder ids prove nothing -- treat as "no id" so they
        # can't join or split clusters (rows still cluster on name+year).
        _id_counts: dict[str, int] = {}
        for r in rows:
            if r["tmdb_id"]:
                _id_counts[str(r["tmdb_id"])] = _id_counts.get(str(r["tmdb_id"]), 0) + 1
        _suspect_ids = {
            t for t, c in _id_counts.items()
            if is_placeholder_tmdb_id(t)
            or (c >= _SUSPECT_CLUSTER_MIN_DISTINCT_TITLES and is_suspect_tmdb_id(content_type, t, conn))
        }
        rows = [{**dict(r), "tmdb_id": None} if str(r["tmdb_id"] or "") in _suspect_ids else r for r in rows]

        match_quality_prefixes = get_duplicate_finder_quality_prefix_matching()
        by_name: dict[str, list[dict]] = {}
        for r in rows:
            raw_name = r["name"]
            if match_quality_prefixes:
                raw_name = _strip_quality_lang_prefix_for_dedup(raw_name)
                raw_name = _strip_country_suffix_for_dedup(raw_name)
            key = _normalize_title_for_dedup(raw_name)
            if match_quality_prefixes:
                key = _strip_quality_prefix_for_dedup(key)
            by_name.setdefault(key, []).append({
                "id": r["id"], "name": r["name"], "year": r["year"],
                "tmdb_id": r["tmdb_id"], "poster_url": r["poster_url"],
            })

        ignored = set(list_ignored_duplicate_signatures(content_type))
        candidate_groups: list[list[dict]] = []
        unclustered: list[dict] = []
        for items in by_name.values():
            dated = [i for i in items if i["year"] is not None]
            undated_by_tmdb: dict[str, list[dict]] = {}
            for i in items:
                if i["year"] is None and i.get("tmdb_id"):
                    undated_by_tmdb.setdefault(i["tmdb_id"], []).append(i)

            if len(dated) < 2 and not undated_by_tmdb:
                unclustered.extend(items)
                continue

            bucket_grouped_ids: set[int] = set()
            for year_cluster in _split_by_year_proximity(dated):
                for sub in _split_by_tmdb_conflict(year_cluster):
                    cluster_tmdb_ids = {i["tmdb_id"] for i in sub if i.get("tmdb_id")}
                    for tid in cluster_tmdb_ids:
                        sub = sub + undated_by_tmdb.pop(tid, [])
                    if len(sub) < 2:
                        continue
                    if _duplicate_ignore_signature([i["id"] for i in sub]) in ignored:
                        continue
                    candidate_groups.append(sub)
                    bucket_grouped_ids.update(i["id"] for i in sub)

            # Undated rows whose tmdb_id never matched a dated cluster above
            # (e.g. every row sharing that name has no year) still cluster with
            # each other on tmdb_id alone -- same proof standard, just with no
            # dated row to attach to.
            for tid, leftover in undated_by_tmdb.items():
                if len(leftover) < 2:
                    continue
                if _duplicate_ignore_signature([i["id"] for i in leftover]) in ignored:
                    continue
                candidate_groups.append(leftover)
                bucket_grouped_ids.update(i["id"] for i in leftover)

            # Rows in this name-key bucket that never joined a same-name cluster
            # (e.g. the bucket's lone dated row, or an undated row whose tmdb_id
            # never matched) stay real candidates for the cross-bucket pass below
            # -- a different name-key artifact (doubled year, leftover prefix the
            # cosmetic-normalize pass doesn't cover) is exactly what put them in
            # a different bucket in the first place.
            unclustered.extend(i for i in items if i["id"] not in bucket_grouped_ids)

        # Cross-bucket pass (beads-cd4): two rows can share a CONFIRMED tmdb_id
        # while never landing in the same by_name bucket at all -- tmdb_id
        # agreement is the same proof standard _split_by_tmdb_conflict already
        # trusts to SPLIT a cluster apart, so it's equally trustworthy to JOIN
        # one here -- this only fires on rows that didn't already cluster by
        # name, so it can't undo any of the name-based grouping above, only add
        # clusters that grouping missed.
        cross_by_tmdb: dict[str, list[dict]] = {}
        for i in unclustered:
            if i.get("tmdb_id"):
                cross_by_tmdb.setdefault(i["tmdb_id"], []).append(i)
        pass4_grouped_ids: set[int] = set()
        for tid, group in cross_by_tmdb.items():
            if len(group) < 2:
                continue
            ids = [i["id"] for i in group]
            if _duplicate_ignore_signature(ids) in ignored:
                continue
            candidate_groups.append(group)
            pass4_grouped_ids.update(ids)

        # Pass 5 (beads-8sl): a row with a CONFIRMED tmdb_id and a same-base-name
        # row with NO tmdb_id at all never had anything to match on in pass 4 --
        # there's no shared id to cross-bucket-join, and they never shared a
        # pass (1) name-key bucket in the first place whenever one side carries
        # a "(YYYY)" the other lacks. Grouped here purely on year-stripped base
        # name (_base_name_for_dedup) since there's no tmdb_id to prove the
        # match -- this is NOT proof the way a shared tmdb_id is, so unlike pass
        # 4 this can only ever surface a manual-review candidate, never feed an
        # auto-merge path.
        still_unclustered = [i for i in unclustered if i["id"] not in pass4_grouped_ids]
        by_base_name: dict[str, list[dict]] = {}
        for i in still_unclustered:
            by_base_name.setdefault(_base_name_for_dedup(i["name"]), []).append(i)
        for base_name, group in by_base_name.items():
            if len(group) < 2:
                continue
            has_id = any(i.get("tmdb_id") for i in group)
            missing_id = any(not i.get("tmdb_id") for i in group)
            if not (has_id and missing_id):
                continue
            for sub in _split_by_tmdb_conflict(group):
                if len(sub) < 2:
                    continue
                ids = [i["id"] for i in sub]
                if _duplicate_ignore_signature(ids) in ignored:
                    continue
                candidate_groups.append(sub)

        # beads-974 (Step 2): applied once, after every pass above has finished
        # building candidate_groups, rather than at each individual append site
        # -- see _split_by_language_conflict's docstring. Re-check
        # ignored-signature per resulting sub-group since a human may have
        # dismissed one language pairing but not another.
        language_split_groups: list[list[dict]] = []
        for items in candidate_groups:
            for sub in _split_by_language_conflict(content_type, items):
                if len(sub) < 2:
                    continue
                if _duplicate_ignore_signature([i["id"] for i in sub]) in ignored:
                    continue
                language_split_groups.append(sub)
        candidate_groups = language_split_groups

        if not candidate_groups:
            conn.close()
            return []

        all_ids = [i["id"] for items in candidate_groups for i in items]
        placeholders = ",".join("?" for _ in all_ids)

        if content_type == "movie":
            src_counts = conn.execute(
                f"SELECT movie_id AS id, COUNT(*) c FROM movie_sources WHERE movie_id IN ({placeholders}) GROUP BY movie_id",
                all_ids,
            ).fetchall()
        else:
            # series_sources (provider-level "this provider carries this series",
            # populated at catalog-import time) rather than episode_sources
            # (provider-level "this provider's episode N is playable", only
            # populated once enrich_series has actually run for that series) --
            # a series can be genuinely backed by 1-2 real providers long before
            # its episodes get enriched, and counting via episode_sources made
            # every not-yet-enriched series show "0 sources" in the Duplicate
            # Finder even though it's actively carried.
            src_counts = conn.execute(f"""
            SELECT series_id AS id, COUNT(*) c FROM series_sources
            WHERE series_id IN ({placeholders}) GROUP BY series_id
        """, all_ids).fetchall()
        src_count_by_id = {r["id"]: r["c"] for r in src_counts}

        cat_counts = conn.execute(
            f"SELECT {id_col} AS id, COUNT(*) c FROM {placements_table} WHERE {id_col} IN ({placeholders}) GROUP BY {id_col}",
            all_ids,
        ).fetchall()
        cat_count_by_id = {r["id"]: r["c"] for r in cat_counts}

        # A "duplicate" backed by 1 source from a single provider is a very
        # different trust level than one with several sources across several
        # providers -- invisible from source_count alone, so the reviewer sees
        # which providers actually back each candidate, not just how many.
        if content_type == "movie":
            provider_rows = conn.execute(f"""
            SELECT DISTINCT ms.movie_id AS id, p.name AS provider_name
            FROM movie_sources ms JOIN providers p ON p.id = ms.provider_id
            WHERE ms.movie_id IN ({placeholders})
        """, all_ids).fetchall()
        else:
            # Same series_sources-vs-episode_sources reasoning as source_count
            # above -- provider names should reflect who carries the series,
            # not just who's already had its episodes enriched.
            provider_rows = conn.execute(f"""
            SELECT DISTINCT ss.series_id AS id, p.name AS provider_name
            FROM series_sources ss JOIN providers p ON p.id = ss.provider_id
            WHERE ss.series_id IN ({placeholders})
        """, all_ids).fetchall()
        provider_names_by_id: dict[int, list[str]] = {}
        for r in provider_rows:
            provider_names_by_id.setdefault(r["id"], []).append(r["provider_name"])
        conn.close()

        result = []
        for items in candidate_groups:
            for i in items:
                i["source_count"] = src_count_by_id.get(i["id"], 0)
                i["category_count"] = cat_count_by_id.get(i["id"], 0)
                i["provider_names"] = provider_names_by_id.get(i["id"], [])
            # Most-sourced/most-placed first -- the obvious default "keep" pick.
            items.sort(key=lambda i: (-i["source_count"], -i["category_count"]))
            result.append({"items": items})
        result.sort(key=lambda g: -sum(i["source_count"] for i in g["items"]))
        return result
    finally:
        conn.close()


def merge_duplicate_group(content_type: str, keep_id: int, merge_ids: list[int]) -> dict:
    merged = 0
    for mid in merge_ids:
        if mid == keep_id:
            continue
        if content_type == "movie":
            merge_movie(mid, keep_id)
        else:
            merge_series(mid, keep_id)
        merged += 1
    return {"kept_id": keep_id, "merged_count": merged}


def merge_duplicate_groups_bulk(content_type: str, groups: list[tuple[int, list[int]]], _retry_depth: int = 0) -> dict:
    """Batch counterpart to merge_duplicate_group -- used by the
    /duplicates/merge-confirmed/ bulk actions (GH issue #2's second pass and
    the original all-confirmed-matches merge), which can hand back hundreds
    to low-thousands of groups in one request.

    Real bug found live 2026-08-23, same shape as bulk_import_movies/series'
    own 2026-07-30/07-31 incidents (see _WRITE_LOCK's docstring):
    merge_duplicate_group's per-pair loop called merge_movie/merge_series,
    each of which acquires _WRITE_LOCK, opens its OWN connection, and commits
    individually -- fine for a handful of groups, but a 993-group request
    under concurrent bulk TMDB enrichment (both real concurrent-usage cases,
    not edge cases) took 8+ minutes and then hard-failed with an unhandled
    'database is locked' OperationalError, permanently losing every item
    after the failure point. A single one-connection/one-commit batch isn't
    the fix either -- enrichment's own writes don't go through _WRITE_LOCK,
    so a lone giant transaction is still exposed to the same mid-batch lock
    error, and holding the writer lock continuously for minutes starves
    every other writer exactly like the 2026-07-31 incident this function
    mirrors. So: one connection, one _WRITE_LOCK acquisition, but each
    individual merge wrapped in _item_savepoint (one bad/contended item
    can't lose the rest), periodic commit + lock release/reacquire every
    batch_size items (bounds how long any other writer is blocked), and
    transient 'database is locked' failures collected for one more retry
    pass instead of being treated as permanent losses."""
    items = [(keep_id, from_id) for keep_id, merge_ids in groups for from_id in merge_ids if from_id != keep_id]
    if not items:
        return {"merged_groups": len(groups), "merged_items": 0}

    batch_size = 25
    merged_items = 0
    lock_retry_items: list[tuple[int, int]] = []
    _WRITE_LOCK.acquire()
    try:
        conn = _connect()
        try:
            for i, (keep_id, from_id) in enumerate(items):
                try:
                    with _item_savepoint(conn):
                        if content_type == "movie":
                            _merge_movie_row(conn, from_id, keep_id)
                        else:
                            _merge_series_row(conn, from_id, keep_id)
                    merged_items += 1
                except sqlite3.OperationalError as exc:
                    # Same transient-vs-permanent distinction as bulk_import_movies'
                    # identical handling -- a lock collision here means another
                    # writer (enrichment, a provider sync) briefly held the
                    # engine-level write lock, not that this pair is bad.
                    if "locked" in str(exc).lower() and _retry_depth < _MAX_LOCK_RETRY_DEPTH:
                        lock_retry_items.append((keep_id, from_id))
                    else:
                        logger.warning("[vod_db] merge_duplicate_groups_bulk: skipped keep_id=%s from_id=%s: %s", keep_id, from_id, exc)
                except Exception as exc:
                    logger.warning("[vod_db] merge_duplicate_groups_bulk: skipped keep_id=%s from_id=%s: %s", keep_id, from_id, exc)
                finally:
                    if (i + 1) % batch_size == 0:
                        _commit_with_retry(conn)
                        _WRITE_LOCK.release()
                        _WRITE_LOCK.acquire()
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()
    finally:
        _WRITE_LOCK.release()

    if lock_retry_items:
        time.sleep(0.5 * (_retry_depth + 1))
        logger.info("[vod_db] merge_duplicate_groups_bulk: retrying %d item(s) after transient lock contention (pass %d/%d)",
                     len(lock_retry_items), _retry_depth + 1, _MAX_LOCK_RETRY_DEPTH)
        retry_groups = [(keep_id, [from_id]) for keep_id, from_id in lock_retry_items]
        retry_result = merge_duplicate_groups_bulk(content_type, retry_groups, _retry_depth=_retry_depth + 1)
        merged_items += retry_result["merged_items"]

    return {"merged_groups": len(groups), "merged_items": merged_items}


# ── XC clients ───────────────────────────────────────────────────────────────
# One credential pair per downstream Dispatcharr instance (or any other XC
# client) allowed to pull this pool. Auto-generated, high-entropy username/
# password rather than anything user-chosen — this is the only thing standing
# between the XC catalog and the open internet if this server is ever reached
# from outside a trusted network, so it needs to be as strong as a real API
# key, not a typed password. See xc_server.py's _authenticate.

def _generate_xc_username() -> str:
    return f"vm-{secrets.token_hex(4)}"


def _generate_xc_password() -> str:
    return secrets.token_urlsafe(32)


def create_xc_client(label: str, ip_allowlist: str | None = None) -> dict:
    with _WRITE_LOCK:
        username = _generate_xc_username()
        password = _generate_xc_password()
        conn = _connect()
        try:
            cur = conn.execute(
                "INSERT INTO xc_clients (label, username, password, enabled, ip_allowlist, created_at) VALUES (?,?,?,1,?,?)",
                (label, username, encrypt_value(password), ip_allowlist, _now()),
            )
            client_id = cur.lastrowid
            _commit_with_retry(conn)
            conn.close()
            return get_xc_client(client_id)
        finally:
            conn.close()


def list_xc_clients() -> list[dict]:
    conn = _connect()
    try:
        rows = [dict(r) for r in conn.execute("SELECT * FROM xc_clients ORDER BY created_at ASC").fetchall()]
        conn.close()
        for r in rows:
            r["password"] = decrypt_value(r["password"])
        return rows
    finally:
        conn.close()


def list_enabled_xc_clients() -> list[dict]:
    conn = _connect()
    try:
        rows = [dict(r) for r in conn.execute("SELECT * FROM xc_clients WHERE enabled=1 ORDER BY created_at ASC").fetchall()]
        conn.close()
        for r in rows:
            r["password"] = decrypt_value(r["password"])
        return rows
    finally:
        conn.close()


def get_xc_client(client_id: int) -> dict | None:
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM xc_clients WHERE id=?", (client_id,)).fetchone()
        conn.close()
        if not row:
            return None
        d = dict(row)
        d["password"] = decrypt_value(d["password"])
        return d
    finally:
        conn.close()


def get_default_xc_client() -> dict | None:
    """The oldest enabled client -- used only where a single representative
    credential pair is needed (e.g. building a copy/preview URL in the UI),
    not for real auth decisions. Any enabled client's credentials work
    identically for that purpose since they all see the same pool."""
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM xc_clients WHERE enabled=1 ORDER BY created_at ASC LIMIT 1").fetchone()
        conn.close()
        if not row:
            return None
        d = dict(row)
        d["password"] = decrypt_value(d["password"])
        return d
    finally:
        conn.close()


def update_xc_client(
    client_id: int, label: str | None = None, enabled: bool | None = None,
    ip_allowlist: str | None = None, clear_ip_allowlist: bool = False,
    category_allowlist: str | None = None, clear_category_allowlist: bool = False,
) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            if label is not None:
                conn.execute("UPDATE xc_clients SET label=? WHERE id=?", (label, client_id))
            if enabled is not None:
                conn.execute("UPDATE xc_clients SET enabled=? WHERE id=?", (int(enabled), client_id))
            if clear_ip_allowlist:
                conn.execute("UPDATE xc_clients SET ip_allowlist=NULL WHERE id=?", (client_id,))
            elif ip_allowlist is not None:
                conn.execute("UPDATE xc_clients SET ip_allowlist=? WHERE id=?", (ip_allowlist, client_id))
            if clear_category_allowlist:
                conn.execute("UPDATE xc_clients SET category_allowlist=NULL WHERE id=?", (client_id,))
            elif category_allowlist is not None:
                conn.execute("UPDATE xc_clients SET category_allowlist=? WHERE id=?", (category_allowlist, client_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def regenerate_xc_client_secret(client_id: int) -> dict:
    with _WRITE_LOCK:
        password = _generate_xc_password()
        conn = _connect()
        try:
            conn.execute("UPDATE xc_clients SET password=? WHERE id=?", (encrypt_value(password), client_id))
            _commit_with_retry(conn)
            conn.close()
            return get_xc_client(client_id)
        finally:
            conn.close()


def delete_xc_client(client_id: int) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("DELETE FROM xc_clients WHERE id=?", (client_id,))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def record_xc_client_seen(client_id: int, ip: str) -> None:
    """Runs under _WRITE_LOCK despite being a small, frequent write (unlike
    most of that lock's other exemptions -- see its docstring) because every
    single authenticated hit on xc_server.py calls this, including the
    catalog-metadata endpoints real XC clients (Dispatcharr) poll heavily
    during a refresh. Confirmed live 2026-09-04: an in-progress merge_series
    (which does hold _WRITE_LOCK) collided with this unlocked write, raised
    'database is locked' past sqlite3's own busy_timeout, and surfaced as an
    unhandled 500 on a completely unrelated Dispatcharr get_series_info call
    -- exactly the write-starvation failure mode _WRITE_LOCK exists to avoid."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE xc_clients SET last_seen_at=?, last_seen_ip=? WHERE id=?", (_now(), ip, client_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


# ── Dispatcharr connections ─────────────────────────────────────────────────
# The other side of running against multiple Dispatcharr instances (see
# xc_clients above, which is who's allowed to *pull from* VOD Manager): this
# is who VOD Manager itself *reaches out to*, for two purposes that used to
# assume there was only ever one such instance --
#   1. vod_sync.py pushes each provider's max_streams into a Dispatcharr
#      account's connection-limit profiles (vod_relay_account_id: which
#      account on this connection is the one pointing back at VOD Manager).
#   2. xc_server.py's shared-connection-limit coordination (_try_reserve_capacity)
#      checks live-TV viewer counts against a real provider's total cap --
#      see provider_live_accounts below, since a single real provider can
#      have its own separate native live-TV account on more than one
#      Dispatcharr instance, all drawing from the same real connection pool.

def create_dispatcharr_connection(label: str, url: str, token: str) -> int:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            cur = conn.execute(
                "INSERT INTO dispatcharr_connections (label, url, token, created_at) VALUES (?,?,?,?)",
                (label, url.rstrip("/"), encrypt_value(token), _now()),
            )
            connection_id = cur.lastrowid
            _commit_with_retry(conn)
            conn.close()
            return connection_id
        finally:
            conn.close()


def list_dispatcharr_connections() -> list[dict]:
    conn = _connect()
    try:
        rows = [dict(r) for r in conn.execute("SELECT * FROM dispatcharr_connections ORDER BY created_at ASC").fetchall()]
        conn.close()
        for r in rows:
            r["token"] = decrypt_value(r["token"])
        return rows
    finally:
        conn.close()


def get_dispatcharr_connection(connection_id: int) -> dict | None:
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM dispatcharr_connections WHERE id=?", (connection_id,)).fetchone()
        conn.close()
        if not row:
            return None
        d = dict(row)
        d["token"] = decrypt_value(d["token"])
        return d
    finally:
        conn.close()


def update_dispatcharr_connection(
    connection_id: int, label: str | None = None, url: str | None = None,
    token: str | None = None, vod_relay_account_id: int | None = None,
    clear_vod_relay_account_id: bool = False,
) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            if label is not None:
                conn.execute("UPDATE dispatcharr_connections SET label=? WHERE id=?", (label, connection_id))
            if url is not None:
                conn.execute("UPDATE dispatcharr_connections SET url=? WHERE id=?", (url.rstrip("/"), connection_id))
            if token is not None:
                conn.execute("UPDATE dispatcharr_connections SET token=? WHERE id=?", (encrypt_value(token), connection_id))
            if clear_vod_relay_account_id:
                conn.execute("UPDATE dispatcharr_connections SET vod_relay_account_id=NULL WHERE id=?", (connection_id,))
            elif vod_relay_account_id is not None:
                conn.execute("UPDATE dispatcharr_connections SET vod_relay_account_id=? WHERE id=?", (vod_relay_account_id, connection_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def delete_dispatcharr_connection(connection_id: int) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("DELETE FROM dispatcharr_connections WHERE id=?", (connection_id,))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


# ── Provider live-TV accounts (for shared connection-limit coordination) ────

def list_provider_live_accounts_for_connection(connection_id: int) -> list[dict]:
    """Every provider already linked to ANY Dispatcharr account on this one
    connection -- one query instead of an admin-side N+1 over every
    provider, used by vod_sync's discovery flow to know which real
    Dispatcharr accounts are already imported (and by whom) before offering
    them again."""
    conn = _connect()
    try:
        rows = [dict(r) for r in conn.execute("""
        SELECT pla.*, p.name AS provider_name FROM provider_live_accounts pla
        JOIN providers p ON p.id = pla.provider_id
        WHERE pla.dispatcharr_connection_id=?
    """, (connection_id,)).fetchall()]
        conn.close()
        return rows
    finally:
        conn.close()


def list_provider_live_accounts(provider_id: int) -> list[dict]:
    conn = _connect()
    try:
        rows = [dict(r) for r in conn.execute("""
        SELECT pla.*, dc.label AS connection_label FROM provider_live_accounts pla
        JOIN dispatcharr_connections dc ON dc.id = pla.dispatcharr_connection_id
        WHERE pla.provider_id=?
        ORDER BY dc.label
    """, (provider_id,)).fetchall()]
        conn.close()
        return rows
    finally:
        conn.close()


def set_provider_live_account(provider_id: int, connection_id: int, account_id: int, profile_id: int | None = None) -> int:
    """Upsert -- one row per (provider, connection) pair; setting it again
    for the same connection just updates the account id.

    profile_id optionally scopes capacity coordination (xc_server._try_reserve_capacity)
    to ONE Dispatcharr M3U profile within that account instead of the whole
    account -- needed when a single Dispatcharr M3U source actually represents
    several separate real upstream logins (e.g. a provider selling "5x1"
    single-connection accounts, each added to Dispatcharr as its own profile
    under one source). Left null, behavior is unchanged: the whole account's
    viewer count is used, correct for the common case of one real login with
    N connections and no profile split."""
    conn = _connect()
    try:
        cur = conn.execute(
            """INSERT INTO provider_live_accounts (provider_id, dispatcharr_connection_id, dispatcharr_account_id, dispatcharr_profile_id)
           VALUES (?,?,?,?)
           ON CONFLICT(provider_id, dispatcharr_connection_id) DO UPDATE SET
               dispatcharr_account_id=excluded.dispatcharr_account_id,
               dispatcharr_profile_id=excluded.dispatcharr_profile_id""",
            (provider_id, connection_id, account_id, profile_id),
        )
        _commit_with_retry(conn)
        row_id = conn.execute(
            "SELECT id FROM provider_live_accounts WHERE provider_id=? AND dispatcharr_connection_id=?",
            (provider_id, connection_id),
        ).fetchone()["id"]
        conn.close()
        return row_id
    finally:
        conn.close()


def remove_provider_live_account(link_id: int) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("DELETE FROM provider_live_accounts WHERE id=?", (link_id,))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


# ── Provider sub-accounts (vod_manager-4dh) ──────────────────────────────────
# Multiple real logins under one provider entry, matching Dispatcharr's own
# M3U-account-with-profiles model. See provider_sub_accounts' CREATE TABLE
# comment for why capacity is tracked per sub-account with no aggregate --
# xc_server._select_upstream_credentials is where that's actually enforced.

def list_provider_sub_accounts(provider_id: int) -> list[dict]:
    conn = _connect()
    try:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM provider_sub_accounts WHERE provider_id=? ORDER BY sort_order, id", (provider_id,)
        ).fetchall()]
        conn.close()
        for r in rows:
            r["password"] = decrypt_value(r["password"])
        return rows
    finally:
        conn.close()


def get_provider_sub_account(sub_account_id: int) -> dict | None:
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM provider_sub_accounts WHERE id=?", (sub_account_id,)).fetchone()
        conn.close()
        if not row:
            return None
        d = dict(row)
        d["password"] = decrypt_value(d["password"])
        return d
    finally:
        conn.close()


def create_provider_sub_account(
    provider_id: int, label: str, username: str, password: str,
    max_streams: int = 0, sort_order: int = 0,
) -> int:
    conn = _connect()
    try:
        cur = conn.execute(
            """INSERT INTO provider_sub_accounts (provider_id, label, username, password, max_streams, sort_order, created_at)
           VALUES (?,?,?,?,?,?,?)""",
            (provider_id, label, username, encrypt_value(password), max_streams, sort_order, _now()),
        )
        _commit_with_retry(conn)
        conn.close()
        return cur.lastrowid
    finally:
        conn.close()


def update_provider_sub_account(
    sub_account_id: int, label: str | None = None, username: str | None = None, password: str | None = None,
    max_streams: int | None = None, is_active: bool | None = None, sort_order: int | None = None,
) -> None:
    with _WRITE_LOCK:
        sets, params = [], []
        if label is not None:
            sets.append("label=?"); params.append(label)
        if username is not None:
            sets.append("username=?"); params.append(username)
        if password is not None:
            sets.append("password=?"); params.append(encrypt_value(password))
        if max_streams is not None:
            sets.append("max_streams=?"); params.append(max_streams)
        if is_active is not None:
            sets.append("is_active=?"); params.append(int(is_active))
        if sort_order is not None:
            sets.append("sort_order=?"); params.append(sort_order)
        if not sets:
            return
        conn = _connect()
        try:
            conn.execute(f"UPDATE provider_sub_accounts SET {', '.join(sets)} WHERE id=?", (*params, sub_account_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def delete_provider_sub_account(sub_account_id: int) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("DELETE FROM provider_sub_accounts WHERE id=?", (sub_account_id,))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def list_provider_sub_account_live_accounts(sub_account_id: int) -> list[dict]:
    conn = _connect()
    try:
        rows = [dict(r) for r in conn.execute("""
        SELECT psla.*, dc.label AS connection_label FROM provider_sub_account_live_accounts psla
        JOIN dispatcharr_connections dc ON dc.id = psla.dispatcharr_connection_id
        WHERE psla.sub_account_id=?
        ORDER BY dc.label
    """, (sub_account_id,)).fetchall()]
        conn.close()
        return rows
    finally:
        conn.close()


def set_provider_sub_account_live_account(sub_account_id: int, connection_id: int, account_id: int, profile_id: int | None = None) -> int:
    """Sub-account equivalent of set_provider_live_account -- see there for
    the upsert-by-(sub_account, connection) shape."""
    conn = _connect()
    try:
        conn.execute(
            """INSERT INTO provider_sub_account_live_accounts (sub_account_id, dispatcharr_connection_id, dispatcharr_account_id, dispatcharr_profile_id)
           VALUES (?,?,?,?)
           ON CONFLICT(sub_account_id, dispatcharr_connection_id) DO UPDATE SET
               dispatcharr_account_id=excluded.dispatcharr_account_id,
               dispatcharr_profile_id=excluded.dispatcharr_profile_id""",
            (sub_account_id, connection_id, account_id, profile_id),
        )
        _commit_with_retry(conn)
        row_id = conn.execute(
            "SELECT id FROM provider_sub_account_live_accounts WHERE sub_account_id=? AND dispatcharr_connection_id=?",
            (sub_account_id, connection_id),
        ).fetchone()["id"]
        conn.close()
        return row_id
    finally:
        conn.close()


def remove_provider_sub_account_live_account(link_id: int) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("DELETE FROM provider_sub_account_live_accounts WHERE id=?", (link_id,))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def merge_providers_into_subaccounts(primary_provider_id: int, other_provider_ids: list[int]) -> dict:
    """vod_manager-q78: migrates N pre-existing separately-created provider
    rows (the old manual workaround for a split "5x1"-style subscription --
    one row per real login, each independently profile-scoped -- from before
    vod_manager-4dh's native sub-accounts existed) into sub-accounts of one
    primary provider. Each other provider becomes one new sub-account under
    primary (label = its own name, its own username/password/
    shared_connection_limit as max_streams, same relative priority as
    sort_order). Its content (movie_sources/episode_sources) is RE-POINTED
    to primary_provider_id, never deleted -- this is a consolidation, not a
    purge, unlike delete_provider. Its provider_live_accounts links become
    provider_sub_account_live_accounts links on the new sub-account, so
    Dispatcharr live-viewer-count capacity coordination isn't lost in the
    move. The now-empty other provider row is then removed via the existing
    delete_provider -- safe to call at that point since everything it would
    otherwise cascade-affect has already been moved off it.

    A source whose provider_stream_id happens to collide with one already on
    the primary provider (astronomically unlikely across two genuinely
    different real logins on two different real subscriptions, but not
    provably impossible) is left in place on the OLD provider rather than
    silently dropped -- reported back in providers_partially_merged so an
    admin can look at what's left before deciding what to do with it. An
    other-provider with any leftover collided sources is NOT deleted."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            primary = conn.execute("SELECT id, name FROM providers WHERE id=?", (primary_provider_id,)).fetchone()
            if not primary:
                conn.close()
                raise ValueError(f"primary provider {primary_provider_id} not found")

            movie_sources_moved = 0
            episode_sources_moved = 0
            movie_source_collisions = 0
            episode_source_collisions = 0
            live_accounts_migrated = 0
            sub_accounts_created = 0
            providers_removed: list[int] = []
            providers_partially_merged: list[dict] = []

            for other_id in other_provider_ids:
                if other_id == primary_provider_id:
                    continue
                other = conn.execute("SELECT * FROM providers WHERE id=?", (other_id,)).fetchone()
                if not other:
                    continue
                other = dict(other)

                sub_account_id = create_provider_sub_account(
                    primary_provider_id, other["name"], other["username"], decrypt_value(other["password"]),
                    max_streams=other.get("shared_connection_limit") or 0, sort_order=other.get("priority") or 0,
                )
                sub_accounts_created += 1

                # Re-pointed one row at a time (not a bulk UPDATE) so a collision on
                # one row doesn't block every other row on this same provider from
                # moving -- see this function's own docstring for the collision path.
                collided_movie_ids = []
                for row in conn.execute("SELECT id FROM movie_sources WHERE provider_id=?", (other_id,)).fetchall():
                    try:
                        conn.execute("UPDATE movie_sources SET provider_id=? WHERE id=?", (primary_provider_id, row["id"]))
                        movie_sources_moved += 1
                    except sqlite3.IntegrityError:
                        movie_source_collisions += 1
                        collided_movie_ids.append(row["id"])
                collided_episode_ids = []
                for row in conn.execute("SELECT id FROM episode_sources WHERE provider_id=?", (other_id,)).fetchall():
                    try:
                        conn.execute("UPDATE episode_sources SET provider_id=? WHERE id=?", (primary_provider_id, row["id"]))
                        episode_sources_moved += 1
                    except sqlite3.IntegrityError:
                        episode_source_collisions += 1
                        collided_episode_ids.append(row["id"])

                for link in conn.execute("SELECT * FROM provider_live_accounts WHERE provider_id=?", (other_id,)).fetchall():
                    conn.execute(
                        """INSERT INTO provider_sub_account_live_accounts (sub_account_id, dispatcharr_connection_id, dispatcharr_account_id, dispatcharr_profile_id)
                       VALUES (?,?,?,?)
                       ON CONFLICT(sub_account_id, dispatcharr_connection_id) DO UPDATE SET
                           dispatcharr_account_id=excluded.dispatcharr_account_id,
                           dispatcharr_profile_id=excluded.dispatcharr_profile_id""",
                        (sub_account_id, link["dispatcharr_connection_id"], link["dispatcharr_account_id"], link["dispatcharr_profile_id"]),
                    )
                    live_accounts_migrated += 1

                _commit_with_retry(conn)

                if collided_movie_ids or collided_episode_ids:
                    providers_partially_merged.append({
                        "provider_id": other_id, "name": other["name"],
                        "movie_collisions": len(collided_movie_ids), "episode_collisions": len(collided_episode_ids),
                    })
                else:
                    providers_removed.append(other_id)

            conn.close()

            for pid in providers_removed:
                delete_provider(pid)

            return {
                "sub_accounts_created": sub_accounts_created,
                "movie_sources_moved": movie_sources_moved,
                "episode_sources_moved": episode_sources_moved,
                "movie_source_collisions": movie_source_collisions,
                "episode_source_collisions": episode_source_collisions,
                "live_accounts_migrated": live_accounts_migrated,
                "providers_removed": len(providers_removed),
                "providers_partially_merged": providers_partially_merged,
            }
        finally:
            conn.close()


# ── Provider sync profiles (per-connection Dispatcharr profile id) ──────────
# Which Dispatcharr profile object (on a given connection's VOD-relay
# account) represents this provider's max_streams -- needed per-connection
# since syncing to N Dispatcharr instances means N separate profile objects,
# not one shared id.

def get_provider_sync_profile(provider_id: int, connection_id: int) -> int | None:
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT dispatcharr_profile_id FROM provider_sync_profiles WHERE provider_id=? AND dispatcharr_connection_id=?",
            (provider_id, connection_id),
        ).fetchone()
        conn.close()
        return row["dispatcharr_profile_id"] if row else None
    finally:
        conn.close()


def list_provider_sync_profiles(provider_id: int) -> list[dict]:
    """Every (connection, Dispatcharr profile) this provider's sync created or adopted on a VOD-relay account.
    Read before a provider is deleted: the delete cascades these rows away, and they are the only record of
    which profiles to remove from Dispatcharr."""
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT dispatcharr_connection_id AS connection_id, dispatcharr_profile_id AS profile_id "
            "FROM provider_sync_profiles WHERE provider_id=?", (provider_id,)).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def set_provider_sync_profile(provider_id: int, connection_id: int, profile_id: int) -> None:
    conn = _connect()
    try:
        conn.execute(
            """INSERT INTO provider_sync_profiles (provider_id, dispatcharr_connection_id, dispatcharr_profile_id)
           VALUES (?,?,?)
           ON CONFLICT(provider_id, dispatcharr_connection_id) DO UPDATE SET dispatcharr_profile_id=excluded.dispatcharr_profile_id""",
            (provider_id, connection_id, profile_id),
        )
        _commit_with_retry(conn)
        conn.close()
    finally:
        conn.close()


# ── Categories ───────────────────────────────────────────────────────────────

def upsert_category(
    name: str, content_type: str, is_smart: bool = False, sort_order: int = 0,
    rule_json: str | None = None,
) -> int:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            row = conn.execute("SELECT id FROM categories WHERE name = ? AND content_type = ?", (name, content_type)).fetchone()
            if row:
                category_id = row["id"]
                conn.execute(
                    "UPDATE categories SET content_type=?, is_smart=?, sort_order=?, rule_json=? WHERE id=?",
                    (content_type, int(is_smart), sort_order, rule_json, category_id),
                )
            else:
                cur = conn.execute(
                    "INSERT INTO categories (name, content_type, is_smart, sort_order, rule_json, created_at) VALUES (?,?,?,?,?,?)",
                    (name, content_type, int(is_smart), sort_order, rule_json, _now()),
                )
                category_id = cur.lastrowid
            _commit_with_retry(conn)
            conn.close()
            return category_id
        finally:
            conn.close()


def get_category(category_id: int) -> dict | None:
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM categories WHERE id=?", (category_id,)).fetchone()
        conn.close()
        return dict(row) if row else None
    finally:
        conn.close()


def get_category_by_name(name: str, content_type: str) -> dict | None:
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM categories WHERE name=? AND content_type=?", (name, content_type)).fetchone()
        conn.close()
        return dict(row) if row else None
    finally:
        conn.close()


def delete_category(category_id: int) -> None:
    """Hard delete. movie_category_placements/series_category_placements for
    this category cascade via FK — the movies/series themselves are untouched,
    just no longer placed in this category."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("DELETE FROM categories WHERE id=?", (category_id,))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_category_sort_order(category_id: int, sort_order: int) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE categories SET sort_order=? WHERE id=?", (sort_order, category_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_category_name(category_id: int, name: str) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE categories SET name=? WHERE id=?", (name, category_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_category_schedule_interval(category_id: int, interval_seconds: int | None, use_ai_evaluation: bool) -> None:
    """Per-rule recurring evaluation, opt-in (interval_seconds NULL = manual
    only, unchanged default behavior). use_ai_evaluation is a SEPARATE
    opt-in, default off -- rule-based evaluation is free (no external API
    call), so scheduling it has no real downside; AI-assisted evaluation
    costs real, recurring money against a whole catalog if left on by
    default, so a user must deliberately turn it on per-rule."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                "UPDATE categories SET schedule_interval_seconds=?, use_ai_evaluation=? WHERE id=?",
                (interval_seconds, int(use_ai_evaluation), category_id),
            )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def mark_category_evaluated(category_id: int) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE categories SET last_evaluated_at=? WHERE id=?", (_now(), category_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def categories_due_for_scheduled_evaluation() -> list[dict]:
    """Smart categories with a schedule_interval_seconds set, whose
    last_evaluated_at (any evaluation, manual or scheduled -- see
    evaluate_smart_category/mark_category_evaluated) is either null (never
    run) or older than their own configured interval. Same due-check shape
    as _is_stale/movie_needs_enrichment, just per-row instead of one global
    TTL, since each rule owns its own interval."""
    conn = _connect()
    try:
        rows = [dict(r) for r in conn.execute("""
        SELECT * FROM categories
        WHERE is_smart=1 AND rule_json IS NOT NULL AND schedule_interval_seconds IS NOT NULL
    """).fetchall()]
        conn.close()
        now = time.time()
        return [
            r for r in rows
            if not r["last_evaluated_at"] or (now - float(r["last_evaluated_at"])) > r["schedule_interval_seconds"]
        ]
    finally:
        conn.close()


def categories_due_for_scheduled_list_sync() -> list[dict]:
    """List-sourced categories (sync_sources or the legacy sync_source set)
    with their OWN schedule_interval_seconds explicitly set, whose
    last_evaluated_at is either null or older than that interval. Shares
    schedule_interval_seconds/last_evaluated_at with
    categories_due_for_scheduled_evaluation -- a category is realistically
    either smart-rule-driven or list-sync-driven, not both, so one interval
    field per category is enough. A category with a list source but NO own
    schedule_interval_seconds isn't returned here at all -- it's covered by
    the separate global list-sync interval instead (Settings -> Refresh
    Schedule), which is a true fallback default only for categories that
    haven't opted into their own cadence."""
    rows = [
        r for r in list_sync_categories()
        if r.get("schedule_interval_seconds") is not None
    ]
    now = time.time()
    return [
        r for r in rows
        if not r["last_evaluated_at"] or (now - float(r["last_evaluated_at"])) > r["schedule_interval_seconds"]
    ]


def set_category_ai_description(category_id: int, ai_description: str | None) -> None:
    """Persisted so a re-run of AI Evaluate (see ai_assist.py) doesn't require
    re-typing the description each time -- same pattern as sync_source for
    TMDB Lists categories."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE categories SET ai_description=? WHERE id=?", (ai_description, category_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_category_sync_source(category_id: int, sync_source: str | None) -> None:
    """sync_source e.g. 'tmdb_list:1234567' — see tmdb_sync.py for the actual
    fetch/match/place logic that reads this."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE categories SET sync_source=? WHERE id=?", (sync_source, category_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_category_sync_sources(category_id: int, sources: list[str]) -> None:
    """sources: a list of 'kind:ref' strings, e.g. ['tmdb_list:1234567',
    'mdblist:98765'] -- any provider mix, one category. See
    vod_list_sync.sync_category for the fetch/match/place logic that reads
    this. Stored as a JSON string (same convention as categories.rule_json),
    empty list stored as NULL so list_sync_categories' NOT NULL check still
    excludes a category that's been fully unlinked."""
    with _WRITE_LOCK:
        import json
        conn = _connect()
        try:
            conn.execute(
                "UPDATE categories SET sync_sources=? WHERE id=?",
                (json.dumps(sources) if sources else None, category_id),
            )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_category_sync_mode(category_id: int, sync_mode: str) -> None:
    with _WRITE_LOCK:
        if sync_mode not in ("add_only", "mirror"):
            raise ValueError(f"invalid sync_mode {sync_mode!r}")
        conn = _connect()
        try:
            conn.execute("UPDATE categories SET sync_mode=? WHERE id=?", (sync_mode, category_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def list_sync_categories() -> list[dict]:
    """All categories with sync_sources (or the legacy singular sync_source)
    configured — what the scheduled/manual sync walks."""
    conn = _connect()
    try:
        rows = conn.execute("""
        SELECT * FROM categories
        WHERE (sync_sources IS NOT NULL AND sync_sources != '')
           OR (sync_source IS NOT NULL AND sync_source != '')
    """).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_movie_by_tmdb_id(tmdb_id: str) -> dict | None:
    """ORDER BY id: tmdb_id isn't actually unique in the pool until
    Duplicate Finder merges them -- a real, expected transient state, not
    an error condition. Picks the lowest/most-established id deterministically
    rather than whatever SQLite happens to return first with no ORDER BY."""
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM movies WHERE tmdb_id=? ORDER BY id LIMIT 1", (str(tmdb_id),)).fetchone()
        conn.close()
        return dict(row) if row else None
    finally:
        conn.close()


def get_series_by_tmdb_id(tmdb_id: str) -> dict | None:
    """See get_movie_by_tmdb_id's identical docstring -- same reasoning."""
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM series WHERE tmdb_id=? ORDER BY id LIMIT 1", (str(tmdb_id),)).fetchone()
        conn.close()
        return dict(row) if row else None
    finally:
        conn.close()


def list_catalog_tmdb_ids() -> dict[str, set[int]]:
    """TMDB identities currently referenced by canonical catalog cards."""
    conn = _connect()
    try:
        movies = {int(row[0]) for row in conn.execute("SELECT DISTINCT tmdb_id FROM movies WHERE tmdb_id IS NOT NULL AND TRIM(tmdb_id)<>''").fetchall() if str(row[0]).strip().isdigit()}
        series = {int(row[0]) for row in conn.execute("SELECT DISTINCT tmdb_id FROM series WHERE tmdb_id IS NOT NULL AND TRIM(tmdb_id)<>''").fetchall() if str(row[0]).strip().isdigit()}
        return {"movie": movies, "tv": series}
    finally:
        conn.close()


def list_movies_with_tmdb_id(after_id: int, limit: int) -> list[dict]:
    """Cursor-paginated (by id, not OFFSET) so bulk_apply_tmdb_title_movies
    can keep calling this across a whole library in bounded batches without
    ever re-fetching a batch it already processed -- OFFSET would have kept
    returning the exact same first `limit` rows forever, since renaming a
    movie to already match TMDB's title doesn't remove it from a WHERE
    tmdb_id IS NOT NULL filter."""
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT id, name, year, tmdb_id FROM movies WHERE tmdb_id IS NOT NULL AND id > ? ORDER BY id LIMIT ?",
            (after_id, limit),
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def list_series_with_tmdb_id(after_id: int, limit: int) -> list[dict]:
    """See list_movies_with_tmdb_id's identical docstring."""
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT id, name, year, tmdb_id FROM series WHERE tmdb_id IS NOT NULL AND id > ? ORDER BY id LIMIT ?",
            (after_id, limit),
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def find_movie_by_title_year(title: str, year: int | None) -> dict | None:
    """Fallback for tmdb_sync's list matching: a pool movie only ever gets a
    tmdb_id at import time if the provider's own metadata happened to carry
    one (see vod_importer.py), so plenty of real pool items TMDB-list
    matching should hit sit there with tmdb_id NULL. Rather than reporting
    those as "not in pool" (the real complaint behind GH issue #3 -- a
    curated list like IMDB Top 250 matching "very few items"), fall back to
    the same normalized-title comparison find_pool_backfill_match already
    trusts, with a +/-1 year tolerance matching the Duplicate Finder's own
    (_split_by_year_proximity) since a provider-mislabeled release year is
    common and shouldn't sink an otherwise-exact title match."""
    normalized = _normalize_title_for_dedup(title)
    conn = _connect()
    try:
        rows = conn.execute("SELECT id, name, year FROM movies WHERE tmdb_id IS NULL").fetchall()
        conn.close()
        candidates = [r for r in rows if _normalize_title_for_dedup(r["name"]) == normalized]
        if not candidates:
            return None
        if year is not None:
            in_range = [r for r in candidates if r["year"] is not None and abs(r["year"] - year) <= 1]
            if in_range:
                candidates = in_range
        return dict(candidates[0])
    finally:
        conn.close()


def find_series_by_title_year(title: str, year: int | None) -> dict | None:
    """Series counterpart to find_movie_by_title_year -- see its docstring."""
    normalized = _normalize_title_for_dedup(title)
    conn = _connect()
    try:
        rows = conn.execute("SELECT id, name, year FROM series WHERE tmdb_id IS NULL").fetchall()
        conn.close()
        candidates = [r for r in rows if _normalize_title_for_dedup(r["name"]) == normalized]
        if not candidates:
            return None
        if year is not None:
            in_range = [r for r in candidates if r["year"] is not None and abs(r["year"] - year) <= 1]
            if in_range:
                candidates = in_range
        return dict(candidates[0])
    finally:
        conn.close()


def build_title_year_index(kind: str) -> dict[str, list[dict]]:
    """normalized title -> [{id, name, year}] for every pool item with no
    tmdb_id yet. List sync matches hundreds or thousands of list entries per
    run; building this once per sync replaces find_*_by_title_year's full-table
    read + normalize per entry (O(entries x pool), minutes on a large pool)."""
    table = "movies" if kind == "movie" else "series"
    conn = _connect()
    try:
        try:
            rows = conn.execute(f"SELECT id, name, year FROM {table} WHERE tmdb_id IS NULL").fetchall()
        finally:
            conn.close()
        index: dict[str, list[dict]] = {}
        for r in rows:
            index.setdefault(_normalize_title_for_dedup(r["name"]), []).append(dict(r))
        return index
    finally:
        conn.close()


def lookup_title_year_index(index: dict[str, list[dict]], title: str, year: int | None) -> dict | None:
    """Same rule as find_movie_by_title_year, against a prebuilt index."""
    candidates = index.get(_normalize_title_for_dedup(title)) or []
    if not candidates:
        return None
    if year is not None:
        in_range = [r for r in candidates if r["year"] is not None and abs(r["year"] - year) <= 1]
        if in_range:
            candidates = in_range
    return dict(candidates[0])


def list_categories(content_type: str | None = None, active_only: bool = False, with_counts: bool = False) -> list[dict]:
    """active_only=True is for what actually gets exported to Dispatcharr
    (xc_server's get_vod_categories/get_series_categories) -- a disabled
    category (see set_category_active) still exists and is fully usable
    inside VOD Manager itself (still placeable, still evaluable if smart),
    it's just not offered to Dispatcharr while off. Every other caller
    (the admin Manage Categories UI, seeding checks, etc.) wants the
    default False -- disabled categories should still be visible/manageable
    there, not disappear."""
    conn = _connect()
    try:
        where = []
        params: list = []
        if content_type:
            where.append("content_type=?")
            params.append(content_type)
        if active_only:
            where.append("is_active=1")
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        rows = conn.execute(f"SELECT * FROM categories {clause} ORDER BY sort_order, name", params).fetchall()
        result = [dict(r) for r in rows]
        if with_counts:
            # item_count = titles currently placed in the category (movies or
            # series per the category's content_type) -- lets the UI show size
            # at a glance and find empty categories.
            counts: dict[int, int] = {}
            for table, col in (("movie_category_placements", "movie_id"), ("series_category_placements", "series_id")):
                for r in conn.execute(
                    f"SELECT category_id, COUNT(DISTINCT {col}) c FROM {table} GROUP BY category_id"
                ).fetchall():
                    counts[r["category_id"]] = r["c"]
            for c in result:
                c["item_count"] = counts.get(c["id"], 0)
        conn.close()
        return result
    finally:
        conn.close()


def set_category_active(category_id: int, is_active: bool) -> None:
    """Soft on/off switch -- same pattern as providers.is_active. Disabling
    stops a category from being exported to Dispatcharr (list_categories
    active_only=True) without losing the category itself, its rule, or
    anything already placed in it -- e.g. a seasonal category (Halloween,
    Christmas) can be turned off after the season and back on next year
    without rebuilding it. Refuses to disable the last active category for
    a content_type, since that reproduces the exact "Dispatcharr aborts
    VOD refresh on an empty category list" bug _seed_default_categories
    exists to prevent -- this is the same failure reachable a different way."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            category = conn.execute("SELECT content_type FROM categories WHERE id=?", (category_id,)).fetchone()
            if not category:
                conn.close()
                raise ValueError(f"category {category_id} not found")
            if not is_active:
                active_count = conn.execute(
                    "SELECT COUNT(*) c FROM categories WHERE content_type=? AND is_active=1 AND id!=?",
                    (category["content_type"], category_id),
                ).fetchone()["c"]
                if active_count == 0:
                    conn.close()
                    raise ValueError(
                        f"Can't disable the last active {category['content_type']} category -- "
                        "at least 1 must stay active or Dispatcharr's VOD refresh will fail with an empty category list."
                    )
            conn.execute("UPDATE categories SET is_active=? WHERE id=?", (int(is_active), category_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def bulk_set_category_active(category_ids: list[int], is_active: bool) -> dict:
    """Bulk on/off toggle -- same last-active-category guard as
    set_category_active, but computed once across the whole batch instead
    of one row's stale count at a time, since disabling several categories
    from the same content_type in one action could otherwise pass a
    per-row check while still leaving that content_type with zero active
    categories once the whole batch lands."""
    with _WRITE_LOCK:
        if not category_ids:
            return {"changed": 0}
        conn = _connect()
        try:
            placeholders = ",".join("?" for _ in category_ids)
            if not is_active:
                rows = conn.execute(
                    f"SELECT DISTINCT content_type FROM categories WHERE id IN ({placeholders})", category_ids,
                ).fetchall()
                for row in rows:
                    ct = row["content_type"]
                    remaining = conn.execute(
                        f"SELECT COUNT(*) c FROM categories WHERE content_type=? AND is_active=1 AND id NOT IN ({placeholders})",
                        (ct, *category_ids),
                    ).fetchone()["c"]
                    if remaining == 0:
                        conn.close()
                        raise ValueError(
                            f"Can't disable every active {ct} category -- at least 1 must stay active or "
                            "Dispatcharr's VOD refresh will fail with an empty category list."
                        )
            conn.execute(f"UPDATE categories SET is_active=? WHERE id IN ({placeholders})", (int(is_active), *category_ids))
            _commit_with_retry(conn)
            conn.close()
            return {"changed": len(category_ids)}
        finally:
            conn.close()


def bulk_delete_categories(category_ids: list[int]) -> int:
    """Hard delete. movie_category_placements/series_category_placements
    for these categories cascade via FK -- the movies/series themselves
    are untouched, just no longer placed in these categories."""
    with _WRITE_LOCK:
        if not category_ids:
            return 0
        conn = _connect()
        try:
            placeholders = ",".join("?" for _ in category_ids)
            conn.execute(f"DELETE FROM categories WHERE id IN ({placeholders})", category_ids)
            _commit_with_retry(conn)
            conn.close()
            return len(category_ids)
        finally:
            conn.close()


_MMDD_RE = re.compile(r"^(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$")


def set_category_schedule(category_id: int, start_mmdd: str | None, end_mmdd: str | None) -> None:
    """Annual recurring on/off schedule for a category -- e.g. a Halloween
    category set to "10-01" -> "11-01" auto-enables every Oct 1 and
    auto-disables every Nov 1, without anyone remembering to flip it by
    hand each year. MM-DD strings (not full dates) so the recurrence is
    implicit -- no separate "repeat yearly" flag needed, and lexicographic
    string comparison already sorts the same as chronological order within
    a year (see _mmdd_in_range), including wraparound ranges that cross
    New Year's (e.g. Christmas: "12-01" -> "01-02").

    Both null clears the schedule (pure manual control, unchanged from
    before this feature existed). Setting only one is rejected -- a
    schedule needs both ends.

    Also immediately applies today's correct state -- e.g. creating a
    Halloween category and setting its schedule while already in mid-
    October shouldn't have to wait until next year's Oct 1 transition to
    turn on for the first time."""
    with _WRITE_LOCK:
        if (start_mmdd is None) != (end_mmdd is None):
            raise ValueError("both a start and end date are required to set a schedule (or clear both to remove it)")
        if start_mmdd is not None and not _MMDD_RE.match(start_mmdd):
            raise ValueError(f"invalid start date {start_mmdd!r} -- expected MM-DD")
        if end_mmdd is not None and not _MMDD_RE.match(end_mmdd):
            raise ValueError(f"invalid end date {end_mmdd!r} -- expected MM-DD")
        conn = _connect()
        try:
            if not conn.execute("SELECT 1 FROM categories WHERE id=?", (category_id,)).fetchone():
                conn.close()
                raise ValueError(f"category {category_id} not found")
            conn.execute(
                "UPDATE categories SET schedule_start_mmdd=?, schedule_end_mmdd=? WHERE id=?",
                (start_mmdd, end_mmdd, category_id),
            )
            _commit_with_retry(conn)
            conn.close()
            if start_mmdd is not None and end_mmdd is not None:
                should_be_active = _mmdd_in_range(_today_mmdd(), start_mmdd, end_mmdd)
                try:
                    set_category_active(category_id, should_be_active)
                except ValueError:
                    pass  # e.g. would disable the last active category -- schedule is still saved, just can't apply yet
        finally:
            conn.close()


def _today_mmdd() -> str:
    """UTC, not local/container time -- avoids the schedule silently landing
    on a different calendar day depending on which timezone the container
    happens to run in (same reasoning as the EPG pipeline's own UTC
    handling elsewhere in this app)."""
    return datetime.datetime.now(datetime.timezone.utc).strftime("%m-%d")


def _mmdd_in_range(today_mmdd: str, start_mmdd: str, end_mmdd: str) -> bool:
    if start_mmdd <= end_mmdd:
        return start_mmdd <= today_mmdd <= end_mmdd
    # Wraps around New Year's (e.g. "12-01" -> "01-02")
    return today_mmdd >= start_mmdd or today_mmdd <= end_mmdd


def apply_category_schedules(today_mmdd: str | None = None) -> list[dict]:
    """Called once a day (see main.py's periodic loop) -- fires the on/off
    transition ONLY on the exact calendar day it's due, not a continuous
    "enforce the schedule" check every time this runs. That's deliberate:
    it means a manual enable/disable in between a category's two scheduled
    dates just works and isn't fought by the scheduler until the next real
    transition -- same "manual action sticks until something explicit
    changes it" spirit as is_adult_manual/review_excluded_manual elsewhere
    in this file, just without needing a dedicated manual-override column
    here, since "not today" already means "leave it alone."""
    if today_mmdd is None:
        today_mmdd = _today_mmdd()
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT id, name, content_type, is_active, schedule_start_mmdd, schedule_end_mmdd FROM categories "
            "WHERE schedule_start_mmdd IS NOT NULL AND schedule_end_mmdd IS NOT NULL"
        ).fetchall()
        conn.close()
        results = []
        for row in rows:
            if today_mmdd == row["schedule_start_mmdd"] and not row["is_active"]:
                try:
                    set_category_active(row["id"], True)
                    results.append({"id": row["id"], "name": row["name"], "action": "enabled"})
                except ValueError as exc:
                    results.append({"id": row["id"], "name": row["name"], "action": "enable_failed", "error": str(exc)})
            elif today_mmdd == row["schedule_end_mmdd"] and row["is_active"]:
                try:
                    set_category_active(row["id"], False)
                    results.append({"id": row["id"], "name": row["name"], "action": "disabled"})
                except ValueError as exc:
                    results.append({"id": row["id"], "name": row["name"], "action": "disable_failed", "error": str(exc)})
        return results
    finally:
        conn.close()


def purge_excluded_from_categories() -> dict:
    """One-time-per-call retroactive fix: removes every review_excluded=1
    movie/series from every category it's still placed in. Needed on top of
    evaluate_smart_category's own review_excluded filter (which only stops
    FUTURE placement, see its docstring) because this bug already shipped
    once -- an install that ran import-time exclusion before this fix could
    have thousands of already-wrongly-placed rows sitting there, and
    nothing else would ever clean those up on its own."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            movie_ids = [r["movie_id"] for r in conn.execute("""
            SELECT DISTINCT p.movie_id FROM movie_category_placements p
            JOIN movies m ON m.id = p.movie_id WHERE m.review_excluded=1
        """).fetchall()]
            series_ids = [r["series_id"] for r in conn.execute("""
            SELECT DISTINCT p.series_id FROM series_category_placements p
            JOIN series s ON s.id = p.series_id WHERE s.review_excluded=1
        """).fetchall()]
            if movie_ids:
                conn.execute(
                    f"DELETE FROM movie_category_placements WHERE movie_id IN ({','.join('?' * len(movie_ids))})",
                    movie_ids,
                )
            if series_ids:
                conn.execute(
                    f"DELETE FROM series_category_placements WHERE series_id IN ({','.join('?' * len(series_ids))})",
                    series_ids,
                )
            _commit_with_retry(conn)
            conn.close()
            return {"movies_removed": len(movie_ids), "series_removed": len(series_ids)}
        finally:
            conn.close()


def get_movie_category_ids(movie_id: int) -> list[int]:
    """Which categories a movie is placed in -- used by xc_server's
    per-client category allowlist to decide whether a restricted client may
    reach a movie via a route (e.g. preview) that isn't already filtered by
    a specific category placement's export id."""
    conn = _connect()
    try:
        rows = conn.execute("SELECT category_id FROM movie_category_placements WHERE movie_id=?", (movie_id,)).fetchall()
        conn.close()
        return [r["category_id"] for r in rows]
    finally:
        conn.close()


def get_series_category_ids(series_id: int) -> list[int]:
    """Series equivalent of get_movie_category_ids — see there."""
    conn = _connect()
    try:
        rows = conn.execute("SELECT category_id FROM series_category_placements WHERE series_id=?", (series_id,)).fetchall()
        conn.close()
        return [r["category_id"] for r in rows]
    finally:
        conn.close()


# ── Movies ───────────────────────────────────────────────────────────────────

def upsert_movie(name: str, year: int | None = None, **fields) -> int:
    with _WRITE_LOCK:
        conn = _connect()
        try:

            def _insert(needs_review: int = 0) -> int:
                cols = ["name", "year", "needs_year_review", *fields.keys()]
                vals = [name, year, needs_review, *fields.values()]
                placeholders = ", ".join("?" for _ in cols)
                cur = conn.execute(
                    f"INSERT INTO movies ({', '.join(cols)}, created_at) VALUES ({placeholders}, ?)",
                    (*vals, _now()),
                )
                return cur.lastrowid

            def _update(movie_id: int) -> None:
                if fields:
                    sets = ", ".join(f"{k}=?" for k in fields)
                    conn.execute(f"UPDATE movies SET {sets}, updated_at=? WHERE id=?", (*fields.values(), _now(), movie_id))

            row = conn.execute("SELECT id FROM movies WHERE name = ? AND year IS ?", (name, year)).fetchone()
            if row:
                movie_id = row["id"]
                _update(movie_id)
            elif year is None:
                # No exact (name, NULL) row exists yet. Rather than blindly create a
                # fresh row that might just be an unlabeled duplicate of something
                # already in the pool, look for existing candidates by name alone.
                # Exactly one -> merge into it (almost certainly the same title,
                # just missing year metadata from this particular source). Two or
                # more -> can't tell which one it is, so create a new row but flag
                # it for a human to resolve rather than silently guessing wrong.
                candidates = conn.execute("SELECT id FROM movies WHERE name = ?", (name,)).fetchall()
                if len(candidates) == 1:
                    movie_id = candidates[0]["id"]
                    _update(movie_id)
                else:
                    movie_id = _insert(needs_review=1 if candidates else 0)
            else:
                movie_id = _insert()

            _commit_with_retry(conn)
            conn.close()
            return movie_id
        finally:
            conn.close()


def _movie_filter_clause(
    search: str | None, category_id: int | None, provider_id: int | None = None, archived: bool = False, no_tmdb: bool = False,
    in_library: str | None = None,
) -> tuple[str, list]:
    where = ["m.review_excluded = ?"]
    params: list = [1 if archived else 0]
    if search:
        # Also matches each source's own raw_name -- the provider's
        # unmodified original title, captured before parse_name_year and
        # Title & Metadata Rules ran (see vod_importer.import_provider_
        # catalog). Real user request 2026-07-31: a rule that strips e.g. a
        # "EN|" prefix means the original text no longer appears in m.name
        # at all, so searching for it would otherwise find nothing even
        # though the movie is right there.
        where.append("(m.name LIKE ? OR m.id IN (SELECT movie_id FROM movie_sources WHERE raw_name LIKE ?))")
        params.append(f"%{search}%")
        params.append(f"%{search}%")
    if category_id is not None:
        where.append("m.id IN (SELECT movie_id FROM movie_category_placements WHERE category_id=?)")
        params.append(category_id)
    if provider_id is not None:
        where.append("m.id IN (SELECT movie_id FROM movie_sources WHERE provider_id=?)")
        params.append(provider_id)
    if no_tmdb:
        where.append("m.tmdb_id IS NULL")
    in_lib = _in_library_clause("m", "movie", in_library)  # In Library filter
    if in_lib:
        where.append(in_lib)
    clause = f"WHERE {' AND '.join(where)}" if where else ""
    return clause, params


def list_movies(
    limit: int = 50, offset: int = 0, search: str | None = None, category_id: int | None = None,
    provider_id: int | None = None, archived: bool = False, no_tmdb: bool = False,
    in_library: str | None = None,
) -> list[dict]:
    conn = _connect()
    try:
        clause, params = _movie_filter_clause(search, category_id, provider_id, archived, no_tmdb, in_library)
        rows = conn.execute(
            f"SELECT m.* FROM movies m {clause} ORDER BY m.name LIMIT ? OFFSET ?",
            (*params, limit, offset),
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def count_movies(
    search: str | None = None, category_id: int | None = None, provider_id: int | None = None, archived: bool = False, no_tmdb: bool = False,
    in_library: str | None = None,
) -> int:
    conn = _connect()
    try:
        clause, params = _movie_filter_clause(search, category_id, provider_id, archived, no_tmdb, in_library)
        n = conn.execute(f"SELECT COUNT(*) c FROM movies m {clause}", params).fetchone()["c"]
        conn.close()
        return n
    finally:
        conn.close()


def list_all_movie_ids(
    search: str | None = None, category_id: int | None = None, provider_id: int | None = None, archived: bool = False, no_tmdb: bool = False,
    in_library: str | None = None,
) -> list[int]:
    conn = _connect()
    try:
        clause, params = _movie_filter_clause(search, category_id, provider_id, archived, no_tmdb, in_library)
        rows = conn.execute(f"SELECT m.id FROM movies m {clause}", params).fetchall()
        conn.close()
        return [r["id"] for r in rows]
    finally:
        conn.close()


def list_movie_sources_for_ids(movie_ids: list[int]) -> dict[int, list[dict]]:
    """Bulk equivalent of list_movie_sources — one query for a whole page of
    movies instead of one query per movie (that N+1 pattern is what froze the
    app once the pool had thousands of real rows)."""
    if not movie_ids:
        return {}
    conn = _connect()
    try:
        placeholders = ",".join("?" for _ in movie_ids)
        rows = conn.execute(f"""
        SELECT ms.*, p.name AS provider_name FROM movie_sources ms
        JOIN providers p ON p.id = ms.provider_id
        WHERE ms.movie_id IN ({placeholders})
        ORDER BY p.name
    """, movie_ids).fetchall()
        conn.close()
        grouped: dict[int, list[dict]] = {mid: [] for mid in movie_ids}
        for r in rows:
            grouped[r["movie_id"]].append(dict(r))
        return grouped
    finally:
        conn.close()


def list_movie_placements_for_ids(movie_ids: list[int]) -> dict[int, list[dict]]:
    if not movie_ids:
        return {}
    conn = _connect()
    try:
        placeholders = ",".join("?" for _ in movie_ids)
        rows = conn.execute(f"""
        SELECT mcp.*, c.name AS category_name FROM movie_category_placements mcp
        JOIN categories c ON c.id = mcp.category_id
        WHERE mcp.movie_id IN ({placeholders})
        ORDER BY mcp.id
    """, movie_ids).fetchall()
        conn.close()
        grouped: dict[int, list[dict]] = {mid: [] for mid in movie_ids}
        for r in rows:
            grouped[r["movie_id"]].append(dict(r))
        return grouped
    finally:
        conn.close()


def get_movie(movie_id: int) -> dict | None:
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM movies WHERE id=?", (movie_id,)).fetchone()
        conn.close()
        return dict(row) if row else None
    finally:
        conn.close()


def get_movie_by_name_year(name: str, year: int | None) -> dict | None:
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM movies WHERE name=? AND year IS ?", (name, year)).fetchone()
        conn.close()
        return dict(row) if row else None
    finally:
        conn.close()


_refresh_settings_cache: dict | None = None
_refresh_settings_cache_at = 0.0
_REFRESH_SETTINGS_CACHE_TTL = 30


def _refresh_settings() -> dict:
    """Cached read of config.get_refresh_settings() -- _is_stale() runs once
    per item during a bulk_enrich_all pass over the whole pool (hundreds of
    thousands of rows), so this can't be a raw config-file read per call."""
    global _refresh_settings_cache, _refresh_settings_cache_at
    now = time.time()
    if _refresh_settings_cache is None or (now - _refresh_settings_cache_at) >= _REFRESH_SETTINGS_CACHE_TTL:
        _refresh_settings_cache = get_refresh_settings()
        _refresh_settings_cache_at = now
    return _refresh_settings_cache


def get_enrichment_ttl_seconds() -> int:
    return _refresh_settings()["enrichment_ttl_seconds"]


def get_catalog_refresh_interval_seconds(provider_type: str) -> int:
    key = f"catalog_refresh_seconds_{provider_type}" if provider_type in ("xc", "plex", "emby", "jellyfin") else ("catalog_refresh_seconds_emby" if provider_type == "library" else "catalog_refresh_seconds_xc")
    return _refresh_settings()[key]


def get_tmdb_sync_interval_seconds() -> int | None:
    return _refresh_settings()["tmdb_sync_interval_seconds"]


def mark_provider_catalog_refreshed(provider_id: int) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE providers SET last_catalog_refresh_at=? WHERE id=?", (_now(), provider_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_provider_import_totals(provider_id: int, movie_total: int | None, series_total: int | None) -> None:
    """The provider's own raw reported catalog size for its most recent
    import pass -- movie_total/series_total are exactly len(streams)/
    len(series_list) from vod_importer.import_provider_catalog, before any
    dedup/matching logic runs. Real user request, 2026-07-30: the existing
    Movies/Series columns already show how much is actually IN the pool
    from this provider, but not what the provider itself claims to have --
    an admin has no quick way to spot "provider reports 50,000 movies, only
    45,000 ever made it into the pool" without digging through logs.
    None for either side that doesn't apply (e.g. Plex/Emby import provider
    counts separately and doesn't call this)."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                "UPDATE providers SET last_movie_provider_total=?, last_series_provider_total=? WHERE id=?",
                (movie_total, series_total, provider_id),
            )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


# A movie whose re-enrichment keeps coming back identical is re-checked less and
# less often: the interval doubles per unchanged check, up to 2**4 = 16x the
# configured TTL (16 days at the default 24h). Measured on a real catalog,
# ~91% of re-fetches of already-enriched XC movies returned nothing new, so a
# blind every-TTL refetch was mostly wasted provider/TMDB traffic. Any change
# resets the interval, and force-enrich always bypasses it.
ENRICHMENT_BACKOFF_MAX_STEPS = 4

# Fields a re-enrichment is compared on to decide "nothing new".
_ENRICH_COMPARE_FIELDS = (
    "name", "genre", "description", "cast_list", "director", "country", "poster_url",
    "duration_secs", "rating", "release_date", "tmdb_id", "content_rating",
)


def _is_stale(last_enriched_at, stable_count: int = 0) -> bool:
    if not last_enriched_at:
        return True
    steps = min(max(int(stable_count or 0), 0), ENRICHMENT_BACKOFF_MAX_STEPS)
    return (time.time() - float(last_enriched_at)) > get_enrichment_ttl_seconds() * (2 ** steps)


def _norm_enrich_value(value):
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _next_enrich_stable_count(row, fields: dict) -> int:
    """0 when any incoming (non-empty) value differs from what's stored,
    otherwise the stored count + 1. Values a provider didn't send (None/blank)
    never count as a change -- they aren't written over stored data either way."""
    for key in _ENRICH_COMPARE_FIELDS:
        new = _norm_enrich_value(fields.get(key))
        if new is not None and new != _norm_enrich_value(row[key]):
            return 0
    return int(row["enrich_stable_count"] or 0) + 1


def movie_needs_enrichment(movie_id: int) -> bool:
    movie = get_movie(movie_id)
    return bool(movie) and _is_stale(movie.get("last_enriched_at"), movie.get("enrich_stable_count"))


def filter_ids_needing_enrichment(kind: str, ids) -> list[int]:
    """The ids (kind is "movie" or "series") that movie_needs_enrichment / series_needs_enrichment say are due,
    checked one after another in the calling thread. bulk_enrich_all used to ask that question per title through
    its own asyncio.to_thread call: on a catalog of hundreds of thousands, where nearly every answer is "still
    fresh", those instant calls kept every worker of the shared thread pool busy and starved the API's own
    requests (vod_manager-051). One pass here costs one thread. An id whose check errors is kept, so it is
    looked at again by enrich_movie / enrich_series, which repeat the check anyway."""
    check = movie_needs_enrichment if kind == "movie" else series_needs_enrichment
    due = []
    for item_id in ids:
        try:
            if check(item_id):
                due.append(item_id)
        except Exception:
            due.append(item_id)
    return due


def _release_year_fields(row, fields: dict) -> None:
    """A held (needs_year_review=1) yearless movie takes its year from the TMDB
    release date, as series do from first_air_date; otherwise it stays held
    out of every category."""
    release_date = str(fields.get("release_date") or "")
    if row is None or not row["needs_year_review"] or row["year"] is not None:
        return
    if len(release_date) >= 4 and release_date[:4].isdigit():
        fields["year"] = int(release_date[:4])
        fields["needs_year_review"] = 0


def set_movie_enrichment(movie_id: int, **fields) -> None:
    """Persist detail-level fields fetched from a provider's get_vod_info, and
    stamp last_enriched_at so we don't re-fetch this movie again for
    ENRICHMENT_TTL_SECONDS — same throttling pattern Dispatcharr itself uses
    for provider detail lookups."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            row = conn.execute("SELECT * FROM movies WHERE id=?", (movie_id,)).fetchone()
            fields["last_enriched_at"] = _now()
            _release_year_fields(row, fields)
            if row is not None:
                fields["enrich_stable_count"] = _next_enrich_stable_count(row, fields)
            sets = ", ".join(f"{k}=?" for k in fields)
            conn.execute(f"UPDATE movies SET {sets} WHERE id=?", (*fields.values(), movie_id))
            _commit_with_retry(conn)
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()


def apply_movie_enrichment_batch(items: list[dict]) -> None:
    """Writes every movie from one bulk_enrich_all movie-phase chunk under a
    single connection/lock/commit, instead of vod_importer.enrich_movie's old
    per-movie set_movie_enrichment (+ conditional set_movie_source_bitrate)
    calls, which each independently acquired _WRITE_LOCK, opened a
    connection, and did a full fsync-backed commit -- the same
    per-item-lock-contention problem enrich_series_episodes_batch fixes for
    series, just at movie-count scale (bulk_enrich_all's movie concurrency
    is 8) instead of episode-count scale.

    One held connection + one _item_savepoint per movie (so one malformed
    item -- e.g. an unknown field name -- can't lose the rest of the chunk)
    + one _commit_with_retry at the end preserves the same per-movie upsert
    correctness while paying the lock-acquisition and fsync cost once per
    chunk instead of once per movie.

    `items` is a list of dicts: {"movie_id": int, "fields": dict (may be
    empty -- set_movie_enrichment's own **fields shape, e.g. genre/
    description/cast_list/director/country/tmdb_id/poster_url/duration_secs/
    rating/release_date/content_rating), "source_id": int | None (movie_sources
    row to stamp bitrate onto), "bitrate": int | None}."""
    if not items:
        return
    with _WRITE_LOCK:
        conn = _connect()
        try:
            for item in items:
                movie_id = item["movie_id"]
                try:
                    with _item_savepoint(conn):
                        fields = dict(item.get("fields") or {})
                        row = conn.execute("SELECT * FROM movies WHERE id=?", (movie_id,)).fetchone()
                        fields["last_enriched_at"] = _now()
                        _release_year_fields(row, fields)
                        if row is not None:
                            fields["enrich_stable_count"] = _next_enrich_stable_count(row, fields)
                        sets = ", ".join(f"{k}=?" for k in fields)
                        conn.execute(f"UPDATE movies SET {sets} WHERE id=?", (*fields.values(), movie_id))
                        source_id = item.get("source_id")
                        if source_id is not None and item.get("bitrate") is not None:
                            conn.execute(
                                "UPDATE movie_sources SET bitrate=? WHERE id=?",
                                (item["bitrate"], source_id),
                            )
                except Exception as exc:
                    logger.warning(
                        "[apply_movie_enrichment_batch] skipped movie_id=%s: %s", movie_id, exc,
                    )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def list_movie_sources(movie_id: int) -> list[dict]:
    conn = _connect()
    try:
        rows = conn.execute("""
        SELECT ms.*, p.name AS provider_name, p.is_active AS provider_is_active FROM movie_sources ms
        JOIN providers p ON p.id = ms.provider_id
        WHERE ms.movie_id = ?
        ORDER BY p.is_active DESC, p.name
    """, (movie_id,)).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def list_movie_placements(movie_id: int) -> list[dict]:
    conn = _connect()
    try:
        rows = conn.execute("""
        SELECT mcp.*, c.name AS category_name FROM movie_category_placements mcp
        JOIN categories c ON c.id = mcp.category_id
        WHERE mcp.movie_id = ?
        ORDER BY mcp.id
    """, (movie_id,)).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def add_movie_source(
    movie_id: int, provider_id: int, provider_stream_id: str,
    container_extension: str = "mp4", provider_category_name: str | None = None,
    file_size_bytes: int | None = None, local_file_path: str | None = None,
) -> None:
    """file_size_bytes/local_file_path are optional and only ever passed by
    download-backfill (see dispatcharr_dvr_importer._apply_download_backfill)
    -- every other caller registers a plain provider-streamed source and
    leaves both null, unchanged from this function's original behavior."""
    conn = _connect()
    try:
        conn.execute(
            """INSERT INTO movie_sources (movie_id, provider_id, provider_stream_id, container_extension, provider_category_name, file_size_bytes, local_file_path, added_at, last_seen_at)
           VALUES (?,?,?,?,?,?,?,?,?)
           ON CONFLICT(provider_id, provider_stream_id) DO UPDATE SET
               movie_id=excluded.movie_id, last_seen_at=excluded.last_seen_at, provider_category_name=excluded.provider_category_name,
               file_size_bytes=COALESCE(excluded.file_size_bytes, movie_sources.file_size_bytes),
               local_file_path=COALESCE(excluded.local_file_path, movie_sources.local_file_path)""",
            (movie_id, provider_id, provider_stream_id, container_extension, provider_category_name,
             file_size_bytes, local_file_path, _now(), _now()),
        )
        _commit_with_retry(conn)
        conn.close()
    finally:
        conn.close()


def set_movie_source_file_size_bytes(source_id: int, file_size_bytes: int) -> None:
    """Pointer-mode backfill's virtual byte accounting -- a regular
    provider's movie_sources row never gets file_size_bytes populated at
    import time (only DVR-recorded sources do), so this fills it in from a
    one-time Content-Length probe once the pool item is backfilled into
    someone's category, without touching local_file_path -- it stays a
    pointer (virtual), not a local copy (actual)."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE movie_sources SET file_size_bytes=? WHERE id=?", (file_size_bytes, source_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_episode_source_file_size_bytes(source_id: int, file_size_bytes: int) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE episode_sources SET file_size_bytes=? WHERE id=?", (file_size_bytes, source_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_movie_source_bitrate(source_id: int, bitrate: int | None) -> None:
    """Bitrate lives on the SOURCE row, not movies -- unlike genre/cast/etc,
    it's a property of a specific provider's specific stream for this title,
    not the title itself (two providers' copies of the same movie can be
    encoded at very different bitrates)."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE movie_sources SET bitrate=? WHERE id=?", (bitrate, source_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_episode_source_bitrate(source_id: int, bitrate: int | None) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE episode_sources SET bitrate=? WHERE id=?", (bitrate, source_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def delete_movie(movie_id: int) -> None:
    """Hard delete -- only for genuine orphans (zero sources). A movie with
    an active source still exists at that provider, so the next catalog
    sync just re-imports it fresh (matched by name+year, since the deleted
    row's id is gone) -- a real bug reported live: deleting something a
    provider still serves doesn't actually stick, and worse, the fresh row
    starts with none of the old row's state (archived, categories, manual
    edits all gone, since it's not an UPDATE onto the old row, it's a brand
    new INSERT). Archive is the durable way to hide something that's still
    provider-backed; only a truly sourceless item is safe to hard-delete.
    movie_sources/movie_category_placements cascade via FK."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            source_count = conn.execute("SELECT COUNT(*) c FROM movie_sources WHERE movie_id=?", (movie_id,)).fetchone()["c"]
            if source_count > 0:
                conn.close()
                raise ValueError(
                    f"Can't delete a movie with {source_count} active source(s) -- the next catalog sync would just "
                    "re-import it fresh, with none of its archived/category state carried over. Archive it instead; "
                    "only sourceless orphans (see Orphan Checker) can be deleted."
                )
            conn.execute("DELETE FROM movies WHERE id=?", (movie_id,))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_movie_adult(movie_id: int, is_adult: bool) -> None:
    """Manual override — also stamps is_adult_manual so future auto-detection
    passes (see resync_adult_flags) never silently revert this."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                "UPDATE movies SET is_adult=?, is_adult_manual=1, updated_at=? WHERE id=?",
                (int(is_adult), _now(), movie_id),
            )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def delete_movie_source(movie_id: int, source_id: int) -> None:
    """Admin hard delete -- unlike remove_movie_library_owner, this isn't
    reference-counted against portal owners (an admin deleting a source
    removes it outright, cascading movie_source_owners via ON DELETE
    CASCADE regardless of how many people had it in their Library). Also
    now deletes the underlying file from disk, if any -- nothing did that
    before this (real gap found live 2026-07-28: DVR recording files were
    never cleaned up on delete, admin or portal, silently growing disk
    usage forever). Skipped if another source row still points at the
    exact same path, same defensive check as remove_movie_library_owner."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            row = conn.execute("SELECT local_file_path FROM movie_sources WHERE id=? AND movie_id=?", (source_id, movie_id)).fetchone()
            file_path = None
            if row and row["local_file_path"]:
                other_ref = conn.execute(
                    """SELECT 1 FROM movie_sources WHERE local_file_path=? AND id!=?
                   UNION SELECT 1 FROM episode_sources WHERE local_file_path=? LIMIT 1""",
                    (row["local_file_path"], source_id, row["local_file_path"]),
                ).fetchone()
                if not other_ref:
                    file_path = row["local_file_path"]
            conn.execute("DELETE FROM movie_sources WHERE id=? AND movie_id=?", (source_id, movie_id))
            _purge_if_sourceless_movie(conn, movie_id)
            _commit_with_retry(conn)
            conn.close()
            _delete_file_if_present(file_path)
        finally:
            conn.close()


def move_movie_source(source_id: int, movie_id: int, target_movie_id: int) -> None:
    """Re-points one mismatched source at the movie it actually belongs to,
    instead of deleting and losing it -- for when a provider's own listing
    (typo, wrong year, a title collision) got matched to the wrong movie on
    import. Keeps the source's own history (priority, raw_name,
    consecutive_failures) intact; only movie_id changes. The
    (provider_id, provider_stream_id) UNIQUE constraint doesn't involve
    movie_id, so this can't collide. If that was the old movie's last
    source, it gets purged same as a plain delete would."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            if not conn.execute("SELECT 1 FROM movies WHERE id=?", (target_movie_id,)).fetchone():
                conn.close()
                raise ValueError(f"target movie {target_movie_id} not found")
            conn.execute("UPDATE movie_sources SET movie_id=? WHERE id=? AND movie_id=?", (target_movie_id, source_id, movie_id))
            _purge_if_sourceless_movie(conn, movie_id)
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def list_movie_placements_for_category(category_id: int) -> list[dict]:
    """Every movie currently placed in this category -- used by
    vod_list_sync's mirror-mode sync to know what to remove (anything
    placed here that a fresh fetch no longer matched)."""
    conn = _connect()
    try:
        rows = conn.execute("SELECT movie_id FROM movie_category_placements WHERE category_id=?", (category_id,)).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def remove_movie_from_category(movie_id: int, category_id: int) -> None:
    remove_items_from_category("movie", [movie_id], category_id)


def _excluded_ids(conn, content_type: str, category_id: int, ids: list[int]) -> set[int]:
    out: set[int] = set()
    for chunk in _chunked(ids):
        placeholders = ",".join("?" for _ in chunk)
        out.update(r["item_id"] for r in conn.execute(
            f"SELECT item_id FROM category_exclusions WHERE category_id=? AND content_type=? AND item_id IN ({placeholders})",
            (category_id, content_type, *chunk),
        ).fetchall())
    return out


def remove_items_from_category(content_type: str, item_ids: list[int], category_id: int) -> int:
    """Takes movies/series out of one category (they stay in the pool) and records
    that they were removed on purpose, so a smart rule or list sync won't put them
    straight back. Placing one by hand again lifts the exclusion. Returns how many
    were actually placed there."""
    if content_type not in ("movie", "series"):
        raise ValueError("content_type must be 'movie' or 'series'")
    table, col = ("movie_category_placements", "movie_id") if content_type == "movie" else ("series_category_placements", "series_id")
    removed = 0
    with _WRITE_LOCK:
        conn = _connect()
        try:
            for chunk in _chunked(list(item_ids)):
                placeholders = ",".join("?" for _ in chunk)
                removed += conn.execute(
                    f"DELETE FROM {table} WHERE category_id=? AND {col} IN ({placeholders})", (category_id, *chunk)).rowcount
                conn.executemany(
                    "INSERT OR IGNORE INTO category_exclusions (category_id, content_type, item_id, created_at) VALUES (?,?,?,?)",
                    [(category_id, content_type, i, _now()) for i in chunk],
                )
            _commit_with_retry(conn)
            return removed
        finally:
            conn.close()


def clear_category_exclusions(category_id: int, content_type: str | None = None, item_ids: list[int] | None = None) -> int:
    """Lets removed items be placed by rules again (all of a category's, or just these ids)."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            if item_ids is None:
                sql, params = "DELETE FROM category_exclusions WHERE category_id=?", [category_id]
                if content_type:
                    sql += " AND content_type=?"
                    params.append(content_type)
                n = conn.execute(sql, params).rowcount
            else:
                n = 0
                for chunk in _chunked(list(item_ids)):
                    placeholders = ",".join("?" for _ in chunk)
                    n += conn.execute(
                        f"DELETE FROM category_exclusions WHERE category_id=? AND content_type=? AND item_id IN ({placeholders})",
                        (category_id, content_type, *chunk),
                    ).rowcount
            _commit_with_retry(conn)
            return n
        finally:
            conn.close()


def count_category_exclusions(category_id: int) -> dict:
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT content_type, COUNT(*) c FROM category_exclusions WHERE category_id=? GROUP BY content_type", (category_id,)).fetchall()
        return {r["content_type"]: r["c"] for r in rows}
    finally:
        conn.close()


def remove_movie_from_all_categories(movie_id: int) -> None:
    """Called the moment a movie becomes review_excluded=1 (see
    bulk_import_movies) -- removing it from every category it's currently
    placed in is what actually makes "archived" mean "not visible to
    Dispatcharr", since evaluate_smart_category's own review_excluded
    filter only stops FUTURE placement, it never un-places an existing
    match on its own."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("DELETE FROM movie_category_placements WHERE movie_id=?", (movie_id,))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def place_movie_in_category(movie_id: int, category_id: int) -> int:
    clear_category_exclusions(category_id, "movie", [movie_id])
    return _place_movie_in_category(movie_id, category_id)


def _place_movie_in_category(movie_id: int, category_id: int) -> int:
    """Assign a movie to a category, returning the export_stream_id to use in the XC feed.

    The first placement for a given movie uses the clean name; subsequent
    placements (for the same movie in additional categories) get an
    invisible zero-width-space marker appended so Dispatcharr's same-account
    (name, year) dedup treats each as a distinct catalog entry.
    """
    with _WRITE_LOCK:
        conn = _connect()
        try:
            flagged = conn.execute("SELECT needs_year_review, review_excluded FROM movies WHERE id=?", (movie_id,)).fetchone()
            if flagged and flagged["needs_year_review"]:
                conn.close()
                raise ValueError(f"movie {movie_id} needs year review before it can be placed in a category")
            if flagged and flagged["review_excluded"]:
                # Archiving a movie doesn't hide it directly -- it only removes it
                # from listings and strips its existing category placements at the
                # moment it's set (see evaluate_smart_category's docstring). Actual
                # visibility is governed entirely by category placement, so placing
                # an archived row here would silently re-surface it in listings
                # while it still reads as archived everywhere else, with no
                # review_excluded flag change to explain why. evaluate_smart_category
                # and bulk_place_movies_in_category already exclude archived rows
                # from their candidate pool before ever getting here -- this closes
                # the same gap for this function's other callers (the single-item
                # placement endpoint, DVR backfill call sites).
                conn.close()
                raise ValueError(f"movie {movie_id} is archived and cannot be placed in a category")
            existing = conn.execute(
                "SELECT export_stream_id FROM movie_category_placements WHERE movie_id=? AND category_id=?",
                (movie_id, category_id),
            ).fetchone()
            if existing:
                conn.close()
                return existing["export_stream_id"]

            placement_count = conn.execute(
                "SELECT COUNT(*) c FROM movie_category_placements WHERE movie_id=?", (movie_id,)
            ).fetchone()["c"]
            name_suffix = _ZW_MARKER * placement_count  # 0 suffixes for the 1st placement, 1 for the 2nd, ...

            # BEGIN IMMEDIATE around the read-then-insert: without it, two concurrent
            # placements (e.g. a scheduled refresh auto-placing while a user runs
            # "Place all filtered") can both read the same MAX(export_stream_id) and
            # try to insert the same value -- caught by the UNIQUE constraint, but as
            # an unhandled IntegrityError rather than being serialized cleanly. This
            # forces the write lock before the read, so the second caller blocks
            # (and retries via _commit_with_retry) instead of racing.
            conn.isolation_level = None
            conn.execute("BEGIN IMMEDIATE")
            try:
                export_stream_id = _EXPORT_STREAM_ID_BASE + _next_placement_seq(conn)
                conn.execute(
                    "INSERT INTO movie_category_placements (movie_id, category_id, export_stream_id, name_suffix) VALUES (?,?,?,?)",
                    (movie_id, category_id, export_stream_id, name_suffix),
                )
                _commit_with_retry(conn)
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
            return export_stream_id
        finally:
            conn.close()


def _next_placement_seq(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT COALESCE(MAX(export_stream_id), ?) m FROM movie_category_placements", (_EXPORT_STREAM_ID_BASE - 1,)).fetchone()
    return row["m"] - _EXPORT_STREAM_ID_BASE + 1


def _chunked(ids: list[int], size: int = 900) -> list[list[int]]:
    """Split an id list into SQLite-safe IN(...) chunks. 900 stays well under
    even the historically low SQLITE_MAX_VARIABLE_NUMBER default of 999 seen
    on some builds (this build's is 32766, but the smart-category catch-all
    path can match tens of thousands of rows in one call -- see
    bulk_place_movies_in_category -- so a fixed safe chunk size beats
    querying the runtime limit)."""
    return [ids[i:i + size] for i in range(0, len(ids), size)]


def bulk_place_movies_in_category(movie_ids: list[int], category_id: int, respect_exclusions: bool = False) -> int:
    """Batch equivalent of place_movie_in_category — one connection/transaction
    for the whole list instead of one round-trip per movie. Needed because
    smart-category evaluation (e.g. a catch-all rule matching the entire
    pool) can place tens of thousands of rows at once; the one-at-a-time
    version times out at that scale. Returns the count newly placed
    (already-placed movies are skipped, same semantics as the single version).

    IN (...) clauses are chunked (see _chunked) rather than binding the
    whole id list as one statement -- a catalog-wide catch-all category can
    match tens of thousands of movies, which exceeds SQLite's bound-parameter
    limit (32766 on this build; historically as low as 999 on some) in a
    single query.

    Holds _WRITE_LOCK for the whole call (found live 2026-09-15): this used
    to open its own unlocked connection, so the periodic smart-category
    resweep (main.py's catalog refresher calls this via evaluate_smart_category
    on every provider refresh) could executemany/commit here at the exact
    same moment a concurrent enrich write (add_episode, apply_movie_enrichment_batch,
    etc. -- all already _WRITE_LOCK'd against each other) was mid-transaction,
    which is real cross-connection SQLite contention the 30s busy_timeout
    doesn't reliably absorb under full-catalog bulk enrichment load -- it
    surfaced as 'database is locked' 500s on the plain single-item /enrich/
    endpoint, and as silently-dropped episode/movie writes in the batch
    writer's per-item error handling."""
    if not movie_ids:
        return 0
    with _WRITE_LOCK:
        conn = _connect()
        try:
            already: set[int] = set()
            for chunk in _chunked(movie_ids):
                placeholders = ",".join("?" for _ in chunk)
                already.update(r["movie_id"] for r in conn.execute(
                    f"SELECT movie_id FROM movie_category_placements WHERE category_id=? AND movie_id IN ({placeholders})",
                    (category_id, *chunk),
                ).fetchall())
            flagged: set[int] = set()
            for chunk in _chunked(movie_ids):
                placeholders = ",".join("?" for _ in chunk)
                flagged.update(r["id"] for r in conn.execute(
                    f"SELECT id FROM movies WHERE needs_year_review=1 AND id IN ({placeholders})", chunk,
                ).fetchall())
            if flagged:
                logger.info("[vod_db] skipping %d movie(s) still needing year review for category=%s", len(flagged), category_id)
            if respect_exclusions:
                already |= _excluded_ids(conn, "movie", category_id, movie_ids)
            to_place = [mid for mid in movie_ids if mid not in already and mid not in flagged]
            # A row can be merged away/deleted between the caller's evaluation and this
            # call (merges also hold _WRITE_LOCK, so none can slip in from here on); an
            # insert for a vanished id raised FOREIGN KEY failed and left this connection's
            # write transaction open (vod_manager-p7h).
            existing: set[int] = set()
            for chunk in _chunked(to_place):
                placeholders = ",".join("?" for _ in chunk)
                existing.update(r["id"] for r in conn.execute(
                    f"SELECT id FROM movies WHERE id IN ({placeholders})", chunk,
                ).fetchall())
            to_place = [mid for mid in to_place if mid in existing]
            if not to_place:
                conn.close()
                return 0

            counts: dict[int, int] = {}
            for chunk in _chunked(to_place):
                placeholders = ",".join("?" for _ in chunk)
                for r in conn.execute(
                    f"SELECT movie_id, COUNT(*) c FROM movie_category_placements WHERE movie_id IN ({placeholders}) GROUP BY movie_id",
                    chunk,
                ).fetchall():
                    counts[r["movie_id"]] = r["c"]

            next_seq = _next_placement_seq(conn)
            rows = []
            for mid in to_place:
                name_suffix = _ZW_MARKER * counts.get(mid, 0)
                rows.append((mid, category_id, _EXPORT_STREAM_ID_BASE + next_seq, name_suffix))
                next_seq += 1

            conn.executemany(
                "INSERT INTO movie_category_placements (movie_id, category_id, export_stream_id, name_suffix) VALUES (?,?,?,?)",
                rows,
            )
            _commit_with_retry(conn)
            conn.close()
            return len(rows)
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()


def _best_source_cte() -> str:
    """Was a module-level constant string -- turned into a function so the
    ORDER BY reflects config.get_stream_priority_mode() at query time, not
    whatever it was when this module first loaded."""
    lang_clause, _ = _enabled_languages_clause("ms.language")
    return f"""
    WITH best_source AS (
        SELECT ms.*, ROW_NUMBER() OVER (
            PARTITION BY movie_id ORDER BY {_source_order_by('ms', 'pr')}
        ) AS rn
        FROM movie_sources ms
        JOIN providers pr ON pr.id = ms.provider_id
        WHERE pr.is_active = 1 AND {lang_clause}
    )
"""


def get_movie_export_rows() -> list[dict]:
    """One row per (movie, category placement) for the XC get_vod_streams export.

    Where a movie has sources from multiple providers, the highest-priority
    provider's source is used (recency as tiebreak) — see
    list_movie_sources_for_streaming for the full failover-ordered list.
    """
    conn = _connect()
    try:
        _, lang_params = _enabled_languages_clause("ms.language")
        rows = conn.execute(_best_source_cte() + """
        SELECT
            m.id AS movie_id, m.name AS name, m.year AS year, m.genre AS genre,
            m.description AS description, m.duration_secs AS duration_secs, m.poster_url AS poster_url,
            m.cast_list AS cast_list, m.director AS director, m.country AS country,
            m.rating AS rating, m.release_date AS release_date, m.is_adult AS is_adult,
            m.tmdb_id AS tmdb_id, m.imdb_id AS imdb_id, m.trailer_key AS trailer_key,
            p.export_stream_id AS export_stream_id, p.name_suffix AS name_suffix,
            c.id AS category_id, c.name AS category_name,
            ms.provider_id AS provider_id, ms.provider_stream_id AS provider_stream_id,
            ms.container_extension AS container_extension, ms.bitrate AS bitrate
        FROM movie_category_placements p
        JOIN movies m ON m.id = p.movie_id
        JOIN categories c ON c.id = p.category_id AND c.is_active = 1
        JOIN best_source ms ON ms.movie_id = m.id AND ms.rn = 1
        WHERE m.stream_blocked=0
        ORDER BY m.name
    """, lang_params).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_probe_source(kind: str, source_id: int) -> dict | None:
    """One source row (movie or episode) for the quality probe, plus its cached probe result."""
    movie = kind == "movie"
    src = (get_movie_source_for_streaming if movie else get_episode_source_for_streaming)(source_id)
    return _probe_row("movie_sources" if movie else "episode_sources", source_id, src) if src else None


def get_language_probe_source(kind: str, source_id: int) -> dict | None:
    """One active source for a language probe, without playback-language gating.

    Language auditing must be able to inspect a source that is already outside
    the enabled playback set; otherwise the audit could never find a slipped
    non-wanted source. This does not make the source playable or exported.
    """
    table = "movie_sources" if kind == "movie" else "episode_sources"
    parent = "movies" if kind == "movie" else "episodes"
    parent_id = "movie_id" if kind == "movie" else "episode_id"
    conn = _connect()
    try:
        row = conn.execute(f"""
            SELECT src.id AS source_id, src.provider_id, src.provider_stream_id,
                   src.container_extension, src.plex_rating_key, src.local_file_path,
                   src.file_size_bytes, src.language, src.language_probe_languages,
                   src.language_probe_status, src.language_probe_error,
                   src.language_probe_method, src.language_probe_confidence,
                   src.language_probed_at, src.language_probe_decision,
                   src.language_probe_decided_at,
                   p.name AS provider_name, p.provider_type,
                   parent.id AS parent_id, parent.name AS parent_name
            FROM {table} src
            JOIN providers p ON p.id = src.provider_id
            JOIN {parent} parent ON parent.id = src.{parent_id}
            WHERE src.id=? AND p.is_active=1
        """, (source_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def _probe_row(table: str, source_id: int, src: dict) -> dict:
    conn = _connect()
    try:
        row = conn.execute(
            f"""SELECT file_size_bytes, probe_width, probe_height, probe_codec, probed_at,
                       language_probe_languages, language_probe_status, language_probe_error,
                       language_probe_method, language_probe_confidence, language_probed_at
                FROM {table} WHERE id = ?""", (source_id,)).fetchone()
    finally:
        conn.close()
    return {**src, **(dict(row) if row else {})}


def list_series_probe_targets(series_id: int, season: int | None = None) -> list[dict]:
    """One source per episode of a series (or one season), the one a download or playback would use first,
    with whether it has been checked. Episodes in order."""
    conn = _connect()
    try:
        q = "SELECT id FROM episodes WHERE series_id = ?" + (" AND season_number = ?" if season is not None else "") + \
            " ORDER BY season_number, episode_number"
        eps = [r["id"] for r in conn.execute(q, (series_id, season) if season is not None else (series_id,)).fetchall()]
    finally:
        conn.close()
    out = []
    for eid in eps:
        srcs = list_episode_sources_for_streaming(eid)
        if not srcs:
            continue
        top = srcs[0]
        conn = _connect()
        try:
            row = conn.execute("SELECT probed_at FROM episode_sources WHERE id = ?", (top["source_id"],)).fetchone()
        finally:
            conn.close()
        out.append({"episode_id": eid, "source_id": top["source_id"], "provider_id": top["provider_id"],
                    "probed_at": row["probed_at"] if row else None})
    return out


def set_source_probe(kind: str, source_id: int, size: int | None, width: int | None, height: int | None, codec: str | None) -> None:
    """Keeps a measured result. A size we couldn't measure never wipes one we already had, and a read that found
    no video is not stamped as checked (the size is kept; it can be tried again)."""
    table = "movie_sources" if kind == "movie" else "episode_sources"
    conn = _connect()
    try:
        conn.execute(
            f"UPDATE {table} SET file_size_bytes = COALESCE(?, file_size_bytes), probe_width = ?, probe_height = ?, "
            f"probe_codec = ?, probed_at = ? WHERE id = ?",
            (size, width, height, codec,
             datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds") if height else None, source_id))
        conn.commit()
    finally:
        conn.close()


def set_source_language_probe(kind: str, source_id: int, languages: list[str] | None,
                              status: str, method: str, confidence: str | None = None,
                              error: str | None = None) -> None:
    """Store one lightweight language-check result without changing source.language.

    A failed/unknown check is still stamped so trickle runs do not repeatedly
    hit the same provider forever. ``languages`` is JSON for stable display and
    future multi-audio tracks; the explicit status distinguishes unknown from a
    confidently observed language.
    """
    table = "movie_sources" if kind == "movie" else "episode_sources"
    conn = _connect()
    try:
        conn.execute(
            f"""UPDATE {table}
                SET language_probe_decision=CASE WHEN language_probe_method='{INHERITED_LANGUAGE_METHOD}'
                        THEN NULL ELSE language_probe_decision END,
                    language_probe_languages=?, language_probe_status=?,
                    language_probe_error=?, language_probe_method=?,
                    language_probe_confidence=?, language_probed_at=?
                WHERE id=?""",
            (json.dumps(sorted(set(languages or []))), status, error, method,
             confidence, datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"), source_id),
        )
        _commit_with_retry(conn)
    finally:
        conn.close()


# KNM: 2026-11-05 - provider labels use country-style codes (KR, JP, CZ) and ffprobe
# yields ISO 639 codes (KO, JA, CS); compare through one alias map so the same
# language is never treated as a mismatch or wrongly archived.
_LANGUAGE_ALIASES = {
    "KR": "KO", "JP": "JA", "CN": "ZH", "DK": "DA", "SE": "SV", "GR": "EL", "GRE": "EL",
    "CZ": "CS", "CZE": "CS", "UA": "UK", "UKR": "UK", "IL": "HE", "HEB": "HE", "IND": "ID",
    "FIL": "TL", "TGL": "TL", "PER": "FA", "RUM": "RO", "FRE": "FR", "HUN": "HU", "VIE": "VI",
    "NOB": "NO", "KAN": "KN", "CAT": "CA", "PAN": "PA", "ALB": "SQ", "BR": "PT", "MUL": "MULTI",
}


def canonical_language(code: str | None) -> str | None:
    if not code:
        return None
    code = str(code).strip().upper()
    return _LANGUAGE_ALIASES.get(code, code)


def languages_match(label: str | None, observed) -> bool:
    """True when the label's language is among the observed tags (alias-aware)."""
    target = canonical_language(label)
    return bool(target) and target in {canonical_language(o) for o in observed or []}


def _enabled_spelling(code: str | None, enabled) -> str | None:
    """The enabled-list spelling of an alias (KO -> KR when KR is enabled), else code."""
    target = canonical_language(code)
    for e in enabled:
        if canonical_language(e) == target:
            return e
    return code


INHERITED_LANGUAGE_METHOD = "inherited_first_episode"


def choose_wanted_language(observed) -> str | None:
    """The wanted language to record for these audio tags: the primary one if
    present, otherwise the first other wanted language, otherwise None."""
    usable = [tag for tag in observed or [] if tag and tag != "UNKNOWN"]
    enabled = list(get_enabled_languages())
    primary = get_primary_language()
    for code in [primary, *[e for e in enabled if e != primary]]:
        if code in enabled and languages_match(code, usable):
            return _enabled_spelling(code, enabled)
    return None


def _audio_supports_label(label, tags) -> bool:
    """True when the audio tags contain the label's language, or say "multiple
    languages" (MULTI) without naming them, which cannot contradict the label."""
    return languages_match(label, tags) or any(canonical_language(tag) == "MULTI" for tag in tags or [])


def auto_approve_multi_audio(kind: str, source_id: int, observed) -> bool:
    """Approve a source whose audio is tagged MULTI when its label is already a
    wanted language: the file claims several tracks without naming them, so
    nothing contradicts the label and there is nothing for a person to decide."""
    table = "movie_sources" if kind == "movie" else "episode_sources"
    usable = [tag for tag in observed or [] if tag and tag != "UNKNOWN"]
    if not any(canonical_language(tag) == "MULTI" for tag in usable):
        return False
    now = _now()
    with _WRITE_LOCK:
        conn = _connect()
        try:
            row = conn.execute(f"SELECT language FROM {table} WHERE id=?", (source_id,)).fetchone()
            if not row or not any(languages_match(row["language"], [w]) for w in get_enabled_languages()):
                return False
            conn.execute(
                f"""UPDATE {table}
                    SET language_probe_status='auto_approved', language_probe_decision='approved',
                        language_probe_decided_at=?, language_probe_method='auto_approved_multi_audio',
                        language_probe_error=NULL, language_probe_failures=0,
                        language_probe_last_failed_at=NULL, language_probe_quarantined_at=NULL
                    WHERE id=?""",
                (now, source_id))
            _commit_with_retry(conn)
            return True
        finally:
            conn.close()


def auto_apply_wanted_language(kind: str, source_id: int, observed) -> str | None:
    """Record a wanted language found in the audio when the source is labelled
    otherwise, exactly as a person approving the mismatch would. Returns the
    language recorded, or None when nothing was applied."""
    language = choose_wanted_language(observed)
    if not language:
        return None
    try:
        result = decide_language_mismatch(kind, source_id, "approved", language)
    except ValueError:
        return None
    return language if result.get("applied") else None


def plan_episode_language_check(source_id: int) -> int | None:
    """Which episode source the audit should open in place of ``source_id``.

    A "feed" is one show from one provider under one provider category (or one
    configured language when there is no category). Once an episode of the feed
    has been checked and its language approved, every waiting episode of the
    feed is given the same wanted language and approved without being opened,
    and None is returned for them. Anything other than a confirmed wanted
    language leaves checking as it was: the earliest waiting episode is checked
    first, and the rest follow once it is settled.
    """
    conn = _connect()
    try:
        feed = [dict(row) for row in conn.execute("""
            SELECT es.id, es.language, es.language_probe_languages AS tags,
                   es.language_probe_method AS method, es.language_probed_at AS probed_at,
                   es.language_probe_decision AS decision,
                   es.language_probe_quarantined_at AS quarantined_at,
                   COALESCE(es.language_probe_failures, 0) AS failures
            FROM episode_sources target
            JOIN episodes te ON te.id=target.episode_id
            JOIN episodes e ON e.series_id=te.series_id
            JOIN episode_sources es ON es.episode_id=e.id AND es.provider_id=target.provider_id
                 AND es.provider_category_name IS target.provider_category_name
                 AND (target.provider_category_name IS NOT NULL OR es.language IS target.language)
            WHERE target.id=?
            ORDER BY COALESCE(e.season_number, 0)=0, e.season_number, e.episode_number, es.id
        """, (source_id,)).fetchall()]
    finally:
        conn.close()
    target = next((row for row in feed if row["id"] == source_id), None)
    if not target:
        return source_id

    def usable(row):
        try:
            return [tag for tag in json.loads(row["tags"] or "[]") if tag != "UNKNOWN"]
        except (TypeError, ValueError):
            return []

    checked = [row for row in feed if row["probed_at"] and row["method"] != INHERITED_LANGUAGE_METHOD]
    waiting = [row for row in feed
               if not row["probed_at"] and row["decision"] is None and not row["quarantined_at"]]
    if not checked:
        if not any(languages_match(target["language"], [wanted]) for wanted in get_enabled_languages()):
            return source_id
        first = next((row for row in waiting if not row["failures"]), None)
        return first["id"] if first else source_id
    anchor = checked[0]
    language = anchor["language"]
    wanted_now = any(languages_match(language, [wanted]) for wanted in get_enabled_languages())
    if anchor["decision"] != "approved" or not wanted_now or not _audio_supports_label(language, usable(anchor)):
        return source_id
    for row in checked:
        tags = usable(row)
        if row["decision"] == "rejected" or (tags and not _audio_supports_label(language, tags)):
            return source_id
    settled = bool(target["probed_at"]) or any(row["id"] == source_id for row in waiting)
    if not waiting:
        return None if settled else source_id
    now = _now()
    stamped = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.executemany(
                """UPDATE episode_sources
                   SET language=?, language_probe_languages=?, language_probe_status='auto_approved',
                       language_probe_decision='approved', language_probe_decided_at=?,
                       language_probe_method=?, language_probe_confidence='inherited',
                       language_probed_at=?, language_probe_error=NULL
                   WHERE id=? AND language_probed_at IS NULL AND language_probe_decision IS NULL""",
                [(language, anchor["tags"], now, INHERITED_LANGUAGE_METHOD, stamped, row["id"]) for row in waiting])
            _commit_with_retry(conn)
        finally:
            conn.close()
    return None if settled else source_id


def auto_approve_language_probe_source(kind: str, source_id: int, languages: list[str]) -> None:
    """Close a probe when the configured language is present in the tracks."""
    table = "movie_sources" if kind == "movie" else "episode_sources"
    now = _now()
    with _WRITE_LOCK:
        conn = _connect()
        try:
            row = conn.execute(f"SELECT language FROM {table} WHERE id=?", (source_id,)).fetchone()
            if not row or not languages_match(row["language"], languages):
                return
            conn.execute(
                f"""UPDATE {table}
                    SET language_probe_status='auto_approved', language_probe_decision='approved',
                        language_probe_decided_at=?, language_probe_method='auto_approved_configured_present',
                        language_probe_error=NULL, language_probe_failures=0,
                        language_probe_last_failed_at=NULL, language_probe_quarantined_at=NULL
                    WHERE id=?""",
                (now, source_id),
            )
            _commit_with_retry(conn)
        finally:
            conn.close()


def auto_approve_existing_language_matches() -> int:
    """Retroactively close observed rows whose configured language is present."""
    changed = 0
    with _WRITE_LOCK:
        conn = _connect()
        try:
            now = _now()
            for table in ("movie_sources", "episode_sources"):
                rows = conn.execute(
                    f"""SELECT id, language, language_probe_languages FROM {table}
                        WHERE language_probe_status='observed' AND language_probe_decision IS NULL
                          AND language IS NOT NULL AND language_probe_languages IS NOT NULL"""
                ).fetchall()
                for row in rows:
                    try:
                        languages = set(json.loads(row["language_probe_languages"] or "[]"))
                    except (TypeError, ValueError):
                        languages = set()
                    if not languages_match(row["language"], languages):
                        continue
                    conn.execute(
                        f"""UPDATE {table}
                            SET language_probe_status='auto_approved', language_probe_decision='approved',
                                language_probe_decided_at=?, language_probe_method='auto_approved_configured_present'
                            WHERE id=?""",
                        (now, row["id"]),
                    )
                    changed += 1
            if changed:
                _commit_with_retry(conn)
            return changed
        finally:
            conn.close()


def record_language_probe_failure(kind: str, source_id: int, error: str,
                                  quarantine_after: int = 2) -> dict:
    """Record a provider/source failure and quarantine it after the threshold.

    A first provider error remains eligible but sorts behind sources with no
    language-probe failures. The second provider error removes it from normal
    probe/playback selection while preserving the row for manual action.
    """
    table = "movie_sources" if kind == "movie" else "episode_sources"
    now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    with _WRITE_LOCK:
        conn = _connect()
        try:
            row = conn.execute(
                f"SELECT language_probe_failures FROM {table} WHERE id=?", (source_id,)
            ).fetchone()
            failures = int(row[0] or 0) + 1 if row else 0
            quarantined = now if failures >= max(1, int(quarantine_after)) else None
            conn.execute(
                f"""UPDATE {table}
                    SET language_probe_error=?, language_probe_status='error',
                        language_probe_failures=?, language_probe_last_failed_at=?,
                        language_probe_quarantined_at=COALESCE(language_probe_quarantined_at, ?)
                    WHERE id=?""",
                (error, failures, now, quarantined, source_id),
            )
            _commit_with_retry(conn)
            return {"failures": failures, "quarantined": bool(quarantined)}
        finally:
            conn.close()


def reset_language_probe_failure(kind: str, source_id: int) -> None:
    """Return a quarantined source to the pending probe queue for retry."""
    table = "movie_sources" if kind == "movie" else "episode_sources"
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                f"""UPDATE {table}
                    SET language_probe_status=NULL, language_probe_error=NULL,
                        language_probe_failures=0, language_probe_last_failed_at=NULL,
                        language_probe_quarantined_at=NULL,
                        language_probe_languages=NULL, language_probe_confidence=NULL,
                        language_probe_method=NULL, language_probed_at=NULL
                    WHERE id=?""",
                (source_id,),
            )
            _commit_with_retry(conn)
        finally:
            conn.close()


def approve_language_probe_source(kind: str, source_id: int, language: str | None = None) -> dict:
    """Mark a manually reviewed source complete, optionally confirming its language."""
    table = "movie_sources" if kind == "movie" else "episode_sources"
    now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    enabled = set(get_enabled_languages())
    confirmed_language = str(language or "").strip().upper() or None
    if confirmed_language and confirmed_language not in enabled:
        raise ValueError("confirmed language must be enabled for playback")
    with _WRITE_LOCK:
        conn = _connect()
        try:
            row = conn.execute(
                f"SELECT provider_id, language FROM {table} WHERE id=?", (source_id,)
            ).fetchone()
            if not row:
                raise ValueError("language probe source not found")
            chosen_language = confirmed_language or row["language"]
            conn.execute(f"""UPDATE {table}
                SET language=COALESCE(?, language),
                    language_probe_status='manual_approved',
                    language_probe_decision='approved', language_probe_decided_at=?,
                    language_probe_error=NULL,
                    language_probe_method=?, language_probe_confidence='manual',
                    language_probe_languages=?, language_probed_at=?, language_probe_failures=0,
                    language_probe_last_failed_at=NULL, language_probe_quarantined_at=NULL
                WHERE id=?""",
                (confirmed_language, now,
                 "manual_language_confirmed" if confirmed_language else "manual_playback_review",
                 json.dumps([chosen_language] if chosen_language else []), now, source_id),
            )
            _commit_with_retry(conn)
            return {"provider_id": row["provider_id"], "configured_language": chosen_language}
        finally:
            conn.close()


def approve_language_probe_sources(sources: list[dict], language: str) -> dict:
    """Confirm one language for a batch of unknown sources in one transaction."""
    confirmed_language = str(language or "").strip().upper()
    enabled = set(get_enabled_languages())
    if not confirmed_language or confirmed_language not in enabled:
        raise ValueError("confirmed language must be enabled for playback")
    if not sources or len(sources) > 3000:
        raise ValueError("select between 1 and 3000 sources")

    grouped: dict[str, list[int]] = {"movie": [], "episode": []}
    seen: set[tuple[str, int]] = set()
    for source in sources:
        kind = str(source.get("kind") or "")
        if kind not in grouped:
            raise ValueError("source kind must be movie or episode")
        try:
            source_id = int(source.get("source_id"))
        except (TypeError, ValueError):
            raise ValueError("source id must be an integer") from None
        key = (kind, source_id)
        if source_id <= 0 or key in seen:
            raise ValueError("source ids must be positive and unique")
        seen.add(key)
        grouped[kind].append(source_id)

    now = _now()
    audit_rows: list[tuple] = []
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            for kind, source_ids in grouped.items():
                if not source_ids:
                    continue
                table = "movie_sources" if kind == "movie" else "episode_sources"
                placeholders = ",".join("?" for _ in source_ids)
                rows = conn.execute(
                    f"""SELECT src.id, src.provider_id, src.language_probe_status,
                               src.language_probe_decision, src.language_probe_languages
                        FROM {table} src JOIN providers p ON p.id=src.provider_id
                        WHERE src.id IN ({placeholders}) AND p.is_active=1""",
                    source_ids,
                ).fetchall()
                by_id = {int(row["id"]): row for row in rows}
                if len(by_id) != len(source_ids):
                    raise ValueError("one or more selected sources no longer exist or their provider is inactive")
                for source_id in source_ids:
                    row = by_id[source_id]
                    try:
                        observed = json.loads(row["language_probe_languages"] or "[]")
                    except (TypeError, ValueError):
                        observed = []
                    if row["language_probe_status"] not in ("unknown", "observed") or row["language_probe_decision"] is not None or any(tag not in (None, "", "UNKNOWN") for tag in observed):
                        raise ValueError("one or more selected sources are no longer unknown; refresh the report and try again")
                    audit_rows.append((kind, source_id, row["provider_id"], now,
                                       "manual_approved", confirmed_language,
                                       json.dumps([confirmed_language]),
                                       json.dumps(sorted(enabled)), 0,
                                       int(confirmed_language in enabled),
                                       "Language manually confirmed after playback review."))

            for kind, source_ids in grouped.items():
                if not source_ids:
                    continue
                table = "movie_sources" if kind == "movie" else "episode_sources"
                placeholders = ",".join("?" for _ in source_ids)
                conn.execute(
                    f"""UPDATE {table}
                        SET language=?, language_probe_status='manual_approved',
                            language_probe_decision='approved', language_probe_decided_at=?,
                            language_probe_error=NULL, language_probe_method='manual_language_confirmed',
                            language_probe_confidence='manual', language_probe_languages=?,
                            language_probed_at=?, language_probe_failures=0,
                            language_probe_last_failed_at=NULL, language_probe_quarantined_at=NULL
                        WHERE id IN ({placeholders})""",
                    [confirmed_language, now, json.dumps([confirmed_language]), now, *source_ids],
                )
            conn.executemany("""INSERT INTO language_probe_runs
                (kind, source_id, provider_id, checked_at, status,
                 configured_language, observed_languages, wanted_languages,
                 mismatch, wanted_match, error)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", audit_rows)
            _commit_with_retry(conn)
            return {"action": "approved", "language": confirmed_language, "count": len(audit_rows)}
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def delete_language_probe_source(kind: str, source_id: int) -> None:
    """Permanently remove a quarantined source while preserving other copies."""
    table, parent_table, parent_fk = _language_probe_table(kind)
    conn = _connect()
    try:
        row = conn.execute(
            f"SELECT {parent_fk} AS parent_id FROM {table} WHERE id=?", (source_id,)
        ).fetchone()
    finally:
        conn.close()
    if not row:
        raise ValueError("language probe source not found")
    if kind == "movie":
        delete_movie_source(row["parent_id"], source_id)
    else:
        delete_episode_source(row["parent_id"], source_id)


def list_language_probe_errors(limit: int = 500) -> list[dict]:
    """List deferred and quarantined language-probe sources awaiting action."""
    conn = _connect()
    try:
        rows = conn.execute("""
            SELECT 'movie' AS kind, ms.id AS source_id, ms.movie_id AS item_id,
                   m.name AS title, m.year, ms.provider_id, p.name AS provider_name,
                   ms.language AS configured_language,
                   ms.provider_category_name AS category, ms.provider_stream_id,
                   ms.container_extension, ms.language_probe_error AS reason,
                   ms.language_probe_failures AS attempts,
                   ms.language_probe_quarantined_at IS NOT NULL AS quarantined,
                   ms.language_probe_last_failed_at AS last_failed_at,
                   ms.language_probe_quarantined_at AS quarantined_at
            FROM movie_sources ms JOIN movies m ON m.id=ms.movie_id
            JOIN providers p ON p.id=ms.provider_id
            WHERE ms.language_probe_status='error' AND p.is_active=1
            UNION ALL
            SELECT 'episode' AS kind, es.id AS source_id, es.episode_id AS item_id,
                   s.name AS title, s.year, es.provider_id, p.name AS provider_name,
                   es.language AS configured_language,
                   es.provider_category_name AS category, es.provider_stream_id,
                   es.container_extension, es.language_probe_error AS reason,
                   es.language_probe_failures AS attempts,
                   es.language_probe_quarantined_at IS NOT NULL AS quarantined,
                   es.language_probe_last_failed_at AS last_failed_at,
                   es.language_probe_quarantined_at AS quarantined_at
            FROM episode_sources es JOIN episodes e ON e.id=es.episode_id
            JOIN series s ON s.id=e.series_id JOIN providers p ON p.id=es.provider_id
            WHERE es.language_probe_status='error' AND p.is_active=1
            ORDER BY quarantined_at DESC, provider_name, title
            LIMIT ?
        """, (max(1, int(limit)),)).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            item["reason_code"] = _language_probe_error_code("error", item.get("reason"))
            item["reason_detail"] = _language_probe_error_detail(item["reason_code"])
            items.append(item)
        return items
    finally:
        conn.close()


def record_language_probe_run(kind: str, source_id: int, provider_id: int | None,
                              status: str, configured_language: str | None,
                              observed_languages: list[str] | None,
                              wanted_languages: list[str], mismatch: bool,
                              wanted_match: bool, error: str | None = None) -> None:
    conn = _connect()
    try:
        conn.execute("""INSERT INTO language_probe_runs
            (kind, source_id, provider_id, checked_at, status,
             configured_language, observed_languages, wanted_languages,
             mismatch, wanted_match, error)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
            kind, source_id, provider_id, _now(), status, configured_language,
            json.dumps(sorted(set(observed_languages or []))),
            json.dumps(sorted(set(wanted_languages))), int(bool(mismatch)),
            int(bool(wanted_match)), error,
        ))
        _commit_with_retry(conn)
    finally:
        conn.close()


def language_probe_count_today() -> int:
    """Count completed language probes today from durable history.

    The worker's in-memory counter resets on restart; the persisted run table
    must remain authoritative for the daily cap and the report display.
    """
    now = datetime.datetime.now().astimezone()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    conn = _connect()
    try:
        return int(conn.execute(
            "SELECT COUNT(*) FROM language_probe_runs "
            "WHERE CAST(checked_at AS REAL) >= ? "
            "AND status NOT IN ('deferred', 'error')",
            (start,),
        ).fetchone()[0])
    finally:
        conn.close()


def language_probe_activity_today() -> dict:
    """Return today's total attempts and their completed/deferred breakdown."""
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT COUNT(*) AS attempts, "
            "SUM(CASE WHEN status NOT IN ('deferred', 'error') THEN 1 ELSE 0 END) AS completed, "
            "SUM(CASE WHEN status='deferred' THEN 1 ELSE 0 END) AS deferred, "
            "SUM(CASE WHEN status='error' THEN 1 ELSE 0 END) AS errors "
            "FROM language_probe_runs "
            "WHERE CAST(checked_at AS REAL) >= "
            "strftime('%s', 'now', 'start of day', 'localtime')"
        ).fetchone()
        return {key: int(row[key] or 0) for key in ('attempts', 'completed', 'deferred', 'errors')}
    finally:
        conn.close()


def _language_probe_error_code(status: str | None, error: str | None) -> str:
    """Normalize stored probe failures into a provider-actionable code."""
    message = error or ""
    match = re.search(r"HTTP (\d{3})", message)
    if match:
        return match.group(1)
    lowered = message.lower()
    if "slow down" in lowered or "pushed back" in lowered:
        return "PUSHBACK"
    if "no free probe connection" in lowered:
        return "CAPACITY"
    if "already being checked" in lowered:
        return "BUSY"
    if "timeout" in lowered or "took too long" in lowered:
        return "TIMEOUT"
    if "peer closed" in lowered or "incomplete message body" in lowered:
        return "INCOMPLETE"
    return (status or "OTHER").upper()


def _language_probe_error_detail(code: str) -> str:
    return {
        "400": "Bad request",
        "401": "Unauthorized",
        "403": "Provider refused",
        "404": "Source not found",
        "406": "Format rejected",
        "429": "Rate limited",
        "500": "Provider server error",
        "551": "Provider error",
        "PUSHBACK": "Provider slowing down",
        "CAPACITY": "No connection available",
        "BUSY": "Probe already running",
        "TIMEOUT": "Provider timed out",
        "INCOMPLETE": "Incomplete response",
    }.get(code, "Probe failed")


def _ensure_language_probe_provider_state(conn: sqlite3.Connection, provider_id: int,
                                         global_budget: int) -> dict:
    row = conn.execute(
        "SELECT * FROM language_probe_provider_state WHERE provider_id=?",
        (provider_id,),
    ).fetchone()
    if row:
        return dict(row)
    now = _now()
    budget = max(1, int(global_budget))
    conn.execute(
        """INSERT INTO language_probe_provider_state
           (provider_id, effective_budget, updated_at) VALUES (?, ?, ?)""",
        (provider_id, budget, now),
    )
    _commit_with_retry(conn)
    return {
        "provider_id": provider_id, "effective_budget": budget,
        "consecutive_throttle_errors": 0, "gate_level": 0,
        "gated_until": None, "blocked": 0, "last_code": None,
        "last_detail": None, "updated_at": now,
    }


def _language_probe_provider_view(row: dict, global_budget: int, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    blocked = bool(row.get("blocked"))
    gated_until = float(row["gated_until"]) if row.get("gated_until") else None
    if blocked:
        status = "blocked"
    elif gated_until and gated_until > now:
        status = "gating"
    else:
        status = "normal"
        gated_until = None
    return {
        "provider_id": row["provider_id"],
        "status": status,
        "effective_budget": int(row.get("effective_budget") or global_budget),
        "global_budget": int(global_budget),
        "consecutive_errors": int(row.get("consecutive_throttle_errors") or 0),
        "tier": int(row.get("gate_level") or 0),
        "gated_until": gated_until,
        "blocked": blocked,
        "last_code": row.get("last_code"),
        "last_detail": row.get("last_detail"),
    }


def language_probe_provider_states(global_budget: int) -> list[dict]:
    """Return dynamic status for currently active providers only."""
    conn = _connect()
    try:
        rows = conn.execute(
            """SELECT p.id AS provider_id, p.name, p.provider_type, s.*
               FROM providers p
               LEFT JOIN language_probe_provider_state s ON s.provider_id=p.id
               WHERE p.is_active=1 ORDER BY p.name"""
        ).fetchall()
        result = []
        for raw in rows:
            row = dict(raw)
            if row.get("effective_budget") is None:
                row.update(_ensure_language_probe_provider_state(conn, row["provider_id"], global_budget))
            view = _language_probe_provider_view(row, global_budget)
            view.update({"name": row["name"], "provider_type": row["provider_type"]})
            result.append(view)
        return result
    finally:
        conn.close()


def language_probe_provider_state(provider_id: int, global_budget: int) -> dict:
    conn = _connect()
    try:
        row = _ensure_language_probe_provider_state(conn, provider_id, global_budget)
        return _language_probe_provider_view(row, global_budget)
    finally:
        conn.close()


def hold_language_probe_provider(provider_id: int, kind: str, source_id: int,
                                 reason: str, hold_seconds: int = 7200,
                                 now: float | None = None) -> dict:
    """Put this provider's automatic language-probe queue on a timed hold.

    Repeated capacity refusals preserve the original first-attempt time, bump
    the attempt count, and move the next check two hours from the latest
    refusal. A successful probe clears the hold via
    clear_language_probe_capacity_hold().
    """
    now = time.time() if now is None else float(now)
    next_retry = now + max(1, int(hold_seconds))
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                """INSERT INTO language_probe_capacity_provider_state
                   (provider_id, kind, source_id, first_attempt_at, last_attempt_at,
                    next_retry_at, hold_reason, attempt_count)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 1)
                   ON CONFLICT(provider_id) DO UPDATE SET
                     kind=excluded.kind, source_id=excluded.source_id,
                     last_attempt_at=excluded.last_attempt_at,
                     next_retry_at=excluded.next_retry_at,
                     hold_reason=excluded.hold_reason,
                     attempt_count=language_probe_capacity_provider_state.attempt_count + 1""",
                (provider_id, kind, source_id, now, now, next_retry, (reason or "No provider connection available")[:500]),
            )
            conn.execute(
                """INSERT INTO language_probe_capacity_holds
                   (provider_id, kind, source_id, first_attempt_at, last_attempt_at,
                    next_retry_at, hold_reason, attempt_count)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 1)
                   ON CONFLICT(kind, source_id) DO UPDATE SET
                     provider_id=excluded.provider_id,
                     last_attempt_at=excluded.last_attempt_at,
                     next_retry_at=excluded.next_retry_at,
                     hold_reason=excluded.hold_reason,
                     attempt_count=language_probe_capacity_holds.attempt_count + 1""",
                (provider_id, kind, source_id, now, now, next_retry, (reason or "No provider connection available")[:500]),
            )
            _commit_with_retry(conn)
            row = conn.execute("SELECT * FROM language_probe_capacity_provider_state WHERE provider_id=?", (provider_id,)).fetchone()
            return dict(row)
        finally:
            conn.close()


def clear_language_probe_capacity_hold(provider_id: int) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("DELETE FROM language_probe_capacity_provider_state WHERE provider_id=?", (provider_id,))
            conn.execute("DELETE FROM language_probe_capacity_holds WHERE provider_id=?", (provider_id,))
            _commit_with_retry(conn)
        finally:
            conn.close()


def list_language_probe_capacity_holds(now: float | None = None) -> list[dict]:
    """Read-only visibility list for providers currently waiting on capacity."""
    now = time.time() if now is None else float(now)
    conn = _connect()
    try:
        rows = conn.execute(
            """SELECT h.provider_id, p.name AS provider_name, h.kind, h.source_id,
                      h.first_attempt_at, h.last_attempt_at, s.next_retry_at,
                      h.hold_reason, h.attempt_count,
                      CASE WHEN h.kind='movie' THEN m.name ELSE s.name END AS title,
                      CASE WHEN h.kind='movie' THEN m.year ELSE s.year END AS year,
                      CASE WHEN h.kind='episode' THEN e.season_number END AS season_number,
                      CASE WHEN h.kind='episode' THEN e.episode_number END AS episode_number,
                      CASE WHEN h.kind='episode' THEN e.name END AS episode_name,
                      CASE WHEN s.next_retry_at<=? THEN 1 ELSE 0 END AS retry_due
               FROM language_probe_capacity_holds h
               JOIN language_probe_capacity_provider_state s ON s.provider_id=h.provider_id
               JOIN providers p ON p.id=h.provider_id AND p.is_active=1
               LEFT JOIN movie_sources ms ON h.kind='movie' AND ms.id=h.source_id
               LEFT JOIN movies m ON m.id=ms.movie_id
               LEFT JOIN episode_sources es ON h.kind='episode' AND es.id=h.source_id
               LEFT JOIN episodes e ON e.id=es.episode_id
               LEFT JOIN series s ON s.id=e.series_id
               ORDER BY s.next_retry_at, p.name, h.first_attempt_at""",
            (now,),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def record_language_probe_throttle(provider_id: int, code: str, detail: str | None,
                                   global_budget: int) -> dict:
    """Apply one qualifying provider throttle and return its new status.

    Three qualifying events reduce the provider budget by ten.  Once the
    budget is already ten or lower, three events escalate through 10-minute,
    1-hour, then permanent user-unblock gates.
    """
    with _WRITE_LOCK:
        conn = _connect()
        try:
            row = _ensure_language_probe_provider_state(conn, provider_id, global_budget)
            if row.get("blocked"):
                return _language_probe_provider_view(row, global_budget)
            errors = int(row.get("consecutive_throttle_errors") or 0) + 1
            budget = int(row.get("effective_budget") or global_budget)
            gate_level = int(row.get("gate_level") or 0)
            gated_until = row.get("gated_until")
            blocked = 0
            if errors >= 3:
                errors = 0
                if budget > 10:
                    budget = max(10, budget - 10)
                else:
                    gate_level += 1
                    if gate_level >= 3:
                        blocked = 1
                        gated_until = None
                    else:
                        gated_until = time.time() + (600 if gate_level == 1 else 3600)
            now = _now()
            conn.execute(
                """UPDATE language_probe_provider_state
                   SET effective_budget=?, consecutive_throttle_errors=?,
                       gate_level=?, gated_until=?, blocked=?, last_code=?,
                       last_detail=?, updated_at=? WHERE provider_id=?""",
                (budget, errors, gate_level, gated_until, blocked, code,
                 (detail or "")[:500], now, provider_id),
            )
            _commit_with_retry(conn)
            row.update({"effective_budget": budget,
                        "consecutive_throttle_errors": errors,
                        "gate_level": gate_level, "gated_until": gated_until,
                        "blocked": blocked, "last_code": code,
                        "last_detail": (detail or "")[:500]})
            return _language_probe_provider_view(row, global_budget)
        finally:
            conn.close()


def recover_language_probe_provider(provider_id: int, global_budget: int) -> dict:
    """Restore ten budget slots after a clean provider cycle."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            row = _ensure_language_probe_provider_state(conn, provider_id, global_budget)
            if row.get("blocked"):
                return _language_probe_provider_view(row, global_budget)
            budget = min(int(global_budget), int(row.get("effective_budget") or global_budget) + 10)
            conn.execute(
                """UPDATE language_probe_provider_state
                   SET effective_budget=?, consecutive_throttle_errors=0,
                       updated_at=? WHERE provider_id=?""",
                (budget, _now(), provider_id),
            )
            _commit_with_retry(conn)
            row.update({"effective_budget": budget, "consecutive_throttle_errors": 0})
            return _language_probe_provider_view(row, global_budget)
        finally:
            conn.close()


def unblock_language_probe_provider(provider_id: int, global_budget: int) -> dict:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            row = _ensure_language_probe_provider_state(conn, provider_id, global_budget)
            conn.execute(
                """UPDATE language_probe_provider_state
                   SET effective_budget=?, consecutive_throttle_errors=0,
                       gate_level=0, gated_until=NULL, blocked=0,
                       last_code=NULL, last_detail=NULL, updated_at=?
                   WHERE provider_id=?""",
                (max(1, int(global_budget)), _now(), provider_id),
            )
            _commit_with_retry(conn)
            row.update({"effective_budget": max(1, int(global_budget)),
                        "consecutive_throttle_errors": 0, "gate_level": 0,
                        "gated_until": None, "blocked": 0,
                        "last_code": None, "last_detail": None})
            return _language_probe_provider_view(row, global_budget)
        finally:
            conn.close()


def _language_eligible_counts(conn) -> tuple[int, int]:
    movie_eligible = conn.execute("""
        SELECT COUNT(*) FROM movie_sources ms
        JOIN movies m ON m.id=ms.movie_id JOIN providers p ON p.id=ms.provider_id
        WHERE p.is_active=1 AND m.review_excluded=0
          AND ms.language_probe_decision IS NULL AND ms.language_probed_at IS NULL
          AND ms.language_probe_quarantined_at IS NULL
          AND EXISTS (SELECT 1 FROM movie_category_placements cp WHERE cp.movie_id=m.id)
    """).fetchone()[0]
    series_eligible = conn.execute("""
        SELECT COUNT(*) FROM episode_sources es
        JOIN episodes e ON e.id=es.episode_id JOIN series s ON s.id=e.series_id
        JOIN providers p ON p.id=es.provider_id
        WHERE p.is_active=1 AND s.review_excluded=0
          AND es.language_probe_decision IS NULL AND es.language_probed_at IS NULL
          AND es.language_probe_quarantined_at IS NULL
          AND EXISTS (SELECT 1 FROM series_category_placements cp WHERE cp.series_id=s.id)
    """).fetchone()[0]
    return int(movie_eligible), int(series_eligible)


# The eligible-source totals scan every source row (about a million on a big
# catalog), which made the report take several seconds to load and again after
# every decision. They are an estimate ("drops as sources are checked"), so a
# short cache is enough.
_LANGUAGE_ELIGIBLE_TTL = 300.0
_language_eligible_cache: dict = {"at": 0.0, "movies": 0, "series": 0}


def language_audit_stats(history_limit: int = 31) -> dict:
    """Return live backlog totals plus probe outcomes grouped by local day."""
    enabled = sorted(get_enabled_languages())
    conn = _connect()
    try:
        cached = _language_eligible_cache
        if time.monotonic() - cached["at"] < _LANGUAGE_ELIGIBLE_TTL and cached["at"]:
            movie_eligible, series_eligible = cached["movies"], cached["series"]
        else:
            movie_eligible, series_eligible = _language_eligible_counts(conn)
            cached.update(at=time.monotonic(), movies=movie_eligible, series=series_eligible)
        pending = conn.execute("""
            SELECT COUNT(*) FROM (
              SELECT ms.id FROM movie_sources ms JOIN movies m ON m.id=ms.movie_id JOIN providers p ON p.id=ms.provider_id
              WHERE p.is_active=1 AND m.review_excluded=0 AND ms.language_probe_status='observed'
                AND ms.language_probe_decision IS NULL
              UNION ALL
              SELECT es.id FROM episode_sources es JOIN episodes e ON e.id=es.episode_id
                JOIN series s ON s.id=e.series_id JOIN providers p ON p.id=es.provider_id
              WHERE p.is_active=1 AND s.review_excluded=0 AND es.language_probe_status='observed'
                AND es.language_probe_decision IS NULL
            )
        """).fetchone()[0]
        rows = conn.execute("""
            SELECT date(CAST(checked_at AS REAL), 'unixepoch', 'localtime') AS day,
                   COUNT(*) AS probes,
                   SUM(CASE WHEN mismatch=1 THEN 1 ELSE 0 END) AS mismatches,
                   SUM(CASE WHEN status NOT IN ('error', 'deferred') AND mismatch=0 THEN 1 ELSE 0 END) AS not_needed,
                   SUM(CASE WHEN mismatch=1 AND wanted_match=0 THEN 1 ELSE 0 END) AS outside_wanted,
                   SUM(CASE WHEN wanted_match=1 THEN 1 ELSE 0 END) AS wanted_only,
                   SUM(CASE WHEN status IN ('error', 'deferred') THEN 1 ELSE 0 END) AS errors
            FROM language_probe_runs
            GROUP BY day ORDER BY day DESC LIMIT ?
        """, (max(1, int(history_limit)),)).fetchall()
        provider_rows = conn.execute("""
            SELECT COALESCE(p.name, 'Unknown provider') AS provider,
                   CASE WHEN r.kind='movie' THEN 'M' ELSE 'S' END AS type,
                   COUNT(*) AS probes,
                   SUM(CASE WHEN r.mismatch=1 THEN 1 ELSE 0 END) AS mismatches,
                   SUM(CASE WHEN r.status NOT IN ('error', 'deferred') AND r.mismatch=0 THEN 1 ELSE 0 END) AS not_needed,
                   SUM(CASE WHEN r.mismatch=1 AND r.wanted_match=0 THEN 1 ELSE 0 END) AS outside_wanted,
                   SUM(CASE WHEN r.wanted_match=1 THEN 1 ELSE 0 END) AS wanted_only,
                   SUM(CASE WHEN r.status IN ('error', 'deferred') THEN 1 ELSE 0 END) AS errors
            FROM language_probe_runs r JOIN providers p ON p.id=r.provider_id AND p.is_active=1
            GROUP BY provider, type ORDER BY provider, type
        """).fetchall()
        error_rows = conn.execute("""
            SELECT COALESCE(p.name, 'Unknown provider') AS provider,
                   r.status, r.error
            FROM language_probe_runs r
            LEFT JOIN providers p ON p.id=r.provider_id
            WHERE CAST(r.checked_at AS REAL) >= strftime('%s', 'now', '-48 hours')
              AND r.status IN ('error', 'deferred')
        """).fetchall()
        error_counts: dict[tuple[str, str], int] = {}
        for error_row in error_rows:
            code = _language_probe_error_code(error_row["status"], error_row["error"])
            key = (error_row["provider"], code)
            error_counts[key] = error_counts.get(key, 0) + 1
        return {
            "eligible": {"movies": int(movie_eligible), "series": int(series_eligible),
                         "total": int(movie_eligible + series_eligible)},
            "pending_review": int(pending),
            "wanted_languages": enabled,
            "history": [dict(r) for r in rows],
            "provider_history": [dict(r) for r in provider_rows],
            "error_history": [
                {"provider": provider, "code": code, "count": count}
                for (provider, code), count in sorted(error_counts.items())
            ],
        }
    finally:
        conn.close()


def _language_probe_table(kind: str) -> tuple[str, str, str]:
    if kind == "movie":
        return "movie_sources", "movies", "movie_id"
    if kind == "episode":
        return "episode_sources", "episodes", "episode_id"
    raise ValueError("unknown language probe kind")


def list_language_mismatches(limit: int = 1000) -> dict:
    """Pending language mismatches, excluding already archived parents.

    This is intentionally a review report, not an export query. A source is
    eligible for this report only once and a decision removes it permanently
    from future checks unless an administrator explicitly forces a recheck.
    """
    enabled = sorted(get_enabled_languages())
    conn = _connect()
    try:
        rows = []
        movie_sql = """
            SELECT 'movie' AS kind, ms.id AS source_id, m.id AS item_id,
                   m.name AS title, m.year, m.tmdb_id, ms.language AS configured_language,
                   ms.language_probe_languages, ms.language_probe_status,
                   ms.language_probe_confidence, ms.language_probed_at,
                   p.name AS provider_name
            FROM movie_sources ms JOIN movies m ON m.id=ms.movie_id
            JOIN providers p ON p.id=ms.provider_id
            WHERE p.is_active=1 AND m.review_excluded=0
              AND ms.language_probe_status='observed'
              AND ms.language_probe_decision IS NULL
            ORDER BY ms.language_probed_at DESC LIMIT ? OFFSET ?
        """
        series_sql = """
            SELECT 'episode' AS kind, es.id AS source_id, s.id AS item_id,
                   s.name AS title, s.year, s.tmdb_id, es.language AS configured_language,
                   es.language_probe_languages, es.language_probe_status,
                   es.language_probe_confidence, es.language_probed_at,
                   p.name AS provider_name, e.season_number, e.episode_number,
                   e.name AS episode_name
            FROM episode_sources es JOIN episodes e ON e.id=es.episode_id
            JOIN series s ON s.id=e.series_id JOIN providers p ON p.id=es.provider_id
            WHERE p.is_active=1 AND s.review_excluded=0
              AND es.language_probe_status='observed'
              AND es.language_probe_decision IS NULL
            ORDER BY es.language_probed_at DESC LIMIT ? OFFSET ?
        """
        def _build(row):
            item = dict(row)
            try:
                observed = sorted(set(json.loads(item.pop("language_probe_languages") or "[]")))
            except (TypeError, ValueError):
                observed = []
            if not observed or all(language == "UNKNOWN" for language in observed):
                return None
            if languages_match(item.get("configured_language"), observed):
                return None
            item["observed_languages"] = observed
            usable_observed = {language for language in observed if language and language != "UNKNOWN"}
            item["proposed_archive"] = bool(usable_observed) and not any(languages_match(e, usable_observed) for e in [*enabled, "MULTI"])
            # One wanted language among several tags is not ambiguous: propose it. Two or
            # more wanted languages still need a person's choice.
            item["wanted_languages"] = [e for e in [*enabled, "MULTI"] if languages_match(e, usable_observed)]
            wanted_tags = sorted(tag for tag in usable_observed
                                 if any(languages_match(e, [tag]) for e in item["wanted_languages"]))
            proposed = None
            if not item["proposed_archive"]:
                if len(usable_observed) == 1:
                    proposed = next(iter(usable_observed))
                elif len({canonical_language(tag) for tag in wanted_tags}) == 1:
                    proposed = wanted_tags[0]
            item["safe_to_apply"] = item["proposed_archive"] or proposed is not None
            item["proposed_language"] = proposed
            item["enabled_languages"] = enabled
            return item

        # The probe-language filtering happens in Python, so a SQL LIMIT alone would
        # spend the whole budget on unknown-only / already-matching rows and hide the
        # real mismatches behind them. Page through until `limit` rows are KEPT.
        def _kept(sql, page=1000):
            kept, offset = 0, 0
            while kept < limit:
                chunk = conn.execute(sql, (page, offset)).fetchall()
                if not chunk:
                    return
                for row in chunk:
                    item = _build(row)
                    if item is not None:
                        yield item
                        kept += 1
                        if kept >= limit:
                            return
                if len(chunk) < page:
                    return
                offset += page

        rows = [*_kept(movie_sql), *_kept(series_sql)]
        return {"enabled_languages": enabled, "count": len(rows), "results": rows}
    finally:
        conn.close()


def list_language_unknowns(limit: int = 3000) -> dict:
    """List probe results with no usable embedded language signal.

    Unknown results are intentionally separate from mismatches: they are not
    evidence that the configured language is wrong and can never imply an
    archive action.
    """
    conn = _connect()
    try:
        rows = []
        for query in ("""
            SELECT 'movie' AS kind, ms.id AS source_id, m.id AS item_id,
                   m.name AS title, m.year, m.tmdb_id, ms.container_extension,
                   ms.language AS configured_language, ms.language_probe_languages,
                   ms.language_probe_status, ms.language_probe_confidence,
                   ms.language_probed_at, p.name AS provider_name
            FROM movie_sources ms JOIN movies m ON m.id=ms.movie_id
            JOIN providers p ON p.id=ms.provider_id
            WHERE p.is_active=1 AND m.review_excluded=0
              AND ms.language_probe_status IN ('unknown','observed')
              AND ms.language_probe_decision IS NULL
            ORDER BY ms.language_probed_at DESC LIMIT ?
        """, """
            SELECT 'episode' AS kind, es.id AS source_id, s.id AS item_id,
                   s.name AS title, s.year, s.tmdb_id, es.container_extension,
                   es.language AS configured_language, es.language_probe_languages,
                   es.language_probe_status, es.language_probe_confidence,
                   es.language_probed_at, p.name AS provider_name,
                   e.season_number, e.episode_number, e.name AS episode_name
            FROM episode_sources es JOIN episodes e ON e.id=es.episode_id
            JOIN series s ON s.id=e.series_id JOIN providers p ON p.id=es.provider_id
            WHERE p.is_active=1 AND s.review_excluded=0
              AND es.language_probe_status IN ('unknown','observed')
              AND es.language_probe_decision IS NULL
            ORDER BY es.language_probed_at DESC LIMIT ?
        """):
            for row in conn.execute(query, (limit,)).fetchall():
                item = dict(row)
                try:
                    observed = sorted(set(json.loads(item.pop("language_probe_languages") or "[]")))
                except (TypeError, ValueError):
                    observed = []
                if observed and not all(language == "UNKNOWN" for language in observed):
                    continue
                item["observed_languages"] = observed or ["UNKNOWN"]
                item["safe_to_apply"] = False
                item["proposed_language"] = None
                item["proposed_archive"] = False
                rows.append(item)
        rows.sort(key=lambda item: item.get("language_probed_at") or "", reverse=True)
        return {"count": len(rows[:limit]), "enabled_languages": sorted(get_enabled_languages()),
                "primary_language": get_primary_language(), "results": rows[:limit]}
    finally:
        conn.close()


def next_language_probe_target() -> dict | None:
    """Return one unreviewed, unprobed source that is currently export-relevant."""
    targets = next_language_probe_targets(1, distinct_providers=True)
    return targets[0] if targets else None


def next_language_probe_targets(limit: int = 3, distinct_providers: bool = True) -> list[dict]:
    """Return up to ``limit`` pending sources.

    The normal single-target path can request one source per provider. The
    trickle worker requests a larger batch and then runs each provider's queue
    serially, so one provider is never probed concurrently while the cycle can
    still make progress on up to the global source limit.
    """
    conn = _connect()
    try:
        rows = conn.execute("""
            SELECT 'movie' AS kind, ms.id AS source_id, ms.provider_id
            FROM movie_sources ms JOIN movies m ON m.id=ms.movie_id JOIN providers p ON p.id=ms.provider_id
            WHERE p.is_active=1 AND m.review_excluded=0 AND ms.language_probe_decision IS NULL
              AND ms.language_probed_at IS NULL
              AND EXISTS (SELECT 1 FROM movie_category_placements cp WHERE cp.movie_id=m.id)
            UNION ALL
            SELECT 'episode' AS kind, es.id AS source_id, es.provider_id
            FROM episode_sources es JOIN episodes e ON e.id=es.episode_id
            JOIN series s ON s.id=e.series_id JOIN providers p ON p.id=es.provider_id
            WHERE p.is_active=1 AND s.review_excluded=0 AND es.language_probe_decision IS NULL
              AND es.language_probed_at IS NULL
              AND EXISTS (SELECT 1 FROM series_category_placements cp WHERE cp.series_id=s.id)
            ORDER BY source_id LIMIT 200
        """).fetchall()
        max_items = max(1, int(limit))
        now = time.time()
        provider_filter = ""
        params: list[int] = []
        per_provider_limit = 1 if distinct_providers else max_items
        rows = conn.execute(f"""
            WITH candidates AS (
                SELECT 'movie' AS kind, ms.id AS source_id, ms.provider_id,
                       ms.language_probe_failures, ms.language_probe_last_failed_at
                FROM movie_sources ms JOIN movies m ON m.id=ms.movie_id JOIN providers p ON p.id=ms.provider_id
                WHERE p.is_active=1 AND m.review_excluded=0 AND ms.language_probe_decision IS NULL{provider_filter}
                  AND ms.language_probed_at IS NULL AND ms.language_probe_quarantined_at IS NULL
                  AND EXISTS (SELECT 1 FROM movie_category_placements cp WHERE cp.movie_id=m.id)
                  AND NOT EXISTS (SELECT 1 FROM language_probe_capacity_provider_state h
                                  WHERE h.provider_id=p.id AND h.next_retry_at>?)
                UNION ALL
                SELECT 'episode' AS kind, es.id AS source_id, es.provider_id,
                       es.language_probe_failures, es.language_probe_last_failed_at
                FROM episode_sources es JOIN episodes e ON e.id=es.episode_id
                JOIN series s ON s.id=e.series_id JOIN providers p ON p.id=es.provider_id
                WHERE p.is_active=1 AND s.review_excluded=0 AND es.language_probe_decision IS NULL{provider_filter}
                  AND es.language_probed_at IS NULL AND es.language_probe_quarantined_at IS NULL
                  AND EXISTS (SELECT 1 FROM series_category_placements cp WHERE cp.series_id=s.id)
                  AND NOT EXISTS (SELECT 1 FROM language_probe_capacity_provider_state h
                                  WHERE h.provider_id=p.id AND h.next_retry_at>?)
            ), ranked AS (
                SELECT kind, source_id, provider_id,
                       ROW_NUMBER() OVER (
                         PARTITION BY provider_id
                         ORDER BY CASE WHEN EXISTS (
                                      SELECT 1 FROM language_probe_capacity_provider_state h
                                      WHERE h.provider_id=candidates.provider_id
                                        AND h.source_id=candidates.source_id
                                    ) THEN 0 ELSE 1 END,
                                  CASE WHEN COALESCE(language_probe_failures, 0) > 0 THEN 1 ELSE 0 END,
                                  language_probe_last_failed_at, source_id
                       ) AS provider_rank
                FROM candidates
            )
            SELECT kind, source_id, provider_id FROM ranked
            WHERE provider_rank <= ?
            ORDER BY provider_rank, provider_id, source_id
        """, params + [now] + params + [now, per_provider_limit]).fetchall()
        if distinct_providers:
            chosen = []
            providers = set()
            for row in rows:
                item = dict(row)
                if item["provider_id"] in providers:
                    continue
                providers.add(item["provider_id"])
                chosen.append(item)
                if len(chosen) >= max_items:
                    break
        else:
            # Round-robin provider buckets so a large catalog from one
            # provider does not starve sources from the others.
            buckets: dict[int, list[dict]] = {}
            provider_order: list[int] = []
            for row in rows:
                item = dict(row)
                pid = item["provider_id"]
                if pid not in buckets:
                    buckets[pid] = []
                    provider_order.append(pid)
                buckets[pid].append(item)
            chosen = []
            while len(chosen) < max_items:
                added = False
                for pid in provider_order:
                    if buckets[pid]:
                        chosen.append(buckets[pid].pop(0))
                        added = True
                        if len(chosen) >= max_items:
                            break
                if not added:
                    break
        return chosen
    finally:
        conn.close()


def decide_language_mismatch(kind: str, source_id: int, decision: str, language: str | None = None) -> dict:
    """Approve/reject one mismatch, optionally choosing one observed language."""
    if decision not in ("approved", "rejected"):
        raise ValueError("decision must be approved or rejected")
    table, parent_table, parent_fk = _language_probe_table(kind)
    with _WRITE_LOCK:
        conn = _connect()
        try:
            row = conn.execute(f"""
                SELECT src.*, p.is_active, p.name AS provider_name,
                       {parent_table}.id AS parent_id
                FROM {table} src JOIN providers p ON p.id=src.provider_id
                JOIN {parent_table} ON {parent_table}.id=src.{parent_fk}
                WHERE src.id=?
            """, (source_id,)).fetchone()
            if not row:
                raise ValueError("language probe source not found")
            try:
                observed = sorted(set(json.loads(row["language_probe_languages"] or "[]")))
            except (TypeError, ValueError):
                observed = []
            usable_observed = [tag for tag in observed if tag and tag != "UNKNOWN"]
            enabled = set(get_enabled_languages())
            archive_only = bool(usable_observed) and not any(languages_match(e, usable_observed) for e in [*enabled, "MULTI"])
            chosen_language = str(language or "").strip().upper() or None
            if chosen_language and not archive_only:
                # Accept an alias of an observed tag (KR for observed KO).
                chosen_language = next((o for o in usable_observed if languages_match(chosen_language, [o])), chosen_language)
            if decision == "approved":
                if not usable_observed:
                    raise ValueError("unknown or multiple observed languages require Unknown Language Review")
                if archive_only:
                    # KNM: 2026-11-05 - tag the source with an observed unwanted language so
                    # _enabled_languages_clause hides just this feed; leaving it EN kept it served
                    # whenever another wanted source kept the parent title live.
                    if chosen_language not in usable_observed:
                        chosen_language = usable_observed[0]
                elif chosen_language is None and len(usable_observed) == 1:
                    chosen_language = usable_observed[0]
                if not archive_only and chosen_language not in usable_observed:
                    raise ValueError("choose one of the observed languages")
            now = _now()
            if decision == "rejected":
                conn.execute(f"UPDATE {table} SET language_probe_decision=?, language_probe_decided_at=? WHERE id=?",
                             (decision, now, source_id))
                _commit_with_retry(conn)
                return {"decision": decision, "source_id": source_id, "applied": False}

            language = chosen_language if archive_only else _enabled_spelling(chosen_language, enabled)
            conn.execute(f"UPDATE {table} SET language=?, language_probe_decision=?, language_probe_decided_at=? WHERE id=?",
                         (language, decision, now, source_id))
            parent_id = row["parent_id"]
            if kind == "episode":
                # Keep the series-level source label aligned with the provider's
                # observed episode when that provider has a series source row.
                source_langs = _source_languages(conn, "series_sources", "series_id", parent_id)
                if archive_only:
                    source_langs = {r[0] for r in conn.execute(
                        "SELECT language FROM series_sources WHERE series_id=? AND provider_id!=? AND language IS NOT NULL",
                        (parent_id, row["provider_id"]),
                    ).fetchall()}
                else:
                    conn.execute("""UPDATE series_sources SET language=?
                                   WHERE series_id=? AND provider_id=?""",
                                 (language, parent_id, row["provider_id"]))
                if not source_langs and not archive_only:
                    source_langs = {language}
                parent_table = "series"
                placements = "series_category_placements"
                placement_key = "series_id"
            else:
                source_langs = _source_languages(conn, "movie_sources", "movie_id", parent_id)
                if archive_only:
                    source_langs = {r[0] for r in conn.execute(
                        "SELECT language FROM movie_sources WHERE movie_id=? AND id!=? AND language IS NOT NULL",
                        (parent_id, source_id),
                    ).fetchall()}
                placements = "movie_category_placements"
                placement_key = "movie_id"
            eligible = _any_language_enabled(source_langs, set(get_enabled_languages()))
            parent_row = conn.execute(f"SELECT review_excluded, review_excluded_manual, review_excluded_language FROM {parent_table} WHERE id=?", (parent_id,)).fetchone()
            action = "archive_skipped_wanted_source" if archive_only and eligible else ("archive_skipped_manual_exclusion" if archive_only and parent_row and parent_row["review_excluded_manual"] else ("parent_archived" if archive_only else "language_updated"))
            if not eligible and parent_row and not parent_row["review_excluded_manual"]:
                conn.execute(f"UPDATE {parent_table} SET review_excluded=1, review_excluded_language=1, updated_at=? WHERE id=?", (now, parent_id))
                conn.execute(f"DELETE FROM {placements} WHERE {placement_key}=?", (parent_id,))
                action = "parent_archived" if archive_only else "language_updated_and_archived"
            elif not archive_only and eligible and parent_row and parent_row["review_excluded_language"] and not parent_row["review_excluded_manual"]:
                conn.execute(f"UPDATE {parent_table} SET review_excluded=0, review_excluded_language=0, updated_at=? WHERE id=?", (now, parent_id))
                action = "language_updated_and_restored"
            _commit_with_retry(conn)
            return {"decision": decision, "source_id": source_id, "applied": True, "language": language, "action": action}
        finally:
            conn.close()


def log_language_autoclean(kind: str, source_id: int, previous_language: str | None, new_language: str | None,
                           observed: list[str], tmdb_original_language: str | None) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("""INSERT INTO language_autoclean_log (kind, source_id, previous_language, new_language,
                                observed_languages, tmdb_original_language, applied_at) VALUES (?,?,?,?,?,?,?)""",
                         (kind, source_id, previous_language, new_language, json.dumps(observed), tmdb_original_language, _now()))
            _commit_with_retry(conn)
        finally:
            conn.close()


def list_language_autoclean_log(limit: int = 200) -> list[dict]:
    conn = _connect()
    try:
        # KNM: 2026-11-05 - include title/provider and an ISO time so the log is readable.
        rows = [dict(r) for r in conn.execute("""
            SELECT l.*,
                   CASE WHEN l.kind='movie' THEN m.name
                        ELSE s.name || ' S' || printf('%02d', e.season_number) || 'E' || printf('%02d', e.episode_number)
                             || CASE WHEN COALESCE(e.name,'')!='' THEN ' · ' || e.name ELSE '' END END AS title,
                   COALESCE(pm.name, pe.name) AS provider_name
            FROM language_autoclean_log l
            LEFT JOIN movie_sources ms ON l.kind='movie' AND ms.id=l.source_id
            LEFT JOIN movies m ON m.id=ms.movie_id
            LEFT JOIN providers pm ON pm.id=ms.provider_id
            LEFT JOIN episode_sources es ON l.kind='episode' AND es.id=l.source_id
            LEFT JOIN episodes e ON e.id=es.episode_id
            LEFT JOIN series s ON s.id=e.series_id
            LEFT JOIN providers pe ON pe.id=es.provider_id
            ORDER BY l.id DESC LIMIT ?""", (int(limit),)).fetchall()]
        for r in rows:
            try:
                r["applied_at_iso"] = datetime.datetime.fromtimestamp(float(r["applied_at"]), datetime.timezone.utc).isoformat(timespec="seconds")
            except (TypeError, ValueError):
                r["applied_at_iso"] = r["applied_at"]
        return rows
    finally:
        conn.close()


def revert_language_autoclean(log_id: int) -> bool:
    """Undo one auto-clean change; refuses if someone has changed the source since."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            log = conn.execute("SELECT * FROM language_autoclean_log WHERE id=?", (log_id,)).fetchone()
            if not log or log["reverted_at"]:
                return False
            table = "movie_sources" if log["kind"] == "movie" else "episode_sources"
            changed = conn.execute(
                f"""UPDATE {table} SET language=?, language_probe_decision=NULL, language_probe_decided_at=NULL
                    WHERE id=? AND language_probe_decision='approved' AND language IS ?""",
                (log["previous_language"], log["source_id"], log["new_language"])).rowcount
            if not changed:
                return False
            conn.execute("UPDATE language_autoclean_log SET reverted_at=? WHERE id=?", (_now(), log_id))
            _commit_with_retry(conn)
            return True
        finally:
            conn.close()


def get_movie_source_for_streaming(source_id: int) -> dict | None:
    """One specific movie_sources row, ready for _proxy_vod_stream — used by
    the per-source preview/play button, which forces exactly this provider's
    copy rather than the normal priority-order failover across all of them.
    Includes the parent movie's name/year/duration so the caller can build a
    title without a second lookup."""
    conn = _connect()
    try:
        row = conn.execute("""
        SELECT ms.id AS source_id, ms.provider_id, ms.provider_stream_id, ms.container_extension, ms.plex_rating_key, ms.local_file_path, ms.file_size_bytes,
               m.id AS movie_id, m.name AS movie_name, m.year AS movie_year, m.duration_secs AS duration_secs
        FROM movie_sources ms
        JOIN providers p ON p.id = ms.provider_id
        JOIN movies m ON m.id = ms.movie_id
        WHERE ms.id = ? AND p.is_active = 1
    """, (source_id,)).fetchone()
        conn.close()
        return dict(row) if row else None
    finally:
        conn.close()


def list_movie_sources_for_streaming(movie_id: int) -> list[dict]:
    """All active-provider sources for a movie, highest-priority-provider
    first (recency as tiebreak) — used by xc_server's stream proxy to fail
    over to another provider if the primary one is down. Unlike
    _BEST_SOURCE_CTE (metadata: one row only), this returns every candidate
    so the proxy can try them in order."""
    conn = _connect()
    try:
        lang_clause, lang_params = _enabled_languages_clause("ms.language")
        rows = conn.execute(f"""
        SELECT ms.id AS source_id, ms.provider_id, ms.provider_stream_id, ms.container_extension,
               ms.plex_rating_key, ms.local_file_path, ms.file_size_bytes, ms.consecutive_failures AS consecutive_failures,
               p.name AS provider_name
        FROM movie_sources ms
        JOIN providers p ON p.id = ms.provider_id
        WHERE ms.movie_id = ? AND p.is_active = 1
              AND {lang_clause}
        ORDER BY {_source_order_by('ms', 'p')}
    """, (movie_id, *lang_params)).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_movie_export_row_by_stream_id(export_stream_id: int) -> dict | None:
    conn = _connect()
    try:
        _, lang_params = _enabled_languages_clause("ms.language")
        row = conn.execute(_best_source_cte() + """
        SELECT
            m.id AS movie_id, m.name AS name, m.year AS year, m.genre AS genre,
            m.description AS description, m.duration_secs AS duration_secs, m.poster_url AS poster_url,
            m.cast_list AS cast_list, m.director AS director, m.country AS country,
            m.rating AS rating, m.release_date AS release_date, m.is_adult AS is_adult,
            m.tmdb_id AS tmdb_id, m.imdb_id AS imdb_id, m.trailer_key AS trailer_key,
            p.export_stream_id AS export_stream_id, p.name_suffix AS name_suffix,
            c.id AS category_id, c.name AS category_name,
            ms.provider_id AS provider_id, ms.provider_stream_id AS provider_stream_id,
            ms.container_extension AS container_extension, ms.bitrate AS bitrate
        FROM movie_category_placements p
        JOIN movies m ON m.id = p.movie_id
        JOIN categories c ON c.id = p.category_id AND c.is_active = 1
        LEFT JOIN best_source ms ON ms.movie_id = m.id AND ms.rn = 1
        WHERE p.export_stream_id = ? AND m.stream_blocked=0
        LIMIT 1
    """, (*lang_params, export_stream_id)).fetchone()
        conn.close()
        return dict(row) if row else None
    finally:
        conn.close()


# ── Series / Episodes ────────────────────────────────────────────────────────

def upsert_series(name: str, year: int | None = None, **fields) -> int:
    with _WRITE_LOCK:
        conn = _connect()
        try:

            def _insert(needs_review: int = 0) -> int:
                cols = ["name", "year", "needs_year_review", *fields.keys()]
                vals = [name, year, needs_review, *fields.values()]
                placeholders = ", ".join("?" for _ in cols)
                cur = conn.execute(
                    f"INSERT INTO series ({', '.join(cols)}, created_at) VALUES ({placeholders}, ?)",
                    (*vals, _now()),
                )
                return cur.lastrowid

            def _update(series_id: int) -> None:
                if fields:
                    sets = ", ".join(f"{k}=?" for k in fields)
                    conn.execute(f"UPDATE series SET {sets}, updated_at=? WHERE id=?", (*fields.values(), _now(), series_id))

            row = conn.execute("SELECT id FROM series WHERE name = ? AND year IS ?", (name, year)).fetchone()
            if row:
                series_id = row["id"]
                _update(series_id)
            elif year is None:
                # Same reasoning as upsert_movie above.
                candidates = conn.execute("SELECT id FROM series WHERE name = ?", (name,)).fetchall()
                if len(candidates) == 1:
                    series_id = candidates[0]["id"]
                    _update(series_id)
                else:
                    series_id = _insert(needs_review=1 if candidates else 0)
            else:
                series_id = _insert()

            _commit_with_retry(conn)
            conn.close()
            return series_id
        finally:
            conn.close()


def _series_filter_clause(
    search: str | None, category_id: int | None, provider_id: int | None = None, archived: bool = False, no_tmdb: bool = False,
    in_library: str | None = None,
) -> tuple[str, list]:
    where = ["s.review_excluded = ?"]
    params: list = [1 if archived else 0]
    if search:
        # Also matches s.raw_name -- see _movie_filter_clause's identical
        # comment. Series (unlike movies) have exactly one raw_name, not
        # one per source, since XC series don't carry a per-source stream_id
        # the way movies do (see bulk_import_series's docstring).
        where.append("(s.name LIKE ? OR s.raw_name LIKE ?)")
        params.append(f"%{search}%")
        params.append(f"%{search}%")
    if category_id is not None:
        where.append("s.id IN (SELECT series_id FROM series_category_placements WHERE category_id=?)")
        params.append(category_id)
    if provider_id is not None:
        # At least one episode actually sourced from this provider — not
        # import_provider_id, which only reflects whoever created the series
        # row and undercounts providers that later merged episodes in.
        where.append("""s.id IN (
            SELECT e.series_id FROM episode_sources es JOIN episodes e ON e.id = es.episode_id
            WHERE es.provider_id=?
        )""")
        params.append(provider_id)
    if no_tmdb:
        where.append("s.tmdb_id IS NULL")
    in_lib = _in_library_clause("s", "series", in_library)  # In Library filter
    if in_lib:
        where.append(in_lib)
    clause = f"WHERE {' AND '.join(where)}" if where else ""
    return clause, params


def list_series(
    limit: int = 50, offset: int = 0, search: str | None = None, category_id: int | None = None,
    provider_id: int | None = None, archived: bool = False, no_tmdb: bool = False,
    in_library: str | None = None,
) -> list[dict]:
    conn = _connect()
    try:
        clause, params = _series_filter_clause(search, category_id, provider_id, archived, no_tmdb, in_library)
        rows = conn.execute(
            f"""SELECT s.*, p.name AS import_provider_name FROM series s
            LEFT JOIN providers p ON p.id = s.import_provider_id
            {clause} ORDER BY s.name LIMIT ? OFFSET ?""",
            (*params, limit, offset),
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def count_series(
    search: str | None = None, category_id: int | None = None, provider_id: int | None = None, archived: bool = False, no_tmdb: bool = False,
    in_library: str | None = None,
) -> int:
    conn = _connect()
    try:
        clause, params = _series_filter_clause(search, category_id, provider_id, archived, no_tmdb, in_library)
        n = conn.execute(f"SELECT COUNT(*) c FROM series s {clause}", params).fetchone()["c"]
        conn.close()
        return n
    finally:
        conn.close()


def list_all_series_ids(
    search: str | None = None, category_id: int | None = None, provider_id: int | None = None, archived: bool = False, no_tmdb: bool = False,
    in_library: str | None = None,
) -> list[int]:
    conn = _connect()
    try:
        clause, params = _series_filter_clause(search, category_id, provider_id, archived, no_tmdb, in_library)
        rows = conn.execute(f"SELECT s.id FROM series s {clause}", params).fetchall()
        conn.close()
        return [r["id"] for r in rows]
    finally:
        conn.close()


def list_known_series_missing_year() -> list[dict]:
    """Known, non-adult TV identities whose provider omitted the year."""
    conn = _connect()
    try:
        rows = conn.execute("""
        SELECT id, tmdb_id FROM series
        WHERE tmdb_id IS NOT NULL AND TRIM(tmdb_id) <> ''
          AND year IS NULL AND is_adult=0 AND review_excluded=0
        ORDER BY id
    """).fetchall()
        conn.close()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def apply_series_tmdb_identity_batch(items: list[dict]) -> None:
    """Write provider-free TV identity results without marking episodes fresh."""
    if not items:
        return
    with _WRITE_LOCK:
        conn = _connect()
        try:
            for item in items:
                fields = item["fields"]
                sets = ", ".join(f"{key}=?" for key in fields)
                conn.execute(
                    f"UPDATE series SET {sets}, updated_at=? WHERE id=?",
                    (*fields.values(), _now(), item["series_id"]),
                )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def list_series_placements_for_ids(series_ids: list[int]) -> dict[int, list[dict]]:
    if not series_ids:
        return {}
    conn = _connect()
    try:
        placeholders = ",".join("?" for _ in series_ids)
        rows = conn.execute(f"""
        SELECT scp.*, c.name AS category_name FROM series_category_placements scp
        JOIN categories c ON c.id = scp.category_id
        WHERE scp.series_id IN ({placeholders})
        ORDER BY scp.id
    """, series_ids).fetchall()
        conn.close()
        grouped: dict[int, list[dict]] = {sid: [] for sid in series_ids}
        for r in rows:
            grouped[r["series_id"]].append(dict(r))
        return grouped
    finally:
        conn.close()


def episode_export_id(episode_id: int) -> int:
    return _EPISODE_EXPORT_BASE + episode_id


def list_episodes_for_series_ids(series_ids: list[int]) -> dict[int, list[dict]]:
    if not series_ids:
        return {}
    conn = _connect()
    try:
        placeholders = ",".join("?" for _ in series_ids)
        rows = conn.execute(
            f"SELECT * FROM episodes WHERE series_id IN ({placeholders}) ORDER BY season_number, episode_number",
            series_ids,
        ).fetchall()
        conn.close()
        grouped: dict[int, list[dict]] = {sid: [] for sid in series_ids}
        for r in rows:
            d = dict(r)
            d["export_episode_id"] = episode_export_id(d["id"])
            grouped[r["series_id"]].append(d)
        return grouped
    finally:
        conn.close()


def get_series(series_id: int) -> dict | None:
    conn = _connect()
    try:
        row = conn.execute(
            """SELECT s.*, p.name AS import_provider_name FROM series s
           LEFT JOIN providers p ON p.id = s.import_provider_id
           WHERE s.id=?""",
            (series_id,),
        ).fetchone()
        conn.close()
        return dict(row) if row else None
    finally:
        conn.close()


def get_series_by_name_year(name: str, year: int | None) -> dict | None:
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM series WHERE name=? AND year IS ?", (name, year)).fetchone()
        conn.close()
        return dict(row) if row else None
    finally:
        conn.close()


def series_needs_enrichment(series_id: int) -> bool:
    series = get_series(series_id)
    if not series:
        return False
    # Detail metadata is now captured for free on every bulk import (see
    # bulk_import_series) for any provider that sends it, so the only thing
    # left for enrich_series to actually do is discover episodes via
    # get_series_info -- gate on the provider's own last_modified instead of
    # a blind TTL wherever it's available: only worth that call again if
    # episodes have never been fetched, or the provider says something
    # changed since the last time they were.
    provider_lm = series.get("provider_last_modified")
    if provider_lm:
        if series.get("episodes_synced_last_modified") != provider_lm:
            return True
    # Provider doesn't send last_modified at all -- fall back to the TTL check,
    # backed off while re-fetches keep finding no new episodes (an ended show
    # settles to the longest interval quickly; any new episode resets it).
    elif _is_stale(series.get("last_enriched_at"), series.get("enrich_stable_count")):
        return True
    # A source whose episodes were never fetched (e.g. a second provider that
    # started carrying an already-synced series) is due regardless of the
    # series-level verdict above.
    return _series_has_unfetched_source(series_id)


def _series_has_unfetched_source(series_id: int) -> bool:
    """A source that failed within the last TTL isn't retried yet, so a dead
    provider can't make its series permanently 'due'."""
    retry_before = time.time() - get_enrichment_ttl_seconds()
    conn = _connect()
    try:
        try:
            row = conn.execute(
                "SELECT 1 FROM series_sources WHERE series_id=? AND episodes_last_enriched_at IS NULL "
                "AND (last_failed_at IS NULL OR CAST(last_failed_at AS REAL) < ?) LIMIT 1",
                (series_id, retry_before),
            ).fetchone()
        finally:
            conn.close()
        return row is not None
    finally:
        conn.close()


def set_series_enrich_stable(series_id: int, unchanged: bool) -> None:
    """After a fetch: +1 when it found no new episodes, else reset to 0."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                "UPDATE series SET enrich_stable_count = CASE WHEN ? THEN enrich_stable_count + 1 ELSE 0 END WHERE id=?",
                (1 if unchanged else 0, series_id),
            )
            _commit_with_retry(conn)
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()


def list_episode_keys(series_id: int, provider_id: int) -> set[tuple[int, int]]:
    """(season, episode) pairs this provider already has a source for."""
    conn = _connect()
    try:
        try:
            rows = conn.execute(
                "SELECT e.season_number, e.episode_number FROM episodes e "
                "JOIN episode_sources es ON es.episode_id=e.id "
                "WHERE e.series_id=? AND es.provider_id=?",
                (series_id, provider_id),
            ).fetchall()
        finally:
            conn.close()
        return {(r["season_number"], r["episode_number"]) for r in rows}
    finally:
        conn.close()


def set_series_enrichment(series_id: int, **fields) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            fields["last_enriched_at"] = _now()
            sets = ", ".join(f"{k}=?" for k in fields)
            conn.execute(f"UPDATE series SET {sets} WHERE id=?", (*fields.values(), series_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def list_series_sources(series_id: int) -> list[dict]:
    """Every provider recorded as carrying this series -- enrich_series
    loops over this instead of only ever calling back to
    series.import_provider_id, the single legacy "primary provider" column.
    Ordered by id so a series' original/longest-known source is tried
    first, an arbitrary but stable tie-break."""
    conn = _connect()
    try:
        rows = conn.execute(
            """SELECT ss.*, p.name AS provider_name, p.is_active AS provider_is_active FROM series_sources ss
           JOIN providers p ON p.id = ss.provider_id
           WHERE ss.series_id=? ORDER BY ss.id""",
            (series_id,),
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def series_source_needs_enrichment(source: dict, series_due: bool = False) -> bool:
    """Per-source episode-discovery gate. series_due: the series-level gate
    (series_needs_enrichment) already said this series is due -- a provider-
    reported change or a TTL pass -- so every source is refetched. Without
    this the per-source gate below blocked every refetch once a source's
    episodes had been fetched once (vod_manager-v30).

    Deliberately reads episodes_last_enriched_at, NOT last_seen_at --
    last_seen_at is also stamped by bulk_import_series's cheap catalog-list
    refresh (no episode data), which runs far more often than a full bulk
    enrich and would otherwise make a never-actually-fetched source look
    fresh forever. See episodes_last_enriched_at's migration comment."""
    return series_due or not source.get("episodes_last_enriched_at")


def has_pending_series_source_enrichment(provider_id: int) -> bool:
    """Whether a provider has episode discovery work for pending ingestion.

    Source-scoped: a canonical series may have sources from several
    providers, but only a source whose episodes were never discovered
    should consume an automatic enrichment lane."""
    # KNM: 2026-10-06 -- skip sources in a disabled playback language: playback
    # filters them out, so fetching their episode lists only spent provider calls.
    lang_clause, lang_params = _enabled_languages_clause("ss.language")
    conn = _connect()
    try:
        row = conn.execute(f"""
        SELECT 1
        FROM series_sources ss
        JOIN series s ON s.id=ss.series_id
        WHERE ss.provider_id=?
          AND ss.episodes_last_enriched_at IS NULL
          AND s.review_excluded=0
          AND {lang_clause}
        LIMIT 1
    """, (provider_id, *lang_params)).fetchone()
        conn.close()
        return row is not None
    finally:
        conn.close()


_SERIES_SOURCE_RETRY_COOLDOWN = 24 * 60 * 60


def list_pending_series_sources(
    provider_id: int | None = None, limit: int | None = None,
) -> list[dict]:
    """Lists unprocessed episode-discovery sources, not just canonical series.

    A canonical series can retain several source variants from one provider.
    Automatic intake visits every unstamped source, clean sources first. A
    source that recently failed is held for 24 hours so one broken listing
    cannot consume every scheduled batch."""
    conn = _connect()
    try:
        provider_clause = ""
        params: tuple = ()
        if provider_id is not None:
            provider_clause = "AND ss.provider_id=?"
            params = (provider_id,)
        params = (time.time() - _SERIES_SOURCE_RETRY_COOLDOWN, *params)
        limit_clause = " LIMIT ?" if limit is not None else ""
        if limit is not None:
            params = (*params, max(1, int(limit)))
        # KNM: 2026-10-06 -- same disabled-language gate as has_pending_series_source_enrichment.
        lang_clause, lang_params = _enabled_languages_clause("ss.language")
        params = (*lang_params, *params)
        rows = conn.execute(f"""
        SELECT ss.id, ss.series_id, ss.provider_id
        FROM series_sources ss
        JOIN series s ON s.id=ss.series_id
        WHERE ss.episodes_last_enriched_at IS NULL
          AND s.review_excluded=0
          AND {lang_clause}
          AND (ss.consecutive_failures=0 OR ss.last_failed_at IS NULL OR CAST(ss.last_failed_at AS REAL) < ?)
          {provider_clause}
        ORDER BY (ss.consecutive_failures > 0), CAST(ss.last_failed_at AS REAL), ss.id
        {limit_clause}
    """, params).fetchall()
        conn.close()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def set_series_source_enrichment(series_id: int, provider_id: int, provider_series_id: str) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                "UPDATE series_sources SET last_seen_at=?, episodes_last_enriched_at=?, "
                "consecutive_failures=0, last_failed_at=NULL "
                "WHERE series_id=? AND provider_id=? AND provider_series_id=?",
                (_now(), _now(), series_id, provider_id, provider_series_id),
            )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def record_series_source_failure(series_id: int, provider_id: int, provider_series_id: str) -> None:
    """Mirrors movie_sources/episode_sources' identically-purposed
    consecutive_failures/last_failed_at columns -- called when a provider's
    get_series_info call fails for this series, so a provider that's
    consistently broken for this series doesn't get retried every single
    enrichment pass forever, without a human ever seeing it happened."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                "UPDATE series_sources SET consecutive_failures=consecutive_failures+1, last_failed_at=? "
                "WHERE series_id=? AND provider_id=? AND provider_series_id=?",
                (_now(), series_id, provider_id, provider_series_id),
            )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def backfill_series_sources() -> int:
    """One-time migration helper: every existing series with a legacy
    import_provider_id/import_provider_series_id but no matching
    series_sources row yet gets one created from those columns, so nothing
    already-imported regresses the moment enrich_series switches from
    reading series.import_provider_id directly to reading series_sources
    instead. Safe to call more than once -- INSERT OR IGNORE against the
    same UNIQUE(provider_id, provider_series_id) constraint series_sources
    already enforces."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            now = _now()
            cur = conn.execute(
                """INSERT OR IGNORE INTO series_sources
                   (series_id, provider_id, provider_series_id, provider_category_name, raw_name, added_at, last_seen_at)
               SELECT id, import_provider_id, import_provider_series_id, provider_category_name, raw_name, ?, ?
               FROM series
               WHERE import_provider_id IS NOT NULL AND import_provider_series_id IS NOT NULL""",
                (now, now),
            )
            inserted = cur.rowcount
            _commit_with_retry(conn)
            conn.close()
            return inserted
        finally:
            conn.close()


def get_episode(episode_id: int) -> dict | None:
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM episodes WHERE id=?", (episode_id,)).fetchone()
        conn.close()
        return dict(row) if row else None
    finally:
        conn.close()


def _add_episode_row(conn: sqlite3.Connection, series_id: int, season_number: int, episode_number: int, name: str, **fields) -> int:
    """The actual find-or-upsert SQL for one episode, against an already-open
    connection -- no lock/connect/commit/close of its own, so a caller
    writing many episodes for one series (see enrich_series_episodes_batch)
    can hold a single connection/transaction across the whole series instead
    of paying a fresh connection + WAL fsync per episode. add_episode wraps
    this with its own lock/connect/commit for one-off single-episode callers."""
    # KNM: 2026-11-12 -- air_date only ever fills a NULL; a stored date is never replaced.
    air_date = normalize_air_date(fields.pop("air_date", None))
    row = conn.execute(
        "SELECT id, name_locked FROM episodes WHERE series_id=? AND season_number=? AND episode_number=?",
        (series_id, season_number, episode_number),
    ).fetchone()
    if row:
        episode_id = row["id"]
        if not row["name_locked"]:
            fields["name"] = name
        sets = ", ".join(f"{k}=?" for k in fields)
        conn.execute(f"UPDATE episodes SET {sets}, updated_at=? WHERE id=?", (*fields.values(), _now(), episode_id))
        if air_date:
            conn.execute(
                "UPDATE episodes SET air_date=? WHERE id=? AND (air_date IS NULL OR air_date='')",
                (air_date, episode_id),
            )
    else:
        if air_date:
            fields["air_date"] = air_date
        cols = ["series_id", "season_number", "episode_number", "name", *fields.keys()]
        vals = [series_id, season_number, episode_number, name, *fields.values()]
        placeholders = ", ".join("?" for _ in cols)
        cur = conn.execute(
            f"INSERT INTO episodes ({', '.join(cols)}, created_at) VALUES ({placeholders}, ?)",
            (*vals, _now()),
        )
        episode_id = cur.lastrowid
    return episode_id



# KNM: 2026-11-12 -- episode air dates and fill-only release dates (never overwrite a stored value).
_AIR_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:$|[T ])")


def normalize_air_date(value) -> str | None:
    """ISO YYYY-MM-DD from a provider/TMDB date string, or None when it is
    empty, not ISO-shaped, or not a real calendar date."""
    if not isinstance(value, str):
        return None
    m = _AIR_DATE_RE.match(value.strip())
    if not m:
        return None
    try:
        datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"


def count_episodes_missing_air_date(series_id: int) -> int:
    conn = _connect()
    try:
        return conn.execute(
            "SELECT COUNT(*) c FROM episodes WHERE series_id=? AND (air_date IS NULL OR air_date='')",
            (series_id,),
        ).fetchone()["c"]
    finally:
        conn.close()


# GH #82 -- episode still images (TMDB still_path) are filled together with air dates: they come
# from the same TMDB season data, fill-only, never replacing a stored value.
_STILL_PATH_RE = re.compile(r"^/[A-Za-z0-9_.\-]{1,200}$")


def normalize_still_path(value) -> str | None:
    """A TMDB image path like "/abc123.jpg", or None when empty or not path-shaped."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if _STILL_PATH_RE.match(value) else None


def count_episodes_missing_still(series_id: int) -> int:
    conn = _connect()
    try:
        return conn.execute(
            "SELECT COUNT(*) c FROM episodes WHERE series_id=? AND (still_path IS NULL OR still_path='')",
            (series_id,),
        ).fetchone()["c"]
    finally:
        conn.close()


def fill_episode_stills(series_id: int, stills: dict[tuple[int, int], str]) -> int:
    """Sets still_path on this series' episodes that have none, matched by
    (season, episode). Returns how many were filled."""
    valid = {k: p for k, v in stills.items() if (p := normalize_still_path(v))}
    if not valid:
        return 0
    with _WRITE_LOCK:
        conn = _connect()
        try:
            n = 0
            for (season, episode), path in valid.items():
                n += conn.execute(
                    "UPDATE episodes SET still_path=? WHERE series_id=? AND season_number=? AND episode_number=? "
                    "AND (still_path IS NULL OR still_path='')",
                    (path, series_id, season, episode),
                ).rowcount
            _commit_with_retry(conn)
            return n
        finally:
            conn.close()


# KNM: 2026-11-19 -- series the one-time air date backfill should visit: numeric TMDB id
# and at least one episode with no air date (or, GH #82, no still image). Series with
# missing data but no usable TMDB id are only counted (nothing local or TMDB-side can fill them).
_TMDB_ID_IS_NUMERIC = "s.tmdb_id GLOB '[0-9]*' AND s.tmdb_id NOT GLOB '*[^0-9]*'"
_EPISODE_MISSING_DATE_OR_STILL = (
    "(e.air_date IS NULL OR e.air_date='' OR e.still_path IS NULL OR e.still_path='')"
)


def list_series_ids_missing_air_dates() -> list[int]:
    conn = _connect()
    try:
        rows = conn.execute(
            f"SELECT s.id FROM series s WHERE {_TMDB_ID_IS_NUMERIC} AND EXISTS ("
            f"SELECT 1 FROM episodes e WHERE e.series_id=s.id AND {_EPISODE_MISSING_DATE_OR_STILL}) "
            "ORDER BY s.id"
        ).fetchall()
        return [r["id"] for r in rows]
    finally:
        conn.close()


def count_series_missing_air_dates_without_tmdb_id() -> int:
    conn = _connect()
    try:
        return conn.execute(
            f"SELECT COUNT(*) c FROM series s WHERE NOT (s.tmdb_id IS NOT NULL AND {_TMDB_ID_IS_NUMERIC}) AND EXISTS ("
            f"SELECT 1 FROM episodes e WHERE e.series_id=s.id AND {_EPISODE_MISSING_DATE_OR_STILL})"
        ).fetchone()["c"]
    finally:
        conn.close()


def fill_episode_air_dates(series_id: int, dates: dict[tuple[int, int], str]) -> int:
    """Sets air_date on this series' episodes that have none, matched by
    (season, episode). Returns how many were filled."""
    valid = {k: d for k, v in dates.items() if (d := normalize_air_date(v))}
    if not valid:
        return 0
    with _WRITE_LOCK:
        conn = _connect()
        try:
            n = 0
            for (season, episode), date in valid.items():
                n += conn.execute(
                    "UPDATE episodes SET air_date=? WHERE series_id=? AND season_number=? AND episode_number=? "
                    "AND (air_date IS NULL OR air_date='')",
                    (date, series_id, season, episode),
                ).rowcount
            _commit_with_retry(conn)
            return n
        finally:
            conn.close()


def fill_missing_release_date(kind: str, item_id: int, date: str | None) -> bool:
    """Sets movies/series.release_date only when it is empty. True if written."""
    table = {"movie": "movies", "series": "series"}[kind]
    value = normalize_air_date(date)
    if not value:
        return False
    with _WRITE_LOCK:
        conn = _connect()
        try:
            changed = conn.execute(
                f"UPDATE {table} SET release_date=? WHERE id=? AND (release_date IS NULL OR TRIM(release_date)='')",
                (value, item_id),
            ).rowcount
            _commit_with_retry(conn)
            return bool(changed)
        finally:
            conn.close()


def add_episode(series_id: int, season_number: int, episode_number: int, name: str, **fields) -> int:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            episode_id = _add_episode_row(conn, series_id, season_number, episode_number, name, **fields)
            _commit_with_retry(conn)
            conn.close()
            return episode_id
        finally:
            conn.close()


def list_episodes(series_id: int) -> list[dict]:
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT * FROM episodes WHERE series_id=? ORDER BY season_number, episode_number", (series_id,)
        ).fetchall()
        conn.close()
        episodes = [dict(r) for r in rows]
        for e in episodes:
            e["export_episode_id"] = episode_export_id(e["id"])
        return episodes
    finally:
        conn.close()


def list_episode_sources_for_episode_ids(episode_ids: list[int]) -> dict[int, list[dict]]:
    """Bulk equivalent of a single-episode source lookup — mirrors
    list_movie_sources_for_ids, which movies already had and episodes never
    did (there was previously no way to see which provider an episode's
    file actually comes from)."""
    if not episode_ids:
        return {}
    conn = _connect()
    try:
        placeholders = ",".join("?" for _ in episode_ids)
        rows = conn.execute(f"""
        SELECT es.*, p.name AS provider_name FROM episode_sources es
        JOIN providers p ON p.id = es.provider_id
        WHERE es.episode_id IN ({placeholders})
        ORDER BY p.name
    """, episode_ids).fetchall()
        conn.close()
        grouped: dict[int, list[dict]] = {eid: [] for eid in episode_ids}
        for r in rows:
            grouped[r["episode_id"]].append(dict(r))
        return grouped
    finally:
        conn.close()


def add_episode_source(
    episode_id: int, provider_id: int, provider_stream_id: str, container_extension: str = "mp4",
    file_size_bytes: int | None = None, local_file_path: str | None = None, raw_name: str | None = None,
    provider_category_name: str | None = None,
) -> int:
    """See add_movie_source's docstring -- file_size_bytes/local_file_path
    are download-backfill-only, null for every other caller. Returns the
    source row's own id (a plain SELECT after the upsert, since lastrowid
    isn't reliable across the ON CONFLICT DO UPDATE branch) -- needed by
    callers that set a per-source field afterward, e.g. vod_importer.
    enrich_series stamping bitrate onto the row this specific get_series_info
    call was actually about.

    provider_category_name: real bug found live 2026-07-29 -- this parameter
    didn't exist at all until now, so evaluate_smart_category's
    provider_category rule field (and auto-create-categories) had literally
    no series-side data to ever match against, for any provider. XC only
    reports category at the series level, not per-episode (see
    vod_importer.enrich_series, which reads it back off the series row --
    bulk_import_series is what stamps it there, since episodes aren't known
    yet at that earlier, cheap bulk-list stage).

    language: derived from raw_name via _source_language so the row is
    playback/export-filterable by config.get_enabled_languages() as soon as
    it's written, not only after a manual backfill run."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            source_id = _add_episode_source_row(
                conn, episode_id, provider_id, provider_stream_id, container_extension,
                file_size_bytes=file_size_bytes, local_file_path=local_file_path, raw_name=raw_name,
                provider_category_name=provider_category_name,
            )
            _commit_with_retry(conn)
            conn.close()
            return source_id
        finally:
            conn.close()


def _add_episode_source_row(
    conn: sqlite3.Connection, episode_id: int, provider_id: int, provider_stream_id: str, container_extension: str = "mp4",
    file_size_bytes: int | None = None, local_file_path: str | None = None, raw_name: str | None = None,
    provider_category_name: str | None = None, bitrate: int | None = None,
) -> int:
    """The actual upsert SQL for one episode source, against an already-open
    connection -- see _add_episode_row's docstring for why (same reasoning,
    same caller: enrich_series_episodes_batch). bitrate folds
    set_episode_source_bitrate's separate UPDATE into this same INSERT when
    given, saving a third per-episode write on top of the two this already
    collapses episode+source into. add_episode_source wraps this with its own
    lock/connect/commit for one-off single-source callers."""
    conn.execute(
        """INSERT INTO episode_sources (episode_id, provider_id, provider_stream_id, container_extension, file_size_bytes, local_file_path, raw_name, provider_category_name, bitrate, language, added_at, last_seen_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(provider_id, provider_stream_id) DO UPDATE SET
               episode_id=excluded.episode_id, last_seen_at=excluded.last_seen_at,
               file_size_bytes=COALESCE(excluded.file_size_bytes, episode_sources.file_size_bytes),
               local_file_path=COALESCE(excluded.local_file_path, episode_sources.local_file_path),
               raw_name=excluded.raw_name,
               provider_category_name=excluded.provider_category_name,
               bitrate=COALESCE(excluded.bitrate, episode_sources.bitrate),
               language=CASE WHEN episode_sources.language_probe_decision='approved' THEN episode_sources.language ELSE excluded.language END""",
        (episode_id, provider_id, provider_stream_id, container_extension, file_size_bytes, local_file_path, raw_name, provider_category_name, bitrate, _source_language(raw_name, provider_category_name), _now(), _now()),
    )
    return conn.execute(
        "SELECT id FROM episode_sources WHERE provider_id=? AND provider_stream_id=?",
        (provider_id, provider_stream_id),
    ).fetchone()["id"]


def enrich_series_episodes_batch(series_id: int, provider_id: int, episodes: list[dict]) -> None:
    """Writes every episode from one enrich_series/get_series_info call for
    `series_id` under a single connection/lock/commit, instead of
    vod_importer.enrich_series's old per-episode add_episode +
    add_episode_source (+ conditional set_episode_source_bitrate) calls,
    which each independently acquired _WRITE_LOCK, opened a connection, and
    did a full fsync-backed commit -- a 20-episode series was up to 40
    separately-locked, separately-fsynced writes, contended against every
    other concurrently-enriching series' own episode writes through the same
    lock (bulk_enrich_all's series concurrency is 8).

    One held connection + one _item_savepoint per episode (so one malformed
    episode's bad season/episode number or missing stream id can't lose the
    rest of the series -- same isolation add_episode/add_episode_source used
    to get for free by being separate calls) + one _commit_with_retry at the
    end preserves the same per-episode upsert correctness while paying the
    lock-acquisition and fsync cost once per series instead of once per
    episode.

    `episodes` is a list of dicts with the same shape enrich_series already
    builds per episode: season_number, episode_number, name, description,
    duration_secs, provider_stream_id, container_extension, raw_name,
    provider_category_name, bitrate (all but season_number/episode_number/
    name/provider_stream_id optional, default None)."""
    if not episodes:
        return
    with _WRITE_LOCK:
        conn = _connect()
        try:
            for ep in episodes:
                try:
                    with _item_savepoint(conn):
                        episode_id = _add_episode_row(
                            conn, series_id, ep["season_number"], ep["episode_number"], ep["name"],
                            description=ep.get("description"), duration_secs=ep.get("duration_secs"),
                            air_date=ep.get("air_date"),
                        )
                        _add_episode_source_row(
                            conn, episode_id, provider_id, ep["provider_stream_id"],
                            ep.get("container_extension") or "mp4",
                            raw_name=ep.get("raw_name"),
                            provider_category_name=ep.get("provider_category_name"),
                            bitrate=ep.get("bitrate"),
                        )
                except Exception as exc:
                    logger.warning(
                        "[enrich_series_episodes_batch] skipped episode series_id=%s s%re%r: %s",
                        series_id, ep.get("season_number"), ep.get("episode_number"), exc,
                    )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def delete_series(series_id: int) -> None:
    """Hard delete -- only for genuine orphans (zero episode sources across
    the whole series). Same reasoning as delete_movie: a series with any
    active episode source still exists at that provider, so the next
    catalog sync just re-imports it fresh with none of its archived/
    category state carried over. Archive is the durable way to hide
    something that's still provider-backed. episodes cascade via FK, which
    in turn cascades episode_sources; series_category_placements cascade
    off series directly."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            source_count = conn.execute("""
            SELECT COUNT(*) c FROM episode_sources es
            JOIN episodes e ON e.id = es.episode_id
            WHERE e.series_id=?
        """, (series_id,)).fetchone()["c"]
            if source_count > 0:
                conn.close()
                raise ValueError(
                    f"Can't delete a series with {source_count} active episode source(s) -- the next catalog sync "
                    "would just re-import it fresh, with none of its archived/category state carried over. Archive "
                    "it instead; only sourceless orphans (see Orphan Checker) can be deleted."
                )
            conn.execute("DELETE FROM series WHERE id=?", (series_id,))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_series_adult(series_id: int, is_adult: bool) -> None:
    """Manual override — also stamps is_adult_manual so future auto-detection
    passes (see resync_adult_flags) never silently revert this."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                "UPDATE series SET is_adult=?, is_adult_manual=1, updated_at=? WHERE id=?",
                (int(is_adult), _now(), series_id),
            )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def delete_episode_source(episode_id: int, source_id: int) -> None:
    """Episode counterpart to delete_movie_source -- see its docstring for
    why this now also deletes the underlying file from disk, and why this
    isn't reference-counted against portal owners the way
    remove_episode_library_owner is."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            row = conn.execute("SELECT local_file_path FROM episode_sources WHERE id=? AND episode_id=?", (source_id, episode_id)).fetchone()
            file_path = None
            if row and row["local_file_path"]:
                other_ref = conn.execute(
                    """SELECT 1 FROM episode_sources WHERE local_file_path=? AND id!=?
                   UNION SELECT 1 FROM movie_sources WHERE local_file_path=? LIMIT 1""",
                    (row["local_file_path"], source_id, row["local_file_path"]),
                ).fetchone()
                if not other_ref:
                    file_path = row["local_file_path"]
            conn.execute("DELETE FROM episode_sources WHERE id=? AND episode_id=?", (source_id, episode_id))
            episode_row = conn.execute("SELECT series_id FROM episodes WHERE id=?", (episode_id,)).fetchone()
            _purge_if_sourceless_episode(conn, episode_id)
            if episode_row:
                _purge_if_sourceless_series(conn, episode_row["series_id"])
            _commit_with_retry(conn)
            conn.close()
            _delete_file_if_present(file_path)
        finally:
            conn.close()


def move_episode_source(source_id: int, episode_id: int, target_series_id: int, season_number: int, episode_number: int, name: str) -> int:
    """Re-points one mismatched source at the episode it actually belongs to
    -- movie_sources' move_movie_source, episode edition. The target episode
    is found-or-created on target_series_id via add_episode (a title
    collision can just as easily land on a season/episode slot the correct
    series hasn't been given a row for yet, e.g. if this was the only
    source anyone had imported for it). Returns the target episode's id."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            if not conn.execute("SELECT 1 FROM series WHERE id=?", (target_series_id,)).fetchone():
                conn.close()
                raise ValueError(f"target series {target_series_id} not found")
            conn.close()
            target_episode_id = add_episode(target_series_id, season_number, episode_number, name)

            conn = _connect()
            try:
                old_episode_row = conn.execute("SELECT series_id FROM episodes WHERE id=?", (episode_id,)).fetchone()
                conn.execute("UPDATE episode_sources SET episode_id=? WHERE id=? AND episode_id=?", (target_episode_id, source_id, episode_id))
                _purge_if_sourceless_episode(conn, episode_id)
                if old_episode_row:
                    _purge_if_sourceless_series(conn, old_episode_row["series_id"])
                _commit_with_retry(conn)
                conn.close()
                return target_episode_id
            finally:
                conn.close()
        finally:
            conn.close()


def list_failing_episode_sources_for_series(series_id: int, min_failures: int = 1) -> list[dict]:
    """Surfaces the exact pattern a healthy-looking series can hide: one
    provider whose copies are almost all broken never shows up as an
    outright failure if a second, healthier provider covers the same
    episodes -- fallback succeeds, so vod_stream_failures never sees it (see
    record_source_failure). Grouping by provider here is what lets an admin
    spot "Mega-OTT's copies of this show are all dead" at a glance instead
    of noticing it one broken episode at a time."""
    conn = _connect()
    try:
        rows = conn.execute("""
        SELECT es.id AS source_id, es.provider_id, p.name AS provider_name,
               es.episode_id, e.season_number, e.episode_number,
               es.consecutive_failures, es.last_failed_at
        FROM episode_sources es
        JOIN episodes e ON e.id = es.episode_id
        JOIN providers p ON p.id = es.provider_id
        WHERE e.series_id = ? AND es.consecutive_failures >= ?
        ORDER BY p.name, e.season_number, e.episode_number
    """, (series_id, min_failures)).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def remove_provider_sources_from_series(series_id: int, provider_id: int) -> int:
    """Bulk version of delete_episode_source for the fix list_failing_episode_sources_for_series
    exists to enable: once a provider's copies of a series are confirmed
    dead, removing them one episode at a time is real toil for a 20+
    episode season. Same file-cleanup and sourceless-purge behavior as the
    single-source delete, just looped. Returns the number of sources
    removed."""
    conn = _connect()
    try:
        rows = conn.execute("""
        SELECT es.id AS source_id, es.episode_id, es.local_file_path
        FROM episode_sources es JOIN episodes e ON e.id = es.episode_id
        WHERE e.series_id = ? AND es.provider_id = ?
    """, (series_id, provider_id)).fetchall()
        conn.close()
        for row in rows:
            delete_episode_source(row["episode_id"], row["source_id"])
        return len(rows)
    finally:
        conn.close()


def list_series_placements_for_category(category_id: int) -> list[dict]:
    """See list_movie_placements_for_category's identical docstring -- same reasoning."""
    conn = _connect()
    try:
        rows = conn.execute("SELECT series_id FROM series_category_placements WHERE category_id=?", (category_id,)).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def remove_series_from_category(series_id: int, category_id: int) -> None:
    remove_items_from_category("series", [series_id], category_id)


def remove_series_from_all_categories(series_id: int) -> None:
    """See remove_movie_from_all_categories -- same reasoning, series side."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("DELETE FROM series_category_placements WHERE series_id=?", (series_id,))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def place_series_in_category(series_id: int, category_id: int) -> int:
    clear_category_exclusions(category_id, "series", [series_id])
    return _place_series_in_category(series_id, category_id)


def _place_series_in_category(series_id: int, category_id: int) -> int:
    """Same virtual-file mechanism as place_movie_in_category, scoped to series."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            flagged = conn.execute("SELECT needs_year_review, review_excluded FROM series WHERE id=?", (series_id,)).fetchone()
            if flagged and flagged["needs_year_review"]:
                conn.close()
                raise ValueError(f"series {series_id} needs year review before it can be placed in a category")
            if flagged and flagged["review_excluded"]:
                # See place_movie_in_category's identical guard/comment.
                conn.close()
                raise ValueError(f"series {series_id} is archived and cannot be placed in a category")
            existing = conn.execute(
                "SELECT export_series_id FROM series_category_placements WHERE series_id=? AND category_id=?",
                (series_id, category_id),
            ).fetchone()
            if existing:
                conn.close()
                return existing["export_series_id"]

            placement_count = conn.execute(
                "SELECT COUNT(*) c FROM series_category_placements WHERE series_id=?", (series_id,)
            ).fetchone()["c"]
            name_suffix = _ZW_MARKER * placement_count

            # See place_movie_in_category's matching comment -- same race, same fix.
            conn.isolation_level = None
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT COALESCE(MAX(export_series_id), ?) m FROM series_category_placements",
                    (_SERIES_EXPORT_BASE - 1,),
                ).fetchone()
                export_series_id = max(row["m"] + 1, _SERIES_EXPORT_BASE)

                conn.execute(
                    "INSERT INTO series_category_placements (series_id, category_id, export_series_id, name_suffix) VALUES (?,?,?,?)",
                    (series_id, category_id, export_series_id, name_suffix),
                )
                _commit_with_retry(conn)
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
            return export_series_id
        finally:
            conn.close()


def bulk_place_series_in_category(series_ids: list[int], category_id: int, respect_exclusions: bool = False) -> int:
    """Batch equivalent of place_series_in_category — see bulk_place_movies_in_category
    (including the _chunked rationale and why this holds _WRITE_LOCK for the
    whole call)."""
    if not series_ids:
        return 0
    with _WRITE_LOCK:
        conn = _connect()
        try:
            already: set[int] = set()
            for chunk in _chunked(series_ids):
                placeholders = ",".join("?" for _ in chunk)
                already.update(r["series_id"] for r in conn.execute(
                    f"SELECT series_id FROM series_category_placements WHERE category_id=? AND series_id IN ({placeholders})",
                    (category_id, *chunk),
                ).fetchall())
            flagged: set[int] = set()
            for chunk in _chunked(series_ids):
                placeholders = ",".join("?" for _ in chunk)
                flagged.update(r["id"] for r in conn.execute(
                    f"SELECT id FROM series WHERE needs_year_review=1 AND id IN ({placeholders})", chunk,
                ).fetchall())
            if flagged:
                logger.info("[vod_db] skipping %d series still needing year review for category=%s", len(flagged), category_id)
            if respect_exclusions:
                already |= _excluded_ids(conn, "series", category_id, series_ids)
            to_place = [sid for sid in series_ids if sid not in already and sid not in flagged]
            # A row can be merged away/deleted between the caller's evaluation and this
            # call (merges also hold _WRITE_LOCK, so none can slip in from here on); an
            # insert for a vanished id raised FOREIGN KEY failed and left this connection's
            # write transaction open (vod_manager-p7h).
            existing: set[int] = set()
            for chunk in _chunked(to_place):
                placeholders = ",".join("?" for _ in chunk)
                existing.update(r["id"] for r in conn.execute(
                    f"SELECT id FROM series WHERE id IN ({placeholders})", chunk,
                ).fetchall())
            to_place = [sid for sid in to_place if sid in existing]
            if not to_place:
                conn.close()
                return 0

            counts: dict[int, int] = {}
            for chunk in _chunked(to_place):
                placeholders = ",".join("?" for _ in chunk)
                for r in conn.execute(
                    f"SELECT series_id, COUNT(*) c FROM series_category_placements WHERE series_id IN ({placeholders}) GROUP BY series_id",
                    chunk,
                ).fetchall():
                    counts[r["series_id"]] = r["c"]

            row = conn.execute(
                "SELECT COALESCE(MAX(export_series_id), ?) m FROM series_category_placements",
                (_SERIES_EXPORT_BASE - 1,),
            ).fetchone()
            next_id = max(row["m"] + 1, _SERIES_EXPORT_BASE)

            rows = []
            for sid in to_place:
                name_suffix = _ZW_MARKER * counts.get(sid, 0)
                rows.append((sid, category_id, next_id, name_suffix))
                next_id += 1

            conn.executemany(
                "INSERT INTO series_category_placements (series_id, category_id, export_series_id, name_suffix) VALUES (?,?,?,?)",
                rows,
            )
            _commit_with_retry(conn)
            conn.close()
            return len(rows)
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()


def get_series_export_rows() -> list[dict]:
    """One row per (series, category placement) for the XC get_series export."""
    conn = _connect()
    try:
        rows = conn.execute("""
        SELECT
            s.id AS series_id, s.name AS name, s.year AS year, s.genre AS genre,
            s.description AS description, s.poster_url AS poster_url,
            s.cast_list AS cast_list, s.director AS director, s.country AS country,
            s.rating AS rating, s.release_date AS release_date,
            s.tmdb_id AS tmdb_id, s.imdb_id AS imdb_id, s.trailer_key AS trailer_key,
            p.export_series_id AS export_series_id, p.name_suffix AS name_suffix,
            c.id AS category_id, c.name AS category_name
        FROM series_category_placements p
        JOIN series s ON s.id = p.series_id
        JOIN categories c ON c.id = p.category_id AND c.is_active = 1
        ORDER BY s.name
    """).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_series_export_row_by_export_id(export_series_id: int) -> dict | None:
    conn = _connect()
    try:
        row = conn.execute("""
        SELECT
            s.id AS series_id, s.name AS name, s.year AS year, s.genre AS genre,
            s.description AS description, s.poster_url AS poster_url,
            s.cast_list AS cast_list, s.director AS director, s.country AS country,
            s.rating AS rating, s.release_date AS release_date,
            s.tmdb_id AS tmdb_id, s.imdb_id AS imdb_id, s.trailer_key AS trailer_key,
            p.export_series_id AS export_series_id, p.name_suffix AS name_suffix,
            c.id AS category_id, c.name AS category_name
        FROM series_category_placements p
        JOIN series s ON s.id = p.series_id
        JOIN categories c ON c.id = p.category_id AND c.is_active = 1
        WHERE p.export_series_id = ?
        LIMIT 1
    """, (export_series_id,)).fetchone()
        conn.close()
        return dict(row) if row else None
    finally:
        conn.close()


def _episode_best_source_cte(*, extra_join: str = "", extra_where: str = "") -> str:
    """See _best_source_cte's identical docstring -- episode equivalent.

    Callers may scope the window-function input before SQLite ranks sources.
    This matters for XC ``get_series_info``: without a scope, every series
    request ranks every active episode source in the catalog first.
    """
    lang_clause, _ = _enabled_languages_clause("es.language")
    return f"""
    WITH best_source AS (
        SELECT es.*, ROW_NUMBER() OVER (
            PARTITION BY episode_id ORDER BY {_source_order_by('es', 'pr')}
        ) AS rn
        FROM episode_sources es
        JOIN providers pr ON pr.id = es.provider_id
        {extra_join}
        WHERE pr.is_active = 1 AND {lang_clause} {extra_where}
    )
"""


def get_episode_source_for_streaming(source_id: int) -> dict | None:
    """Episode equivalent of get_movie_source_for_streaming — see there."""
    conn = _connect()
    try:
        row = conn.execute("""
        SELECT es.id AS source_id, es.provider_id, es.provider_stream_id, es.container_extension, es.plex_rating_key, es.local_file_path, es.file_size_bytes,
               e.id AS episode_id, e.name AS episode_name, e.season_number AS season_number, e.episode_number AS episode_number,
               e.duration_secs AS duration_secs, s.id AS series_id, s.name AS series_name
        FROM episode_sources es
        JOIN providers p ON p.id = es.provider_id
        JOIN episodes e ON e.id = es.episode_id
        JOIN series s ON s.id = e.series_id
        WHERE es.id = ? AND p.is_active = 1
    """, (source_id,)).fetchone()
        conn.close()
        return dict(row) if row else None
    finally:
        conn.close()


def list_episode_sources_for_streaming(episode_id: int) -> list[dict]:
    """Episode equivalent of list_movie_sources_for_streaming — see there."""
    conn = _connect()
    try:
        lang_clause, lang_params = _enabled_languages_clause("es.language")
        rows = conn.execute(f"""
        SELECT es.id AS source_id, es.provider_id, es.provider_stream_id, es.container_extension,
               es.plex_rating_key, es.local_file_path, es.file_size_bytes, es.consecutive_failures AS consecutive_failures,
               p.name AS provider_name
        FROM episode_sources es
        JOIN providers p ON p.id = es.provider_id
        WHERE es.episode_id = ? AND p.is_active = 1
              AND {lang_clause}
        ORDER BY {_source_order_by('es', 'p')}
    """, (episode_id, *lang_params)).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_episode_export_row(episode_id: int) -> dict | None:
    """Episodes don't need the virtual-file dedup trick (only the parent series
    is placed into categories), so the export id is just a stable offset of
    the episode's own row id."""
    conn = _connect()
    try:
        _, lang_params = _enabled_languages_clause("es.language")
        row = conn.execute(_episode_best_source_cte(extra_where="AND es.episode_id = ?") + """
        SELECT
            e.id AS episode_id, e.series_id AS series_id, e.season_number AS season_number,
            e.episode_number AS episode_number, e.name AS name, e.description AS description,
            e.duration_secs AS duration_secs,
            es.provider_id AS provider_id, es.provider_stream_id AS provider_stream_id,
            es.container_extension AS container_extension
        FROM episodes e
        LEFT JOIN best_source es ON es.episode_id = e.id AND es.rn = 1
        WHERE e.id = ?
    """, (*lang_params, episode_id, episode_id)).fetchone()
        conn.close()
        if not row:
            return None
        result = dict(row)
        result["export_episode_id"] = _EPISODE_EXPORT_BASE + result["episode_id"]
        return result
    finally:
        conn.close()


def get_episode_export_row_by_export_id(export_episode_id: int) -> dict | None:
    return get_episode_export_row(export_episode_id - _EPISODE_EXPORT_BASE)


def get_episode_export_rows_for_series(series_id: int) -> list[dict]:
    """Bulk equivalent of calling get_episode_export_row once per episode --
    xc_server's get_series_info action used to do exactly that N+1 loop
    (list_episodes, then a separate query per episode), which is fine for a
    short series but opens one SQLite connection per episode synchronously
    inside an async request handler -- for a long-running show (hundreds of
    episodes) that's real blocking time on the single event-loop thread,
    confirmed live: a real Dispatcharr full-catalog sync hitting
    get_series_info for many series in a row froze the whole server for
    every other request until it finished."""
    conn = _connect()
    try:
        _, lang_params = _enabled_languages_clause("es.language")
        rows = conn.execute(_episode_best_source_cte(
            extra_join="JOIN episodes target_episode ON target_episode.id = es.episode_id",
            extra_where="AND target_episode.series_id = ?",
        ) + """
        SELECT
            e.id AS episode_id, e.series_id AS series_id, e.season_number AS season_number,
            e.episode_number AS episode_number, e.name AS name, e.description AS description,
            e.duration_secs AS duration_secs, e.air_date AS air_date, e.still_path AS still_path,
            es.provider_id AS provider_id, es.provider_stream_id AS provider_stream_id,
            es.container_extension AS container_extension, es.bitrate AS bitrate
        FROM episodes e
        LEFT JOIN best_source es ON es.episode_id = e.id AND es.rn = 1
        WHERE e.series_id = ?
        ORDER BY e.season_number, e.episode_number
    """, (*lang_params, series_id, series_id)).fetchall()
        conn.close()
        results = [dict(r) for r in rows]
        for r in results:
            r["export_episode_id"] = _EPISODE_EXPORT_BASE + r["episode_id"]
        return results
    finally:
        conn.close()


# ── Bulk import ──────────────────────────────────────────────────────────────
# List-level import from a real provider (cheap — name/year/category/stream_id
# only). Runs as a single transaction rather than the usual one-connection-per-
# call pattern, since a real catalog is thousands of rows.

_ADULT_KEYWORDS = ("adult", "xxx", "18+", "porn", "erotic")


def _looks_adult(*category_names) -> bool:
    """Best-effort auto-detect from the provider's own category naming —
    providers almost always segregate adult content into a distinctly-named
    category. Manual overrides (set_movie_adult/set_series_adult) always win;
    this only sets the initial value at creation, never on a later re-import,
    so it doesn't clobber a correction the user already made."""
    for name in category_names:
        if name and any(kw in name.lower() for kw in _ADULT_KEYWORDS):
            return True
    return False


def bulk_import_movies(provider_id: int, items: list[dict], _retry_depth: int = 0) -> dict:
    """items: [{name, year, provider_stream_id, container_extension, provider_category_name, auto_archive}, ...],
    optionally carrying tmdb_id and poster_url. Some providers' bulk
    get_vod_streams lists already include these (unlike genre/cast/plot,
    which never appear there; see bulk_import_series's richer capture for
    series). Both only fill a missing canonical value, never overwrite one.

    Adult-content auto-detection runs on every import pass (not just first
    creation) so a provider re-categorizing something later still gets
    picked up on the next scheduled/manual refresh — but only ever upgrades
    is_adult to True from a matching category name, never downgrades, and
    never touches a row a human has manually corrected (is_adult_manual=1).

    auto_archive (see vod_importer._should_auto_archive) mirrors the
    is_adult/is_adult_manual upgrade-only pattern in BOTH directions: it can
    archive an item, and if the item is already archived but was archived
    automatically (review_excluded_manual=0), it can also un-archive it once
    no active rule matches it any more -- e.g. an admin removes a category
    from a provider's exclude list, then re-imports. A human's manual
    archive/restore (bulk_set_review_excluded, review_excluded_manual=1) is
    never touched in either direction -- that's what review_excluded_manual
    exists to protect.
    """
    _WRITE_LOCK.acquire()
    try:
        conn = _connect()
        try:
            now = _now()
            created = 0
            matched = 0
            flagged = 0
            errors = 0
            archived = 0
            unarchived = 0
            lock_retry_items = []
            # Report-only bookkeeping for Sync History (see record_catalog_sync_events).
            changed_movie_ids: set[int] = set()
            created_movie_ids: set[int] = set()
            # Committed every batch_size items rather than once at the very end (see
            # _commit_with_retry's docstring) -- a real XC catalog is thousands of
            # items, and holding one uncommitted transaction open for the whole loop
            # made this a bad neighbor to every other background writer (enrichment,
            # TMDB sync, category schedules, a concurrent provider's own import):
            # they'd block on the write lock for the full 30s connect timeout and
            # then fail with "database is locked" -- confirmed as the root cause of a
            # real user's flood of exactly that warning during import. 200 wasn't
            # small enough: the writer lock is held for the WHOLE batch (SAVEPOINTs
            # don't release it, only the periodic commit does), and 200 items' worth
            # of per-item SELECT/INSERT/UPDATE queries can itself run long enough to
            # outlast even a 30s busy_timeout under real load -- confirmed live
            # 2026-07-30: a provider's manually-triggered import collided with
            # bulk_enrich_all's 8 concurrent writers running against a different
            # provider and lost ~48% of its items to permanent lock errors even after
            # all 3 retry passes. Matches bulk_import_plex_series's existing 20.
            batch_size = 25
            for i, item in enumerate(items):
                try:
                    with _item_savepoint(conn):
                        name = item["name"]
                        year = item.get("year")
                        category_looks_adult = _looks_adult(item.get("provider_category_name"))
                        should_archive = bool(item.get("auto_archive"))
                        # Counted locally and only folded into the real created/matched/
                        # flagged/archived totals once this item's last statement has
                        # actually succeeded -- incrementing the outer counters
                        # immediately would drift them out of sync with what's really
                        # in the DB if a later statement in this same item (e.g. the
                        # movie_sources insert below) goes on to raise and roll this
                        # item back.
                        did_create = did_match = did_flag = did_archive = did_unarchive = False
                        # Primary match: this exact provider+stream_id was already
                        # imported before -- reuse its established movie_id directly,
                        # UNCONDITIONALLY (checked before any name-based matching,
                        # not just for a blank name), rather than re-deriving identity
                        # from name/year on every single re-import. This is what makes
                        # it safe for enrichment (vod_importer.enrich_movie) to
                        # overwrite a raw-filename/placeholder name with the
                        # provider's own clean title without the NEXT re-import
                        # creating a duplicate orphaned row: a re-import's identity
                        # now comes from provider_stream_id, not from re-matching a
                        # (now-different) name string. Real gap closed here, found
                        # live 2026-07-29: enrichment already fetches a movie's clean
                        # title from get_vod_info but had nowhere safe to persist it,
                        # because every earlier version of this function re-derived
                        # identity from (name, year) on every single pass -- writing
                        # the clean name would have silently duplicated on the very
                        # next refresh.
                        existing_source = conn.execute(
                            "SELECT movie_id FROM movie_sources WHERE provider_id=? AND provider_stream_id=?",
                            (provider_id, item["provider_stream_id"]),
                        ).fetchone()
                        if existing_source:
                            movie_id = existing_source["movie_id"]
                            did_match = True
                            existing = conn.execute(
                                "SELECT is_adult, is_adult_manual, review_excluded, review_excluded_manual FROM movies WHERE id=?", (movie_id,)
                            ).fetchone()
                            if existing:
                                if category_looks_adult and not existing["is_adult"] and not existing["is_adult_manual"]:
                                    conn.execute("UPDATE movies SET is_adult=1 WHERE id=?", (movie_id,))
                                if should_archive and not existing["review_excluded"] and not existing["review_excluded_manual"]:
                                    conn.execute("UPDATE movies SET review_excluded=1 WHERE id=?", (movie_id,))
                                    conn.execute("DELETE FROM movie_category_placements WHERE movie_id=?", (movie_id,))
                                    did_archive = True
                                elif not should_archive and existing["review_excluded"] and not existing["review_excluded_manual"]:
                                    # Mirror of the archive branch above -- no active
                                    # rule matches this item any more (see this
                                    # function's docstring), so lift an
                                    # automatically-applied archive.
                                    conn.execute("UPDATE movies SET review_excluded=0 WHERE id=?", (movie_id,))
                                    did_unarchive = True
                        elif not name.strip():
                            # A blank provider-supplied name has no real identity to match
                            # on -- treating "" like any other string let unrelated titles
                            # silently collapse into one shared row (a real corruption found
                            # in production: 3 completely unrelated movies from the same
                            # provider, different genres, merged into a single blank-named
                            # entry because they all matched (name='', year=NULL) exactly).
                            # Never match a blank name against anything, including another
                            # blank one -- reaching this branch at all already means the
                            # existing_source check above found no established identity for
                            # this stream, so this is a genuinely new item.
                            placeholder = f"[Untitled] {(item.get('provider_category_name') or '').strip() or 'Unknown'} · stream {item['provider_stream_id']}"
                            cur = conn.execute(
                                "INSERT INTO movies (name, year, is_adult, needs_year_review, review_excluded, poster_url, created_at) VALUES (?,?,?,?,?,?,?)",
                                (placeholder, year, int(category_looks_adult), 1, int(should_archive), item.get("poster_url"), now),
                            )
                            movie_id = cur.lastrowid
                            did_create = True
                            did_flag = True
                            did_archive = should_archive
                        else:
                            row = conn.execute(
                                "SELECT id, is_adult, is_adult_manual, review_excluded, review_excluded_manual FROM movies WHERE name=? AND year IS ?",
                                (name, year),
                            ).fetchone()
                            if row:
                                movie_id = row["id"]
                                did_match = True
                                if category_looks_adult and not row["is_adult"] and not row["is_adult_manual"]:
                                    conn.execute("UPDATE movies SET is_adult=1 WHERE id=?", (movie_id,))
                                if should_archive and not row["review_excluded"] and not row["review_excluded_manual"]:
                                    conn.execute("UPDATE movies SET review_excluded=1 WHERE id=?", (movie_id,))
                                    # Becoming archived doesn't just set a flag -- it has to
                                    # actually remove any existing category placement, or
                                    # Dispatcharr keeps seeing it via whatever category it
                                    # was already in (the exact bug this whole block exists
                                    # to fix -- see evaluate_smart_category's docstring).
                                    conn.execute("DELETE FROM movie_category_placements WHERE movie_id=?", (movie_id,))
                                    did_archive = True
                            elif year is None:
                                # No exact (name, NULL) row, and no year to key an exact match
                                # on -- same reasoning as upsert_movie: exactly one same-named
                                # candidate means this is almost certainly it, just missing year
                                # metadata from this provider; two or more is genuinely
                                # ambiguous, flag rather than silently duplicate.
                                candidates = conn.execute(
                                    "SELECT id, tmdb_id, review_excluded, review_excluded_manual FROM movies WHERE name=?", (name,)
                                ).fetchall()
                                # Requiring the sole candidate to already carry a
                                # confirmed tmdb_id (found live on @Knm's fork,
                                # "Inherit confirmed identities across providers"
                                # 2026-09-16): without a year OR a corroborating
                                # id, a same-name-only match is really just a
                                # coincidence between two DIFFERENT real titles
                                # that happen to share a name -- attaching a new
                                # source to it would be a silent wrong merge, not
                                # a real match. An unconfirmed candidate now falls
                                # through to the create-new-row branch below
                                # (same as zero candidates), which is exactly
                                # correct: a real title deserves its own row
                                # until something actually corroborates the
                                # match.
                                if len(candidates) == 1 and candidates[0]["tmdb_id"] and not _tmdb_ids_conflict(candidates[0]["tmdb_id"], item.get("tmdb_id")):
                                    movie_id = candidates[0]["id"]
                                    did_match = True
                                    # Same archive-upgrade check as the exact (name, year)
                                    # match above -- a null-year row matched this way is
                                    # just as real a match, and must not silently skip
                                    # becoming archived (a real bug: this branch used to
                                    # apply no exclusion rules at all, so a null-year
                                    # movie/series could never be caught by language/
                                    # category import exclusion no matter how many times
                                    # the catalog was re-imported).
                                    if should_archive and not candidates[0]["review_excluded"] and not candidates[0]["review_excluded_manual"]:
                                        conn.execute("UPDATE movies SET review_excluded=1 WHERE id=?", (movie_id,))
                                        conn.execute("DELETE FROM movie_category_placements WHERE movie_id=?", (movie_id,))
                                        did_archive = True
                                else:
                                    cur = conn.execute(
                                        "INSERT INTO movies (name, year, is_adult, needs_year_review, review_excluded, poster_url, created_at) VALUES (?,?,?,?,?,?,?)",
                                        (name, year, int(category_looks_adult), 1 if candidates else 0, int(should_archive), item.get("poster_url"), now),
                                    )
                                    movie_id = cur.lastrowid
                                    did_create = True
                                    did_archive = should_archive
                                    if candidates:
                                        did_flag = True
                            else:
                                # No exact (name, year) row exists, but a provider
                                # formatting the same title slightly differently
                                # (punctuation, casing, a "4K:"-style quality
                                # prefix) shouldn't spawn a permanent second row --
                                # that's exactly what find_duplicate_groups' pass
                                # (1)+(2) recognize after the fact (see there).
                                # Apply the same normalized-title + year-proximity
                                # matching here, at import time, so identical real
                                # titles land on one row instead of needing a
                                # later manual merge. Exactly one same-normalized-
                                # title candidate within 1 year -> treat as the
                                # same row; anything more ambiguous (0 or 2+
                                # candidates) falls back to a plain insert, same
                                # as before -- Duplicate Finder remains the safety
                                # net for whatever this doesn't catch.
                                target_key = _normalize_title_for_dedup(name)
                                nearby_rows = conn.execute(
                                    "SELECT id, name, year, is_adult, is_adult_manual, review_excluded, review_excluded_manual "
                                    "FROM movies WHERE year IS NOT NULL AND ABS(year - ?) <= 1", (year,),
                                ).fetchall()
                                # Match-key pass first (stricter than the general
                                # normalized-title fallback below): strips one
                                # trailing country-code tag ("(US)"/"(GB)"/etc)
                                # then one trailing literal "(YYYY)" from BOTH
                                # sides before comparing, so "15 Storeys High"
                                # (year=2002) and "15 Storeys High (2002)"
                                # (year=2002) -- same real title, same year, just
                                # one provider's raw name carries redundant
                                # literal text the other's lacks -- collapse to
                                # one row instead of creating a sibling duplicate
                                # (confirmed live via UI: "12 Monkeys (2015)" vs.
                                # "12 Monkeys (US)", "15 Storeys High (2002)" vs.
                                # "15 Storeys High (2002) (GB)"). Only reached
                                # once the exact (name, year) match above has
                                # already missed, so this never overrides a
                                # literal match.
                                match_key = _import_match_key_name(name)
                                key_candidates = [r for r in nearby_rows if r["year"] == year and _import_match_key_name(r["name"]) == match_key]
                                if len(key_candidates) == 1:
                                    fuzzy_candidates = key_candidates
                                else:
                                    fuzzy_candidates = [r for r in nearby_rows if _normalize_title_for_dedup(r["name"]) == target_key]
                                if len(fuzzy_candidates) == 1:
                                    movie_id = fuzzy_candidates[0]["id"]
                                    did_match = True
                                    if category_looks_adult and not fuzzy_candidates[0]["is_adult"] and not fuzzy_candidates[0]["is_adult_manual"]:
                                        conn.execute("UPDATE movies SET is_adult=1 WHERE id=?", (movie_id,))
                                    if should_archive and not fuzzy_candidates[0]["review_excluded"] and not fuzzy_candidates[0]["review_excluded_manual"]:
                                        conn.execute("UPDATE movies SET review_excluded=1 WHERE id=?", (movie_id,))
                                        conn.execute("DELETE FROM movie_category_placements WHERE movie_id=?", (movie_id,))
                                        did_archive = True
                                else:
                                    cur = conn.execute(
                                        "INSERT INTO movies (name, year, is_adult, review_excluded, poster_url, created_at) VALUES (?,?,?,?,?,?)",
                                        (name, year, int(category_looks_adult), int(should_archive), item.get("poster_url"), now),
                                    )
                                    movie_id = cur.lastrowid
                                    did_create = True
                                    did_archive = should_archive
                        if item.get("tmdb_id"):
                            # Some providers' bulk get_vod_streams list already
                            # includes "tmdb" (confirmed live 2026-09-05: 3 of 5
                            # real providers) -- capturing it here means
                            # enrich_movie's TMDB-first fallback (see its
                            # docstring) can apply from this movie's very FIRST
                            # enrichment pass, not just its second, skipping the
                            # provider's get_vod_info call entirely instead of
                            # needing one just to discover the id. Upgrade-only
                            # (COALESCE): a provider that omits this field on one
                            # pass must never erase an id already captured (by
                            # this, a prior enrichment, or a Duplicate Finder
                            # merge) on an earlier one.
                            conn.execute(
                                "UPDATE movies SET tmdb_id=COALESCE(tmdb_id, ?) WHERE id=?",
                                (item["tmdb_id"], movie_id),
                            )
                        if item.get("poster_url"):
                            # A canonical movie can have several provider
                            # sources. Keep its first usable catalog poster so
                            # later source variants cannot flip card artwork.
                            conn.execute(
                                """UPDATE movies
                               SET poster_url=CASE
                                   WHEN poster_url IS NULL OR TRIM(poster_url)='' THEN ?
                                   ELSE poster_url
                               END
                               WHERE id=?""",
                                (item["poster_url"], movie_id),
                            )
                        source_is_new = conn.execute(
                            "SELECT 1 FROM movie_sources WHERE provider_id=? AND provider_stream_id=?",
                            (provider_id, item["provider_stream_id"]),
                        ).fetchone() is None
                        conn.execute(
                            """INSERT INTO movie_sources (movie_id, provider_id, provider_stream_id, container_extension, provider_category_name, raw_name, language, added_at, last_seen_at)
                           VALUES (?,?,?,?,?,?,?,?,?)
                           ON CONFLICT(provider_id, provider_stream_id) DO UPDATE SET
                               movie_id=excluded.movie_id, last_seen_at=excluded.last_seen_at, provider_category_name=excluded.provider_category_name,
                               raw_name=excluded.raw_name, language=CASE WHEN movie_sources.language_probe_decision='approved' THEN movie_sources.language ELSE excluded.language END""",
                            (movie_id, provider_id, item["provider_stream_id"], item.get("container_extension", "mp4"),
                             item.get("provider_category_name"), item.get("raw_name"), _source_language(item.get("raw_name"), item.get("provider_category_name")), now, now),
                        )
                        created += did_create
                        matched += did_match
                        flagged += did_flag
                        archived += did_archive
                        unarchived += did_unarchive
                        if did_create:
                            created_movie_ids.add(movie_id)
                        if did_create or source_is_new or did_archive or did_unarchive:
                            changed_movie_ids.add(movie_id)
                except sqlite3.OperationalError as exc:
                    # A periodic commit (above) frees the write lock regularly, but a
                    # concurrent writer can still grab it in the gap between this
                    # item's statements and the next periodic commit -- that's
                    # transient contention, not a bad item, so it gets one more pass
                    # after this batch finishes instead of being counted as a
                    # permanent failure (this is the exact "database is locked"
                    # flood a real user hit during import -- items were being
                    # silently and permanently dropped by this, not actually
                    # malformed).
                    if "locked" in str(exc).lower() and _retry_depth < _MAX_LOCK_RETRY_DEPTH:
                        lock_retry_items.append(item)
                    else:
                        errors += 1
                        logger.warning("[vod_db] bulk_import_movies: skipped item name=%r stream_id=%r: %s",
                                        item.get("name"), item.get("provider_stream_id"), exc)
                except Exception as exc:
                    errors += 1
                    logger.warning("[vod_db] bulk_import_movies: skipped item name=%r stream_id=%r: %s",
                                    item.get("name"), item.get("provider_stream_id"), exc)
                finally:
                    # In a `finally` (not inline after the try/except) so this still
                    # fires on the blank-name branch's `continue` -- that continue
                    # jumps straight to the next loop iteration and would otherwise
                    # skip this check entirely for that item's index.
                    if (i + 1) % batch_size == 0:
                        _commit_with_retry(conn)
                        # Release+reacquire between batches -- holding the lock for the
                        # WHOLE function (a large catalog can take many minutes) blocked
                        # every other writer with no timeout, which could exhaust the
                        # async thread pool if enough piled up waiting -- confirmed live
                        # 2026-07-31 as the cause of Dispatcharr's VOD detail-refresh
                        # requests hanging/500ing during a large concurrent import, fixed
                        # by matching the lock's hold window to one batch's real SQLite
                        # write-transaction span instead of the whole import.
                        _WRITE_LOCK.release()
                        _WRITE_LOCK.acquire()
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()
    finally:
        _WRITE_LOCK.release()

    if lock_retry_items:
        time.sleep(0.5 * (_retry_depth + 1))
        logger.info("[vod_db] bulk_import_movies: retrying %d item(s) after transient lock contention (pass %d/%d)",
                     len(lock_retry_items), _retry_depth + 1, _MAX_LOCK_RETRY_DEPTH)
        retry_result = bulk_import_movies(provider_id, lock_retry_items, _retry_depth=_retry_depth + 1)
        created += retry_result["movies_created"]
        matched += retry_result["movies_matched"]
        archived += retry_result["movies_archived"]
        unarchived += retry_result["movies_unarchived"]
        flagged += retry_result["flagged_for_review"]
        errors += retry_result["errors"]
        changed_movie_ids.update(retry_result.get("changed_movie_ids", []))
        created_movie_ids.update(retry_result.get("created_movie_ids", []))

    return {"movies_created": created, "movies_matched": matched, "movies_archived": archived, "movies_unarchived": unarchived, "total": len(items), "flagged_for_review": flagged, "errors": errors,
            "changed_movie_ids": sorted(changed_movie_ids), "created_movie_ids": sorted(created_movie_ids)}


def apply_provider_trailers(provider_id: int, content_type: str, items: list[dict]) -> int:
    """Persist a trailer value supplied directly by the provider's bulk
    catalog response (item["trailer"]/item["youtube_trailer"]) -- free at
    import time, no extra request, same spirit as bulk_import_movies'
    stream_icon poster capture. Called separately after bulk_import_movies/
    bulk_import_series rather than inlined into them, since it needs each
    item's now-resolved movie_id/series_id (looked up via the just-written
    *_sources row) rather than the pre-insert item dict alone.

    Always wins over whatever's currently stored -- unlike poster_url's
    fill-only-if-blank rule, a provider can legitimately update which
    trailer it serves for a title, and there's no other trailer source
    competing to protect (trailer_site='provider' marks it as such)."""
    if not items:
        return 0
    source_table = "movie_sources" if content_type == "movie" else "series_sources"
    source_id_col = "provider_stream_id" if content_type == "movie" else "provider_series_id"
    target_table = "movies" if content_type == "movie" else "series"
    fk_col = "movie_id" if content_type == "movie" else "series_id"
    updated = 0
    with _WRITE_LOCK:
        conn = _connect()
        try:
            for item in items:
                trailer = item.get("trailer") or item.get("youtube_trailer")
                if not trailer:
                    continue
                trailer = str(trailer).strip()
                if not trailer:
                    continue
                provider_item_id = item.get(source_id_col) or item.get("provider_stream_id") or item.get("provider_series_id")
                row = conn.execute(
                    f"SELECT {fk_col} AS item_id FROM {source_table} WHERE provider_id=? AND {source_id_col}=?",
                    (provider_id, str(provider_item_id)),
                ).fetchone()
                if not row:
                    continue
                conn.execute(
                    f"""UPDATE {target_table}
                    SET trailer_key=?, trailer_site='provider', trailer_status='found',
                        trailer_attempts=0, trailer_checked_at=?, trailer_last_error=NULL, updated_at=?
                    WHERE id=?""",
                    (trailer, _now(), _now(), row["item_id"]),
                )
                updated += 1
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()
    return updated


def bulk_import_series(provider_id: int, items: list[dict], _retry_depth: int = 0) -> dict:
    """items: [{name, year, provider_series_id, provider_category_name}, ...],
    optionally carrying genre/description/cast_list/director/poster_url/
    rating/release_date/tmdb_id/provider_last_modified plus a truthy
    "_has_detail" flag -- most real XC panels' bulk get_series list already
    includes all of that (confirmed live 2026-09-05 against 5 of 6 real
    providers), so vod_importer captures it here for free instead of paying
    a separate get_series_info call per series just to re-fetch the same
    fields. tmdb_id only ever upgrades via COALESCE, same reasoning as
    _plex_detail_update_sql's identical choice. _has_detail gates the write
    so a caller that doesn't pass these keys (or a provider that sent none
    of them) never overwrites existing good values with NULLs.

    Series-level only (XC series don't carry a directly-playable stream_id —
    only their episodes do, which are still only ever discoverable via
    get_series_info -- see provider_last_modified/episodes_synced_last_
    modified's migration comment for how enrich_series now decides whether
    that per-series call is still needed). import_provider_id/
    import_provider_series_id are stamped so enrich_series() can call
    straight back to the right provider instead of re-scanning every
    provider for a name match."""
    _WRITE_LOCK.acquire()
    try:
        conn = _connect()
        try:
            now = _now()
            created = 0
            matched = 0
            flagged = 0
            errors = 0
            archived = 0
            unarchived = 0
            lock_retry_items = []
            # Report-only bookkeeping for Sync History (see record_catalog_sync_events).
            changed_series_ids: set[int] = set()
            created_series_ids: set[int] = set()
            # See bulk_import_movies's identical comment -- same fix, same reason.
            batch_size = 25
            for i, item in enumerate(items):
                try:
                    with _item_savepoint(conn):
                        name = item["name"]
                        year = item.get("year")
                        category_looks_adult = _looks_adult(item.get("provider_category_name"))
                        should_archive = bool(item.get("auto_archive"))
                        # See bulk_import_movies's identical did_create/did_match/did_flag
                        # comment -- folded into the real counters only after this item's
                        # last statement has actually succeeded.
                        did_create = did_match = did_flag = did_archive = did_unarchive = False
                        series_id_for_detail = None
                        # Primary match: this exact provider+series_id was already
                        # imported before -- reuse its established identity directly,
                        # UNCONDITIONALLY (not just for a blank name), same reasoning
                        # as bulk_import_movies's identical hoist above (see its
                        # comment for the full explanation of why this is what makes
                        # it safe for enrichment to later overwrite a raw/placeholder
                        # name with the provider's clean title without the next
                        # re-import creating a duplicate orphaned row).
                        #
                        # Resolved through series_sources first (ported from
                        # knmplace's fork, real bug): series.import_provider_id/
                        # import_provider_series_id is a single "primary provider"
                        # pointer on the row itself, set once at creation. A
                        # SECOND provider re-importing a series it's seen before
                        # was never checked against that single pointer, so it
                        # fell through to name/year matching (or created a new
                        # row outright) instead of returning to the series its
                        # own provider_series_id was already attached to via
                        # series_sources -- silently spawning a duplicate,
                        # source-less-from-this-provider's-perspective shadow row.
                        # Falls back to the legacy import_provider_id check for a
                        # row written before series_sources existed.
                        existing = conn.execute(
                            "SELECT s.id, s.is_adult, s.is_adult_manual, s.review_excluded, s.review_excluded_manual "
                            "FROM series_sources ss JOIN series s ON s.id=ss.series_id "
                            "WHERE ss.provider_id=? AND ss.provider_series_id=?",
                            (provider_id, item.get("provider_series_id")),
                        ).fetchone()
                        if not existing:
                            existing = conn.execute(
                                "SELECT id, is_adult, is_adult_manual, review_excluded, review_excluded_manual "
                                "FROM series WHERE import_provider_id=? AND import_provider_series_id=?",
                                (provider_id, item.get("provider_series_id")),
                            ).fetchone()
                        if existing:
                            did_match = True
                            series_id_for_detail = existing["id"]
                            # Real bug found live 2026-07-29: this value was captured
                            # in `item` on every single import pass but never
                            # actually written anywhere -- episode_sources.
                            # provider_category_name (what evaluate_smart_category's
                            # provider_category rule field and auto-create-categories
                            # both actually read) was NULL for every episode of every
                            # series ever imported through this path, so series-side
                            # provider-category matching never worked for any
                            # provider, not just whichever one happened to be tested.
                            # Stored here (unconditionally overwritten -- provider-
                            # sourced, not user-editable) so enrich_series can read it
                            # back and stamp it onto each episode as episodes are
                            # discovered (episodes aren't known yet at this cheap
                            # bulk-list stage, only lazily via get_series_info).
                            conn.execute("UPDATE series SET provider_category_name=?, raw_name=? WHERE id=?", (item.get("provider_category_name"), item.get("raw_name"), existing["id"]))
                            if category_looks_adult and not existing["is_adult"] and not existing["is_adult_manual"]:
                                conn.execute("UPDATE series SET is_adult=1 WHERE id=?", (existing["id"],))
                            if should_archive and not existing["review_excluded"] and not existing["review_excluded_manual"]:
                                conn.execute("UPDATE series SET review_excluded=1 WHERE id=?", (existing["id"],))
                                conn.execute("DELETE FROM series_category_placements WHERE series_id=?", (existing["id"],))
                                did_archive = True
                            elif not should_archive and existing["review_excluded"] and not existing["review_excluded_manual"]:
                                # Mirror of the archive branch above -- see
                                # bulk_import_movies's docstring for why an
                                # automatically applied archive can be
                                # automatically lifted too.
                                conn.execute("UPDATE series SET review_excluded=0 WHERE id=?", (existing["id"],))
                                did_unarchive = True
                        elif not name.strip():
                            # Same reasoning as bulk_import_movies's identical guard -- a
                            # blank name has no real identity to match on, so never match it
                            # against anything, including another blank one. Reaching this
                            # branch at all already means the existing-identity check above
                            # found no established row for this provider+series_id, so this
                            # is a genuinely new item.
                            placeholder = f"[Untitled] {(item.get('provider_category_name') or '').strip() or 'Unknown'} · series {item.get('provider_series_id')}"
                            cur = conn.execute(
                                "INSERT INTO series (name, year, is_adult, needs_year_review, review_excluded, import_provider_id, import_provider_series_id, provider_category_name, raw_name, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                                (placeholder, year, int(category_looks_adult), 1, int(should_archive), provider_id, item.get("provider_series_id"), item.get("provider_category_name"), item.get("raw_name"), now),
                            )
                            did_create = True
                            did_flag = True
                            did_archive = should_archive
                            series_id_for_detail = cur.lastrowid
                        else:
                            row = conn.execute(
                                "SELECT id, is_adult, is_adult_manual, review_excluded, review_excluded_manual, import_provider_id FROM series WHERE name=? AND year IS ?",
                                (name, year),
                            ).fetchone()
                            if row:
                                did_match = True
                                series_id_for_detail = row["id"]
                                # See the identical comment on the existing-identity
                                # match branch above -- same fix, same reasoning.
                                conn.execute("UPDATE series SET provider_category_name=?, raw_name=? WHERE id=?", (item.get("provider_category_name"), item.get("raw_name"), row["id"]))
                                if category_looks_adult and not row["is_adult"] and not row["is_adult_manual"]:
                                    conn.execute("UPDATE series SET is_adult=1 WHERE id=?", (row["id"],))
                                if should_archive and not row["review_excluded"] and not row["review_excluded_manual"]:
                                    conn.execute("UPDATE series SET review_excluded=1 WHERE id=?", (row["id"],))
                                    # See the identical comment in bulk_import_movies -- this
                                    # is what actually makes "archived" hide it from
                                    # Dispatcharr, not just the flag on its own.
                                    conn.execute("DELETE FROM series_category_placements WHERE series_id=?", (row["id"],))
                                    did_archive = True
                                if row["import_provider_id"] is None:
                                    # This series previously had no working way to fetch episode
                                    # detail (e.g. its only prior source's provider was later
                                    # deleted) -- this provider can, so give it one rather than
                                    # leaving it permanently stuck.
                                    conn.execute(
                                        "UPDATE series SET import_provider_id=?, import_provider_series_id=? WHERE id=?",
                                        (provider_id, item.get("provider_series_id"), row["id"]),
                                    )
                            elif year is None:
                                # Same reasoning as bulk_import_movies above,
                                # including the confirmed-tmdb_id requirement.
                                candidates = conn.execute(
                                    "SELECT id, tmdb_id, import_provider_id, review_excluded, review_excluded_manual FROM series WHERE name=?",
                                    (name,),
                                ).fetchall()
                                if len(candidates) == 1 and candidates[0]["tmdb_id"] and not _tmdb_ids_conflict(candidates[0]["tmdb_id"], item.get("tmdb_id")):
                                    did_match = True
                                    series_id_for_detail = candidates[0]["id"]
                                    conn.execute("UPDATE series SET provider_category_name=?, raw_name=? WHERE id=?", (item.get("provider_category_name"), item.get("raw_name"), candidates[0]["id"]))
                                    if candidates[0]["import_provider_id"] is None:
                                        conn.execute(
                                            "UPDATE series SET import_provider_id=?, import_provider_series_id=? WHERE id=?",
                                            (provider_id, item.get("provider_series_id"), candidates[0]["id"]),
                                        )
                                    # Same archive-upgrade check as the exact (name, year)
                                    # match above -- see the identical comment in
                                    # bulk_import_movies for why this branch needs it too.
                                    if should_archive and not candidates[0]["review_excluded"] and not candidates[0]["review_excluded_manual"]:
                                        conn.execute("UPDATE series SET review_excluded=1 WHERE id=?", (candidates[0]["id"],))
                                        conn.execute("DELETE FROM series_category_placements WHERE series_id=?", (candidates[0]["id"],))
                                        did_archive = True
                                else:
                                    cur = conn.execute(
                                        "INSERT INTO series (name, year, is_adult, needs_year_review, review_excluded, import_provider_id, import_provider_series_id, provider_category_name, raw_name, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                                        (name, year, int(category_looks_adult), 1 if candidates else 0, int(should_archive), provider_id, item.get("provider_series_id"), item.get("provider_category_name"), item.get("raw_name"), now),
                                    )
                                    did_create = True
                                    did_archive = should_archive
                                    if candidates:
                                        did_flag = True
                                    series_id_for_detail = cur.lastrowid
                            else:
                                # Same normalized-title + year-proximity fallback
                                # as bulk_import_movies' identical branch above --
                                # a provider formatting the same title slightly
                                # differently shouldn't spawn a permanent second
                                # row. Exactly one same-normalized-title candidate
                                # within 1 year -> treat as the same row.
                                target_key = _normalize_title_for_dedup(name)
                                nearby_rows = conn.execute(
                                    "SELECT id, name, year, import_provider_id, is_adult, is_adult_manual, review_excluded, review_excluded_manual "
                                    "FROM series WHERE year IS NOT NULL AND ABS(year - ?) <= 1", (year,),
                                ).fetchall()
                                # Match-key pass first -- see bulk_import_movies'
                                # identical branch for the full rationale (a
                                # trailing country-code tag or redundant literal
                                # year on one side only, same real title/year
                                # otherwise). Only reached once the exact
                                # (name, year) match above has already missed.
                                match_key = _import_match_key_name(name)
                                key_candidates = [r for r in nearby_rows if r["year"] == year and _import_match_key_name(r["name"]) == match_key]
                                if len(key_candidates) == 1:
                                    fuzzy_candidates = key_candidates
                                else:
                                    fuzzy_candidates = [r for r in nearby_rows if _normalize_title_for_dedup(r["name"]) == target_key]
                                if len(fuzzy_candidates) == 1:
                                    did_match = True
                                    series_id_for_detail = fuzzy_candidates[0]["id"]
                                    conn.execute("UPDATE series SET provider_category_name=?, raw_name=? WHERE id=?", (item.get("provider_category_name"), item.get("raw_name"), series_id_for_detail))
                                    if fuzzy_candidates[0]["import_provider_id"] is None:
                                        conn.execute(
                                            "UPDATE series SET import_provider_id=?, import_provider_series_id=? WHERE id=?",
                                            (provider_id, item.get("provider_series_id"), series_id_for_detail),
                                        )
                                    if category_looks_adult and not fuzzy_candidates[0]["is_adult"] and not fuzzy_candidates[0]["is_adult_manual"]:
                                        conn.execute("UPDATE series SET is_adult=1 WHERE id=?", (series_id_for_detail,))
                                    if should_archive and not fuzzy_candidates[0]["review_excluded"] and not fuzzy_candidates[0]["review_excluded_manual"]:
                                        conn.execute("UPDATE series SET review_excluded=1 WHERE id=?", (series_id_for_detail,))
                                        conn.execute("DELETE FROM series_category_placements WHERE series_id=?", (series_id_for_detail,))
                                        did_archive = True
                                else:
                                    cur = conn.execute(
                                        "INSERT INTO series (name, year, is_adult, review_excluded, import_provider_id, import_provider_series_id, provider_category_name, raw_name, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                                        (name, year, int(category_looks_adult), int(should_archive), provider_id, item.get("provider_series_id"), item.get("provider_category_name"), item.get("raw_name"), now),
                                    )
                                    did_create = True
                                    did_archive = should_archive
                                    series_id_for_detail = cur.lastrowid
                        if series_id_for_detail is not None and item.get("_has_detail"):
                            conn.execute(
                                "UPDATE series SET genre=?, description=?, cast_list=?, director=?, poster_url=?, "
                                "rating=?, release_date=?, provider_last_modified=?, tmdb_id=COALESCE(tmdb_id, ?) WHERE id=?",
                                (
                                    item.get("genre"), item.get("description"), item.get("cast_list"),
                                    item.get("director"), item.get("poster_url"), item.get("rating"),
                                    item.get("release_date"), item.get("provider_last_modified"),
                                    item.get("tmdb_id"), series_id_for_detail,
                                ),
                            )
                        # Multi-provider failover: whichever provider wins the
                        # legacy "primary" import_provider_id/import_provider_
                        # series_id slot above, THIS provider still gets its own
                        # series_sources row so enrich_series can pull episodes
                        # from every provider that actually carries this series,
                        # not only the first one matched. INSERT OR IGNORE
                        # against series_sources' own UNIQUE(provider_id,
                        # provider_series_id) constraint -- a re-import of an
                        # already-known source is a no-op here.
                        source_is_new = False
                        if series_id_for_detail is not None and item.get("provider_series_id") is not None:
                            source_is_new = conn.execute(
                                "SELECT 1 FROM series_sources WHERE provider_id=? AND provider_series_id=?",
                                (provider_id, item.get("provider_series_id")),
                            ).fetchone() is None
                            conn.execute(
                                "INSERT OR IGNORE INTO series_sources "
                                "(series_id, provider_id, provider_series_id, provider_category_name, raw_name, language, added_at, last_seen_at) "
                                "VALUES (?,?,?,?,?,?,?,?)",
                                (
                                    series_id_for_detail, provider_id, item.get("provider_series_id"),
                                    item.get("provider_category_name"), item.get("raw_name"),
                                    _source_language(item.get("raw_name") or name, item.get("provider_category_name")), now, now,
                                ),
                            )
                            conn.execute(
                                "UPDATE series_sources SET last_seen_at=? WHERE series_id=? AND provider_id=? AND provider_series_id=?",
                                (now, series_id_for_detail, provider_id, item.get("provider_series_id")),
                            )
                        created += did_create
                        matched += did_match
                        flagged += did_flag
                        archived += did_archive
                        unarchived += did_unarchive
                        if series_id_for_detail is not None:
                            if did_create:
                                created_series_ids.add(series_id_for_detail)
                            if did_create or source_is_new or did_archive or did_unarchive:
                                changed_series_ids.add(series_id_for_detail)
                except sqlite3.OperationalError as exc:
                    # See bulk_import_movies's identical handler -- transient lock
                    # contention gets a retry pass instead of a permanent, silent
                    # data loss.
                    if "locked" in str(exc).lower() and _retry_depth < _MAX_LOCK_RETRY_DEPTH:
                        lock_retry_items.append(item)
                    else:
                        errors += 1
                        logger.warning("[vod_db] bulk_import_series: skipped item name=%r series_id=%r: %s",
                                        item.get("name"), item.get("provider_series_id"), exc)
                except Exception as exc:
                    errors += 1
                    logger.warning("[vod_db] bulk_import_series: skipped item name=%r series_id=%r: %s",
                                    item.get("name"), item.get("provider_series_id"), exc)
                finally:
                    # See bulk_import_movies's identical comment -- must be `finally`
                    # so the blank-name branch's `continue` doesn't skip it.
                    if (i + 1) % batch_size == 0:
                        _commit_with_retry(conn)
                        # Release+reacquire between batches -- holding the lock for the
                        # WHOLE function (a large catalog can take many minutes) blocked
                        # every other writer with no timeout, which could exhaust the
                        # async thread pool if enough piled up waiting -- confirmed live
                        # 2026-07-31 as the cause of Dispatcharr's VOD detail-refresh
                        # requests hanging/500ing during a large concurrent import, fixed
                        # by matching the lock's hold window to one batch's real SQLite
                        # write-transaction span instead of the whole import.
                        _WRITE_LOCK.release()
                        _WRITE_LOCK.acquire()
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()
    finally:
        _WRITE_LOCK.release()

    if lock_retry_items:
        time.sleep(0.5 * (_retry_depth + 1))
        logger.info("[vod_db] bulk_import_series: retrying %d item(s) after transient lock contention (pass %d/%d)",
                     len(lock_retry_items), _retry_depth + 1, _MAX_LOCK_RETRY_DEPTH)
        retry_result = bulk_import_series(provider_id, lock_retry_items, _retry_depth=_retry_depth + 1)
        created += retry_result["series_created"]
        matched += retry_result["series_matched"]
        archived += retry_result["series_archived"]
        unarchived += retry_result["series_unarchived"]
        flagged += retry_result["flagged_for_review"]
        errors += retry_result["errors"]
        changed_series_ids.update(retry_result.get("changed_series_ids", []))
        created_series_ids.update(retry_result.get("created_series_ids", []))

    return {"series_created": created, "series_matched": matched, "series_archived": archived, "series_unarchived": unarchived, "total": len(items), "flagged_for_review": flagged, "errors": errors,
            "changed_series_ids": sorted(changed_series_ids), "created_series_ids": sorted(created_series_ids)}


_PLEX_DETAIL_FIELDS = ("genre", "description", "director", "cast_list", "poster_url", "last_enriched_at", "rating", "release_date")


def _plex_detail_update_sql(detail: dict, tmdb_id: str | None, preserve_existing: bool = False) -> tuple[str, list]:
    """SET clause/params for a Plex/Emby detail-refresh UPDATE. Every field
    in `detail` is overwritten unconditionally (Plex/Emby hand back
    authoritative full detail on every listing pass) except tmdb_id, which
    upgrades via COALESCE, same upgrade-only spirit as is_adult_manual/
    review_excluded_manual elsewhere -- a transient missing id in one pass
    (e.g. an unmatched item in the source library) must never erase an id
    already captured on a previous one.

    preserve_existing (library sources): the importer knows only a title and
    file, never description/poster/cast, so overwriting unconditionally would
    blank TMDB-enriched detail (and last_enriched_at, re-queuing enrichment)
    on every rescan of a movie shared with another provider. With it set, a
    field is only written when the new value is non-null."""
    if preserve_existing:
        sets = ", ".join(f"{k}=COALESCE(?, {k})" for k in detail)
    else:
        sets = ", ".join(f"{k}=?" for k in detail)
    params = list(detail.values())
    if tmdb_id:
        sets += ", tmdb_id=COALESCE(tmdb_id, ?)"
        params.append(tmdb_id)
    return sets, params


def provider_stream_ids_with_episode_source(provider_id: int) -> set[str]:
    """Every provider_stream_id already registered as an episode for this
    provider -- dispatcharr_dvr_importer calls this before classifying a
    recording as a movie, so a stream_id already correctly living as an
    episode (from an earlier import pass, or a manual repair) never gets
    silently duplicated into a movie on a later pass just because that
    pass's season/episode resolution came up empty (e.g. a show with no
    EPG sub_title, whose Dispatcharr Recording object was created before a
    since-fixed capture bug and can never retroactively gain the data).
    Real bug found live 2026-07-28: the exact same General Hospital
    recording got reclassified as a duplicate movie on the very next import
    pass after being manually corrected, because nothing here checked
    first."""
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT provider_stream_id FROM episode_sources WHERE provider_id=?", (provider_id,)
        ).fetchall()
        conn.close()
        return {r["provider_stream_id"] for r in rows}
    finally:
        conn.close()


def bulk_import_plex_movies(provider_id: int, items: list[dict]) -> dict:
    """Plex counterpart to bulk_import_movies — one connection/transaction for
    the whole library instead of one round-trip per movie (same fix as
    bulk_place_movies_in_category: real-sized libraries time out otherwise).
    Plex hands back full detail up front, so this also writes genre/
    description/etc. in the same pass rather than needing a later enrichment
    step. items: [{name, year, provider_stream_id, container_extension, genre,
    description, director, cast_list, poster_url, last_enriched_at,
    auto_archive}, ...]

    auto_archive (see vod_importer._should_auto_archive, called with no
    category args -- Plex/Emby have no XC-style flat category list to filter
    on, only language rules apply here, see vod_manager-i4i) mirrors
    bulk_import_movies' upgrade-only-both-directions archive/unarchive
    semantics exactly -- see that function's docstring."""
    _WRITE_LOCK.acquire()
    try:
        conn = _connect()
        try:
            now = _now()
            created = 0
            matched = 0
            flagged = 0
            errors = 0
            archived = 0
            unarchived = 0
            # See bulk_import_movies's identical comment -- same fix, same reason.
            batch_size = 25
            for i, item in enumerate(items):
                try:
                    with _item_savepoint(conn):
                        name = item["name"]
                        year = item.get("year")
                        should_archive = bool(item.get("auto_archive"))
                        detail = {k: item.get(k) for k in _PLEX_DETAIL_FIELDS}
                        # See bulk_import_movies's identical did_create/did_match/did_flag
                        # comment -- folded into the real counters only after this item's
                        # last statement has actually succeeded.
                        did_create = did_match = did_flag = did_archive = did_unarchive = False
                        # Primary match: this exact provider+stream_id was already imported
                        # before -- reuse its established movie_id directly, UNCONDITIONALLY
                        # (checked before any name-based matching, not just for a blank
                        # name). Mirrors the identical fix in bulk_import_movies (see its
                        # docstring) -- this function had the same gap until now: only the
                        # blank-name path checked provider_stream_id first, so a title
                        # changing between Plex syncs (e.g. Plex's own metadata refresh, or
                        # this function's own detail write below) could silently duplicate
                        # a movie on the very next import instead of recognizing it via its
                        # stable Plex source id.
                        existing_source = conn.execute(
                            "SELECT movie_id FROM movie_sources WHERE provider_id=? AND provider_stream_id=?",
                            (provider_id, item["provider_stream_id"]),
                        ).fetchone()
                        if existing_source:
                            movie_id = existing_source["movie_id"]
                            did_match = True
                            sets, set_params = _plex_detail_update_sql(detail, item.get("tmdb_id"), item.get("preserve_existing_detail"))
                            conn.execute(f"UPDATE movies SET {sets}, updated_at=? WHERE id=?", (*set_params, now, movie_id))
                            existing = conn.execute(
                                "SELECT review_excluded, review_excluded_manual FROM movies WHERE id=?", (movie_id,)
                            ).fetchone()
                            if existing:
                                if should_archive and not existing["review_excluded"] and not existing["review_excluded_manual"]:
                                    conn.execute("UPDATE movies SET review_excluded=1 WHERE id=?", (movie_id,))
                                    conn.execute("DELETE FROM movie_category_placements WHERE movie_id=?", (movie_id,))
                                    did_archive = True
                                elif not should_archive and existing["review_excluded"] and not existing["review_excluded_manual"]:
                                    conn.execute("UPDATE movies SET review_excluded=0 WHERE id=?", (movie_id,))
                                    did_unarchive = True
                        elif not name.strip():
                            # Same guard as bulk_import_movies -- a blank name has no real
                            # identity to match on, so never match it against anything,
                            # including another blank one. Reaching this branch at all
                            # already means the existing_source check above found no
                            # established identity for this stream, so this is genuinely new.
                            placeholder = f"[Untitled] Plex · stream {item['provider_stream_id']}"
                            cur = conn.execute(
                                "INSERT INTO movies (name, year, needs_year_review, review_excluded, created_at) VALUES (?,?,?,?,?)",
                                (placeholder, year, 1, int(should_archive), now),
                            )
                            movie_id = cur.lastrowid
                            did_create = True
                            did_flag = True
                            did_archive = should_archive
                        else:
                            row = conn.execute(
                                "SELECT id, review_excluded, review_excluded_manual FROM movies WHERE name=? AND year IS ?",
                                (name, year),
                            ).fetchone()
                            if row:
                                movie_id = row["id"]
                                did_match = True
                                sets, set_params = _plex_detail_update_sql(detail, item.get("tmdb_id"), item.get("preserve_existing_detail"))
                                conn.execute(f"UPDATE movies SET {sets}, updated_at=? WHERE id=?", (*set_params, now, movie_id))
                                if should_archive and not row["review_excluded"] and not row["review_excluded_manual"]:
                                    conn.execute("UPDATE movies SET review_excluded=1 WHERE id=?", (movie_id,))
                                    conn.execute("DELETE FROM movie_category_placements WHERE movie_id=?", (movie_id,))
                                    did_archive = True
                            elif year is None:
                                # Same reasoning as bulk_import_movies. Still writes full detail
                                # even when flagged -- more info for whoever reviews it later.
                                candidates = conn.execute(
                                    "SELECT id, tmdb_id, review_excluded, review_excluded_manual FROM movies WHERE name=?", (name,)
                                ).fetchall()
                                # Requiring the sole candidate to already carry a
                                # confirmed tmdb_id (found live on @Knm's fork,
                                # "Inherit confirmed identities across providers"
                                # 2026-09-16): without a year OR a corroborating
                                # id, a same-name-only match is really just a
                                # coincidence between two DIFFERENT real titles
                                # that happen to share a name -- attaching a new
                                # source to it would be a silent wrong merge, not
                                # a real match. An unconfirmed candidate now falls
                                # through to the create-new-row branch below
                                # (same as zero candidates), which is exactly
                                # correct: a real title deserves its own row
                                # until something actually corroborates the
                                # match.
                                if len(candidates) == 1 and candidates[0]["tmdb_id"] and not _tmdb_ids_conflict(candidates[0]["tmdb_id"], item.get("tmdb_id")):
                                    movie_id = candidates[0]["id"]
                                    did_match = True
                                    sets, set_params = _plex_detail_update_sql(detail, item.get("tmdb_id"), item.get("preserve_existing_detail"))
                                    conn.execute(f"UPDATE movies SET {sets}, updated_at=? WHERE id=?", (*set_params, now, movie_id))
                                    if should_archive and not candidates[0]["review_excluded"] and not candidates[0]["review_excluded_manual"]:
                                        conn.execute("UPDATE movies SET review_excluded=1 WHERE id=?", (movie_id,))
                                        conn.execute("DELETE FROM movie_category_placements WHERE movie_id=?", (movie_id,))
                                        did_archive = True
                                else:
                                    cols = ["name", "year", "needs_year_review", "review_excluded", *detail.keys()]
                                    vals = [name, year, 1 if candidates else 0, int(should_archive), *detail.values()]
                                    if item.get("tmdb_id"):
                                        cols.append("tmdb_id")
                                        vals.append(item["tmdb_id"])
                                    placeholders = ", ".join("?" for _ in cols)
                                    cur = conn.execute(f"INSERT INTO movies ({', '.join(cols)}, created_at) VALUES ({placeholders}, ?)", (*vals, now))
                                    movie_id = cur.lastrowid
                                    did_create = True
                                    did_archive = should_archive
                                    if candidates:
                                        did_flag = True
                            else:
                                cols = ["name", "year", "review_excluded", *detail.keys()]
                                vals = [name, year, int(should_archive), *detail.values()]
                                if item.get("tmdb_id"):
                                    cols.append("tmdb_id")
                                    vals.append(item["tmdb_id"])
                                placeholders = ", ".join("?" for _ in cols)
                                cur = conn.execute(f"INSERT INTO movies ({', '.join(cols)}, created_at) VALUES ({placeholders}, ?)", (*vals, now))
                                movie_id = cur.lastrowid
                                did_create = True
                                did_archive = should_archive
                        conn.execute(
                            """INSERT INTO movie_sources (movie_id, provider_id, provider_stream_id, container_extension, plex_rating_key, file_size_bytes, provider_category_name, added_at, last_seen_at)
                           VALUES (?,?,?,?,?,?,?,?,?)
                           ON CONFLICT(provider_id, provider_stream_id) DO UPDATE SET
                               movie_id=excluded.movie_id, last_seen_at=excluded.last_seen_at, plex_rating_key=excluded.plex_rating_key,
                               file_size_bytes=excluded.file_size_bytes, provider_category_name=excluded.provider_category_name""",
                            (movie_id, provider_id, item["provider_stream_id"], item.get("container_extension", "mp4"), item.get("plex_rating_key"), item.get("file_size_bytes"), item.get("provider_category_name"), now, now),
                        )
                        created += did_create
                        matched += did_match
                        flagged += did_flag
                        archived += did_archive
                        unarchived += did_unarchive
                except Exception as exc:
                    errors += 1
                    logger.warning("[vod_db] bulk_import_plex_movies: skipped item name=%r stream_id=%r: %s",
                                    item.get("name"), item.get("provider_stream_id"), exc)
                if (i + 1) % batch_size == 0:
                    _commit_with_retry(conn)
                    # Release+reacquire between batches -- holding the lock for the
                    # WHOLE function (a large catalog can take many minutes) blocked
                    # every other writer with no timeout, which could exhaust the
                    # async thread pool if enough piled up waiting -- confirmed live
                    # 2026-07-31 as the cause of Dispatcharr's VOD detail-refresh
                    # requests hanging/500ing during a large concurrent import, fixed
                    # by matching the lock's hold window to one batch's real SQLite
                    # write-transaction span instead of the whole import.
                    _WRITE_LOCK.release()
                    _WRITE_LOCK.acquire()
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()
    finally:
        _WRITE_LOCK.release()
    return {"movies_created": created, "movies_matched": matched, "total": len(items), "flagged_for_review": flagged,
            "archived": archived, "unarchived": unarchived, "errors": errors}


def bulk_import_plex_series(provider_id: int, items: list[dict]) -> dict:
    """Plex counterpart to bulk_import_series — same single-transaction fix,
    and also writes every episode (Plex's allLeaves gives us all of them up
    front, unlike XC's lazy per-series fetch) in the same pass. items:
    [{name, year, provider_series_id, genre, description, director,
    cast_list, poster_url, last_enriched_at, auto_archive, episodes: [{season_number,
    episode_number, name, description, duration_secs, provider_stream_id,
    container_extension}, ...]}, ...]

    auto_archive -- see bulk_import_plex_movies' identical docstring note."""
    _WRITE_LOCK.acquire()
    try:
        conn = _connect()
        try:
            now = _now()
            series_created = 0
            series_matched = 0
            episodes_total = 0
            errors = 0
            episode_errors = 0
            archived = 0
            unarchived = 0
            batch_size = 20
            for i, item in enumerate(items):
                try:
                    with _item_savepoint(conn):
                        name = item["name"]
                        year = item.get("year")
                        should_archive = bool(item.get("auto_archive"))
                        detail = {k: item.get(k) for k in _PLEX_DETAIL_FIELDS}
                        # See bulk_import_movies's identical did_create/did_match comment --
                        # folded into the real counters only once the series-level
                        # statement that follows has actually succeeded.
                        did_create = did_match = did_archive = did_unarchive = False
                        # Primary match: this exact provider+series_id was already imported
                        # before -- reuse its established series_id directly, UNCONDITIONALLY
                        # (checked before any name-based matching, not just for a blank
                        # name). Mirrors the identical fix in bulk_import_series/
                        # bulk_import_plex_movies (see their docstrings) -- this function
                        # had the same gap until now: only the blank-name path checked
                        # import_provider_id/import_provider_series_id first, so a title
                        # changing between Plex syncs could silently duplicate a series on
                        # the very next import instead of recognizing it via its stable id.
                        existing = conn.execute(
                            "SELECT id, review_excluded, review_excluded_manual FROM series WHERE import_provider_id=? AND import_provider_series_id=?",
                            (provider_id, item.get("provider_series_id")),
                        ).fetchone()
                        if existing:
                            series_id = existing["id"]
                            sets, set_params = _plex_detail_update_sql(detail, item.get("tmdb_id"), item.get("preserve_existing_detail"))
                            conn.execute(f"UPDATE series SET {sets}, updated_at=? WHERE id=?", (*set_params, now, series_id))
                            did_match = True
                            if should_archive and not existing["review_excluded"] and not existing["review_excluded_manual"]:
                                conn.execute("UPDATE series SET review_excluded=1 WHERE id=?", (series_id,))
                                conn.execute("DELETE FROM series_category_placements WHERE series_id=?", (series_id,))
                                did_archive = True
                            elif not should_archive and existing["review_excluded"] and not existing["review_excluded_manual"]:
                                conn.execute("UPDATE series SET review_excluded=0 WHERE id=?", (series_id,))
                                did_unarchive = True
                        elif not name.strip():
                            # Same guard as bulk_import_series -- a blank name has no real
                            # identity to match on, so never match it against anything,
                            # including another blank one. Reaching this branch at all
                            # already means the existing check above found no established
                            # identity for this series, so this is genuinely new.
                            placeholder = f"[Untitled] Plex · series {item.get('provider_series_id')}"
                            cols = ["name", "year", "needs_year_review", "review_excluded", "import_provider_id", "import_provider_series_id", *detail.keys()]
                            vals = [placeholder, year, 1, int(should_archive), provider_id, item.get("provider_series_id"), *detail.values()]
                            if item.get("tmdb_id"):
                                cols.append("tmdb_id")
                                vals.append(item["tmdb_id"])
                            placeholders_sql = ", ".join("?" for _ in cols)
                            cur = conn.execute(f"INSERT INTO series ({', '.join(cols)}, created_at) VALUES ({placeholders_sql}, ?)", (*vals, now))
                            series_id = cur.lastrowid
                            did_create = True
                            did_archive = should_archive
                        else:
                            row = conn.execute(
                                "SELECT id, review_excluded, review_excluded_manual FROM series WHERE name=? AND year IS ?", (name, year),
                            ).fetchone()
                            if row:
                                series_id = row["id"]
                                sets, set_params = _plex_detail_update_sql(detail, item.get("tmdb_id"), item.get("preserve_existing_detail"))
                                conn.execute(f"UPDATE series SET {sets}, updated_at=? WHERE id=?", (*set_params, now, series_id))
                                did_match = True
                                if should_archive and not row["review_excluded"] and not row["review_excluded_manual"]:
                                    conn.execute("UPDATE series SET review_excluded=1 WHERE id=?", (series_id,))
                                    conn.execute("DELETE FROM series_category_placements WHERE series_id=?", (series_id,))
                                    did_archive = True
                            elif year is None:
                                # Same reasoning as bulk_import_plex_movies's identical
                                # branch -- a null year (rare for Plex/Emby, which
                                # almost always report a real one, but the norm for
                                # DVR-sourced series, which have no year signal at all
                                # -- see dispatcharr_dvr_importer.py) still deserves an
                                # exactly-one-candidate check rather than silently
                                # falling straight through to a plain insert with no
                                # disambiguation at all, unlike every other null-year
                                # match path in this codebase.
                                candidates = conn.execute(
                                    "SELECT id, tmdb_id, review_excluded, review_excluded_manual FROM series WHERE name=?", (name,)
                                ).fetchall()
                                if len(candidates) == 1 and not _tmdb_ids_conflict(candidates[0]["tmdb_id"], item.get("tmdb_id")):
                                    series_id = candidates[0]["id"]
                                    sets, set_params = _plex_detail_update_sql(detail, item.get("tmdb_id"), item.get("preserve_existing_detail"))
                                    conn.execute(f"UPDATE series SET {sets}, updated_at=? WHERE id=?", (*set_params, now, series_id))
                                    did_match = True
                                    if should_archive and not candidates[0]["review_excluded"] and not candidates[0]["review_excluded_manual"]:
                                        conn.execute("UPDATE series SET review_excluded=1 WHERE id=?", (series_id,))
                                        conn.execute("DELETE FROM series_category_placements WHERE series_id=?", (series_id,))
                                        did_archive = True
                                else:
                                    cols = ["name", "year", "needs_year_review", "review_excluded", "import_provider_id", "import_provider_series_id", *detail.keys()]
                                    vals = [name, year, 1 if candidates else 0, int(should_archive), provider_id, item.get("provider_series_id"), *detail.values()]
                                    if item.get("tmdb_id"):
                                        cols.append("tmdb_id")
                                        vals.append(item["tmdb_id"])
                                    placeholders = ", ".join("?" for _ in cols)
                                    cur = conn.execute(f"INSERT INTO series ({', '.join(cols)}, created_at) VALUES ({placeholders}, ?)", (*vals, now))
                                    series_id = cur.lastrowid
                                    did_create = True
                                    did_archive = should_archive
                            else:
                                cols = ["name", "year", "review_excluded", "import_provider_id", "import_provider_series_id", *detail.keys()]
                                vals = [name, year, int(should_archive), provider_id, item.get("provider_series_id"), *detail.values()]
                                if item.get("tmdb_id"):
                                    cols.append("tmdb_id")
                                    vals.append(item["tmdb_id"])
                                placeholders = ", ".join("?" for _ in cols)
                                cur = conn.execute(f"INSERT INTO series ({', '.join(cols)}, created_at) VALUES ({placeholders}, ?)", (*vals, now))
                                series_id = cur.lastrowid
                                did_create = True
                                did_archive = should_archive
                        series_created += did_create
                        series_matched += did_match
                        archived += did_archive
                        unarchived += did_unarchive

                        # Multi-provider failover: this Plex/Emby provider gets
                        # its own series_sources row too, same as the XC path in
                        # bulk_import_series -- a Plex-only provider never
                        # touches series.import_provider_id/import_provider_
                        # series_id (those stay whichever provider originally
                        # won that legacy "primary" slot), but Duplicate Finder
                        # groups/enrich_series read series_sources, so without
                        # this a Plex provider carrying a series shared with an
                        # XC provider would show episode_sources rows but zero
                        # series_sources rows.
                        if item.get("provider_series_id") is not None:
                            conn.execute(
                                "INSERT INTO series_sources (series_id, provider_id, provider_series_id, provider_category_name, raw_name, language, added_at, last_seen_at) "
                                "VALUES (?,?,?,?,?,?,?,?) "
                                "ON CONFLICT(provider_id, provider_series_id) DO UPDATE SET "
                                "series_id=excluded.series_id, provider_category_name=excluded.provider_category_name, "
                                "last_seen_at=excluded.last_seen_at",
                                (series_id, provider_id, item.get("provider_series_id"), item.get("provider_category_name"), item.get("name"),
                                 _source_language(item.get("name"), item.get("provider_category_name")), now, now),
                            )

                        for ep in item.get("episodes", []):
                            # A separate inner savepoint -- one malformed episode
                            # (missing season/episode number, bad stream id) must not
                            # roll back the series row or its other, good episodes.
                            try:
                                with _item_savepoint(conn):
                                    erow = conn.execute(
                                        "SELECT id FROM episodes WHERE series_id=? AND season_number=? AND episode_number=?",
                                        (series_id, ep["season_number"], ep["episode_number"]),
                                    ).fetchone()
                                    if erow:
                                        episode_id = erow["id"]
                                        if item.get("preserve_existing_detail"):
                                            # Library source: never overwrite a TMDB-enriched
                                            # episode name/description with our placeholder.
                                            conn.execute(
                                                "UPDATE episodes SET description=COALESCE(?, description), duration_secs=COALESCE(?, duration_secs), updated_at=? WHERE id=?",
                                                (ep.get("description"), ep.get("duration_secs"), now, episode_id),
                                            )
                                        else:
                                            conn.execute(
                                                "UPDATE episodes SET name=CASE WHEN name_locked=1 THEN name ELSE ? END, description=?, duration_secs=?, updated_at=? WHERE id=?",
                                                (ep["name"], ep.get("description"), ep.get("duration_secs"), now, episode_id),
                                            )
                                    else:
                                        cur = conn.execute(
                                            "INSERT INTO episodes (series_id, season_number, episode_number, name, description, duration_secs, created_at) VALUES (?,?,?,?,?,?,?)",
                                            (series_id, ep["season_number"], ep["episode_number"], ep["name"], ep.get("description"), ep.get("duration_secs"), now),
                                        )
                                        episode_id = cur.lastrowid
                                    conn.execute(
                                        """INSERT INTO episode_sources (episode_id, provider_id, provider_stream_id, container_extension, plex_rating_key, file_size_bytes, provider_category_name, added_at, last_seen_at)
                                       VALUES (?,?,?,?,?,?,?,?,?)
                                       ON CONFLICT(provider_id, provider_stream_id) DO UPDATE SET
                                           episode_id=excluded.episode_id, last_seen_at=excluded.last_seen_at, plex_rating_key=excluded.plex_rating_key,
                                           file_size_bytes=excluded.file_size_bytes, provider_category_name=excluded.provider_category_name""",
                                        # Unlike XC (per-episode category unknown until enrich_series
                                        # lazily fetches it, see that function's docstring), Plex/Emby
                                        # already know every episode up front -- the series-level
                                        # item's own category_name (GH#9) applies directly here, no
                                        # staging through series.provider_category_name needed.
                                        (episode_id, provider_id, ep["provider_stream_id"], ep.get("container_extension", "mp4"), ep.get("plex_rating_key"), ep.get("file_size_bytes"), item.get("provider_category_name"), now, now),
                                    )
                                    episodes_total += 1
                            except Exception as exc:
                                episode_errors += 1
                                logger.warning("[vod_db] bulk_import_plex_series: skipped episode series=%r s%re%r: %s",
                                                name, ep.get("season_number"), ep.get("episode_number"), exc)
                except Exception as exc:
                    errors += 1
                    logger.warning("[vod_db] bulk_import_plex_series: skipped item name=%r series_id=%r: %s",
                                    item.get("name"), item.get("provider_series_id"), exc)
                if (i + 1) % batch_size == 0:
                    _commit_with_retry(conn)
                    # Release+reacquire between batches -- holding the lock for the
                    # WHOLE function (a large catalog can take many minutes) blocked
                    # every other writer with no timeout, which could exhaust the
                    # async thread pool if enough piled up waiting -- confirmed live
                    # 2026-07-31 as the cause of Dispatcharr's VOD detail-refresh
                    # requests hanging/500ing during a large concurrent import, fixed
                    # by matching the lock's hold window to one batch's real SQLite
                    # write-transaction span instead of the whole import.
                    _WRITE_LOCK.release()
                    _WRITE_LOCK.acquire()
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()
    finally:
        _WRITE_LOCK.release()
    return {"series_created": series_created, "series_matched": series_matched, "episodes_imported": episodes_total,
            "archived": archived, "unarchived": unarchived, "errors": errors, "episode_errors": episode_errors}


# ── Metadata rewrite rules ───────────────────────────────────────────────────
# Regex find/replace applied to imported title text — e.g. stripping a
# provider's own "4K: " quality-tier prefix so it matches the plain title for
# dedup purposes. Rules are content-agnostic about WHERE they run (import vs.
# enrichment); vod_importer.py calls get_active_rules_for_field at each point
# a given field's value is actually set.

REWRITABLE_FIELDS = ("name", "genre", "description", "director", "cast_list", "country")


def create_metadata_rule(
    content_type: str, field: str, pattern: str, replacement: str = "", sort_order: int = 0, is_regex: bool = False,
) -> int:
    """is_regex defaults to False (literal-text matching) -- see this
    column's migration comment for why literal is the safer default."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            cur = conn.execute(
                "INSERT INTO metadata_rules (content_type, field, pattern, replacement, sort_order, is_regex, created_at) VALUES (?,?,?,?,?,?,?)",
                (content_type, field, pattern, replacement, sort_order, int(is_regex), _now()),
            )
            rule_id = cur.lastrowid
            _commit_with_retry(conn)
            conn.close()
            return rule_id
        finally:
            conn.close()


def list_metadata_rules(content_type: str | None = None) -> list[dict]:
    conn = _connect()
    try:
        if content_type:
            rows = conn.execute(
                "SELECT * FROM metadata_rules WHERE content_type IN (?, 'both') ORDER BY sort_order, id",
                (content_type,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM metadata_rules ORDER BY sort_order, id").fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def delete_metadata_rule(rule_id: int) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("DELETE FROM metadata_rules WHERE id=?", (rule_id,))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def set_metadata_rule_active(rule_id: int, is_active: bool) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE metadata_rules SET is_active=? WHERE id=?", (int(is_active), rule_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def get_active_rules_for_field(content_type: str, field: str) -> list[dict]:
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT * FROM metadata_rules WHERE content_type IN (?, 'both') AND field=? AND is_active=1 ORDER BY sort_order, id",
            (content_type, field),
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _effective_pattern(rule: dict) -> str:
    """A literal-text rule (the default -- see is_regex's migration
    comment) matches its pattern as plain text, escaped so no character in
    it is ever treated as regex syntax. Only a rule explicitly marked
    is_regex=1 gets its pattern used as raw regex."""
    return rule["pattern"] if rule.get("is_regex") else re.escape(rule["pattern"])



# Keyed by (id, pattern, is_regex) so a bad pattern logs once per distinct
# rule, not once per row it's applied to -- apply_rules_to_value runs inside
# per-item loops (bulk import, bulk enrich, preview_metadata_rule's pool
# scan), and a single invalid regex applied across a 195k-movie pool used
# to produce one warning per movie (200k+ log lines from a single bad
# preview click, real user report 2026-09-02). No TTL/eviction needed --
# process-lifetime is fine, and the set stays tiny (bounded by how many
# distinct bad patterns ever get tried).
_WARNED_BAD_PATTERNS: set[tuple] = set()


def apply_rules_to_value(value: str | None, rules: list[dict]) -> str | None:
    if not value or not rules:
        return value
    for r in rules:
        try:
            value = re.sub(_effective_pattern(r), r["replacement"], value)
        except re.error as exc:
            key = (r.get("id"), r["pattern"], bool(r.get("is_regex")))
            if key not in _WARNED_BAD_PATTERNS:
                _WARNED_BAD_PATTERNS.add(key)
                logger.warning("[vod_db] bad metadata rule pattern id=%s: %s", r.get("id"), exc)
    return value


def preview_metadata_rule(content_type: str, field: str, pattern: str, replacement: str, is_regex: bool, limit: int = 10) -> dict:
    """Ad-hoc preview of one candidate rule against the current pool --
    doesn't need to be saved as a real rule first. `field` is caller-
    controlled and gets interpolated into the SELECT below, so it's
    validated against REWRITABLE_FIELDS here rather than trusting the
    route layer alone -- this function has to be safe to call on its own.
    Real user request 2026-07-31, alongside is_regex/apply_metadata_rules_
    to_pool's blast-radius guard: a rule meant to strip a literal string
    had no way to check what it would actually match before committing it
    against the whole pool."""
    if field not in REWRITABLE_FIELDS:
        raise ValueError(f"field must be one of {REWRITABLE_FIELDS}")
    table = "movies" if content_type == "movie" else "series"
    fake_rule = {"pattern": pattern, "replacement": replacement, "is_regex": is_regex}

    conn = _connect()
    try:
        rows = conn.execute(f"SELECT id, {field} FROM {table}").fetchall()
        conn.close()

        samples = []
        match_count = 0
        for row in rows:
            old = row[field]
            new = apply_rules_to_value(old, [fake_rule])
            if new != old:
                match_count += 1
                if len(samples) < limit:
                    samples.append({"id": row["id"], "before": old, "after": new})
        return {"total_pool": len(rows), "match_count": match_count, "samples": samples}
    finally:
        conn.close()


# A real "strip this prefix" rule should only ever touch a small slice of
# the pool -- anything past this fraction (floor'd so a small pool isn't
# blocked by a handful of legitimate matches) is disproportionate enough to
# warrant a second look before committing, not an automatic pass-through.
_POOL_APPLY_BLAST_RADIUS_FRACTION = 0.05
_POOL_APPLY_BLAST_RADIUS_FLOOR = 50


def apply_metadata_rules_to_pool(content_type: str, force: bool = False) -> dict:
    """Re-applies all active rules for this content_type against the whole
    already-imported pool — same 'fix what's already there' pattern as the
    year-dedup and enrichment bulk-runs. Movies/series only (episodes don't
    carry independently rewritable text beyond what their parent set).

    Real bug found live 2026-07-31: this used to commit unconditionally,
    with no preview and no confirmation of scale -- a rule meant to strip a
    literal string (e.g. "EN| ") but written with an unescaped regex
    metacharacter (a bare "|" meaning "EN" OR an empty string, not the
    literal text "EN|") would silently rewrite far more of the pool than
    intended, with the first sign of trouble being the result count after
    the fact. force=False (the default) blocks and returns samples instead
    of committing whenever the change set is disproportionately large;
    the caller re-calls with force=True to proceed anyway once they've seen
    the samples. See preview_metadata_rule for checking a rule BEFORE
    saving it in the first place, which is the safer path for anything
    correcting the earlier fix's own damage."""
    with _WRITE_LOCK:
        table = "movies" if content_type == "movie" else "series"
        rules_by_field: dict[str, list[dict]] = {}
        for field in REWRITABLE_FIELDS:
            rules = get_active_rules_for_field(content_type, field)
            if rules:
                rules_by_field[field] = rules
        if not rules_by_field:
            return {"blocked": False, "checked": 0, "changed": 0}

        conn = _connect()
        try:
            # Real bug found live 2026-07-31: a pool-wide rule apply overwrote name
            # with no record of what it replaced whenever raw_name hadn't already
            # been captured at import -- true for basically any pre-existing
            # catalog, since raw_name tracking is new. That's the exact case the
            # raw_name revert feature (built the same night) exists to protect
            # against, so this fetches raw_name (series only -- see below) to
            # backfill it from the about-to-be-overwritten name, and never touches
            # a raw_name that's already set.
            backfill_name = content_type == "series" and "name" in rules_by_field
            cols = ["id", *rules_by_field.keys()]
            if backfill_name and "raw_name" not in cols:
                cols.append("raw_name")
            rows = [dict(r) for r in conn.execute(f"SELECT {', '.join(cols)} FROM {table}").fetchall()]

            pending: dict[int, dict] = {}
            samples = []
            for row in rows:
                updates = {}
                for field, rules in rules_by_field.items():
                    new_val = apply_rules_to_value(row[field], rules)
                    if new_val != row[field]:
                        updates[field] = new_val
                if updates:
                    if backfill_name and "name" in updates and not row.get("raw_name"):
                        updates["raw_name"] = row["name"]
                    pending[row["id"]] = updates
                    if len(samples) < 10:
                        samples.append({"id": row["id"], "changes": updates})

            threshold = max(_POOL_APPLY_BLAST_RADIUS_FLOOR, round(len(rows) * _POOL_APPLY_BLAST_RADIUS_FRACTION))
            if not force and len(pending) > threshold:
                conn.close()
                return {"blocked": True, "checked": len(rows), "changed": len(pending), "threshold": threshold, "samples": samples}

            # Movies have no single raw_name of their own -- it's captured per
            # SOURCE (a movie can have arrived from more than one provider under
            # different raw names), so the equivalent backfill for a movie whose
            # name is about to change is onto each of its sources that doesn't
            # already have its own raw_name, using the movie's current (pre-rule)
            # name as the best available record of what it was.
            if content_type == "movie" and "name" in rules_by_field:
                old_name_by_id = {row["id"]: row["name"] for row in rows}
                for row_id, updates in pending.items():
                    if "name" in updates:
                        conn.execute(
                            "UPDATE movie_sources SET raw_name=? WHERE movie_id=? AND raw_name IS NULL",
                            (old_name_by_id[row_id], row_id),
                        )

            for row_id, updates in pending.items():
                sets = ", ".join(f"{f}=?" for f in updates)
                conn.execute(f"UPDATE {table} SET {sets} WHERE id=?", (*updates.values(), row_id))
            _commit_with_retry(conn)
            conn.close()
            return {"blocked": False, "checked": len(rows), "changed": len(pending)}
        finally:
            conn.close()


# ── Merging duplicate pool entries ──────────────────────────────────────────
# Used both by the one-time null-year-duplicate cleanup and by the year-review
# resolve flow (a flagged item's year turns out to match an existing entry).
# `into_id`'s own row (name/year/genre/etc.) is left untouched -- it's treated
# as authoritative; `from_id` only ever contributes its sources/episodes/
# placements before being deleted, never overwrites into_id's metadata.

def _merge_movie_row(conn: sqlite3.Connection, from_id: int, into_id: int) -> None:
    """The actual reassign-then-delete SQL for one movie merge, against an
    already-open connection -- no lock/connect/commit/close of its own, so a
    caller merging many pairs in one request (see merge_duplicate_groups_bulk)
    can batch them all into a single transaction instead of paying a fresh
    connection + WAL fsync per pair. merge_movie (single-item) wraps this with
    its own lock/connect/commit for the ordinary one-at-a-time UI path."""
    from_row = conn.execute("SELECT name, year, tmdb_id FROM movies WHERE id=?", (from_id,)).fetchone()
    into_row = conn.execute("SELECT name, year, tmdb_id FROM movies WHERE id=?", (into_id,)).fetchone()
    if not from_row or not into_row:
        # Found live 2026-09-15: two concurrent auto-merges of the same
        # tmdb_id cluster in opposite directions can each pass their own
        # pre-lock "still exists" check (see auto_merge_movie_by_tmdb) and
        # then both reach here -- whichever runs second finds its from_id
        # or into_id already deleted by the first. That check is a TOCTOU
        # race by construction (it can't hold _WRITE_LOCK across the gap
        # back to the caller); THIS check, taken while already holding the
        # lock and right before the writes that would otherwise hit a
        # FOREIGN KEY failure, is the actual atomic guard. No-op instead of
        # raising -- the other concurrent merge already achieved the same
        # end state.
        logger.warning(
            "[merge_movie] id=%s -> id=%s skipped -- one side no longer exists "
            "(already merged by a concurrent auto-merge)", from_id, into_id,
        )
        return
    # This permanently deletes `from_id` below (its sources/placements move
    # to `into_id` first) -- irreversible outside a DB backup, so a merge
    # triggered by a bad tmdb_id match (GH issue #6) leaves no trace to
    # diagnose without this. Logged as a warning, not info, since a merge
    # between two rows that don't actually share a tmdb_id is exactly the
    # signature of a false match, not a routine dedup.
    logger.warning(
        "[merge_movie] id=%s (%r, year=%s, tmdb_id=%s) merging into id=%s (%r, year=%s, tmdb_id=%s) -- from_id row will be deleted",
        from_id, from_row["name"] if from_row else None, from_row["year"] if from_row else None, from_row["tmdb_id"] if from_row else None,
        into_id, into_row["name"] if into_row else None, into_row["year"] if into_row else None, into_row["tmdb_id"] if into_row else None,
    )
    # movie_sources has no per-movie uniqueness (UNIQUE is (provider_id,
    # provider_stream_id) only) -- a plain reassignment can never collide.
    conn.execute("UPDATE movie_sources SET movie_id=? WHERE movie_id=?", (into_id, from_id))

    placements = conn.execute(
        "SELECT category_id FROM movie_category_placements WHERE movie_id=?", (from_id,)
    ).fetchall()
    for p in placements:
        target_has_it = conn.execute(
            "SELECT 1 FROM movie_category_placements WHERE movie_id=? AND category_id=?",
            (into_id, p["category_id"]),
        ).fetchone()
        if target_has_it:
            conn.execute(
                "DELETE FROM movie_category_placements WHERE movie_id=? AND category_id=?",
                (from_id, p["category_id"]),
            )
        else:
            conn.execute(
                "UPDATE movie_category_placements SET movie_id=? WHERE movie_id=? AND category_id=?",
                (into_id, from_id, p["category_id"]),
            )

    conn.execute(
        "DELETE FROM tmdb_auto_match WHERE content_type='movie' AND item_id IN (?,?)",
        (from_id, into_id),
    )
    conn.execute("DELETE FROM movies WHERE id=?", (from_id,))


def merge_movie(from_id: int, into_id: int) -> None:
    """Holds _WRITE_LOCK for the whole operation -- see delete_provider's
    docstring for why an unlocked `movies` delete here can race a concurrent
    import and cause its inserts to fail with a FOREIGN KEY error.

    conn.close() is in a finally (found live 2026-09-15): two concurrent
    auto-merges of the same tmdb_id pair in opposite directions can hit a
    real FOREIGN KEY failure here (from_id already deleted by the other
    merge) -- without the finally, that exception skipped conn.close(),
    leaking an open connection that still held the WAL write lock until
    Python GC eventually collected it, which then surfaced as spurious
    'database is locked' on the NEXT unrelated writer as collateral damage,
    not just failing this one merge."""
    if from_id == into_id:
        return
    with _WRITE_LOCK:
        conn = _connect()
        try:
            _merge_movie_row(conn, from_id, into_id)
            _commit_with_retry(conn)
        finally:
            conn.close()


def _merge_series_row(conn: sqlite3.Connection, from_id: int, into_id: int) -> None:
    """The actual reassign-then-delete SQL for one series merge, against an
    already-open connection -- see _merge_movie_row's identical docstring for
    why this exists separately from merge_series (single-item)."""
    from_row = conn.execute("SELECT name, year, tmdb_id FROM series WHERE id=?", (from_id,)).fetchone()
    into_row = conn.execute("SELECT name, year, tmdb_id FROM series WHERE id=?", (into_id,)).fetchone()
    if not from_row or not into_row:
        # See _merge_movie_row's identical note -- same concurrent-opposite-
        # direction-merge race, same atomic no-op guard.
        logger.warning(
            "[merge_series] id=%s -> id=%s skipped -- one side no longer exists "
            "(already merged by a concurrent auto-merge)", from_id, into_id,
        )
        return
    # See merge_movie's identical logging comment -- same irreversible-delete risk.
    logger.warning(
        "[merge_series] id=%s (%r, year=%s, tmdb_id=%s) merging into id=%s (%r, year=%s, tmdb_id=%s) -- from_id row will be deleted",
        from_id, from_row["name"] if from_row else None, from_row["year"] if from_row else None, from_row["tmdb_id"] if from_row else None,
        into_id, into_row["name"] if into_row else None, into_row["year"] if into_row else None, into_row["tmdb_id"] if into_row else None,
    )

    from_episodes = conn.execute(
        "SELECT id, season_number, episode_number FROM episodes WHERE series_id=?", (from_id,)
    ).fetchall()
    for ep in from_episodes:
        target_ep = conn.execute(
            "SELECT id FROM episodes WHERE series_id=? AND season_number=? AND episode_number=?",
            (into_id, ep["season_number"], ep["episode_number"]),
        ).fetchone()
        if target_ep:
            # Both sides already have this episode -- move from's sources
            # onto into's existing episode row, then drop from's now-empty
            # episode (episode_sources cascades on the episodes delete).
            conn.execute(
                "UPDATE episode_sources SET episode_id=? WHERE episode_id=?",
                (target_ep["id"], ep["id"]),
            )
            conn.execute("DELETE FROM episodes WHERE id=?", (ep["id"],))
        else:
            # into doesn't have this episode yet -- just move it over wholesale.
            conn.execute("UPDATE episodes SET series_id=? WHERE id=?", (into_id, ep["id"]))

    placements = conn.execute(
        "SELECT category_id FROM series_category_placements WHERE series_id=?", (from_id,)
    ).fetchall()
    for p in placements:
        target_has_it = conn.execute(
            "SELECT 1 FROM series_category_placements WHERE series_id=? AND category_id=?",
            (into_id, p["category_id"]),
        ).fetchone()
        if target_has_it:
            conn.execute(
                "DELETE FROM series_category_placements WHERE series_id=? AND category_id=?",
                (from_id, p["category_id"]),
            )
        else:
            conn.execute(
                "UPDATE series_category_placements SET series_id=? WHERE series_id=? AND category_id=?",
                (into_id, from_id, p["category_id"]),
            )

    # series_sources cascades on the series delete below -- move them first,
    # or the next import no longer recognises from's provider shows and
    # re-creates them. UNIQUE is (provider_id, provider_series_id), so this
    # can't conflict.
    conn.execute("UPDATE series_sources SET series_id=? WHERE series_id=?", (into_id, from_id))
    conn.execute(
        "DELETE FROM tmdb_auto_match WHERE content_type='series' AND item_id IN (?,?)",
        (from_id, into_id),
    )
    conn.execute("DELETE FROM series WHERE id=?", (from_id,))


def merge_series(from_id: int, into_id: int) -> None:
    """Holds _WRITE_LOCK for the whole operation -- see delete_provider's
    docstring for why an unlocked `series` delete here can race a concurrent
    import and cause its inserts to fail with a FOREIGN KEY error.

    conn.close() is in a finally -- see merge_movie's identical note (same
    live-found leaked-connection-on-exception issue, same fix)."""
    if from_id == into_id:
        return
    with _WRITE_LOCK:
        conn = _connect()
        try:
            _merge_series_row(conn, from_id, into_id)
            _commit_with_retry(conn)
        finally:
            conn.close()


def _source_languages(conn: sqlite3.Connection, sources_table: str, fk_column: str, row_id: int) -> set[str]:
    """Distinct COALESCE(language,'EN') values across a movie's/series'
    _sources rows -- the merge-gate's view of "what language(s) does this
    card actually carry", since movies/series themselves have no language
    column of their own. COALESCE-to-EN matches _source_language's own
    untagged-source default, so a row with no sources yet (or only untagged
    ones) reads as {"EN"}, same as a freshly-tagged EN source -- this is what
    makes an untagged variant merge-compatible with an explicit EN variant
    per the untagged-defaults-to-EN rule."""
    rows = conn.execute(
        f"SELECT DISTINCT COALESCE(language, 'EN') AS lang FROM {sources_table} WHERE {fk_column}=?",
        (row_id,),
    ).fetchall()
    return {row["lang"] for row in rows} or {"EN"}


def _group_source_languages_by_conflict(conn: sqlite3.Connection, sources_table: str, fk_column: str, row_id: int) -> list[dict]:
    """Union-chains a single movie's/series' own movie_sources/series_sources
    rows by COALESCE(language,'EN') -- the retroactive counterpart to
    _split_by_language_conflict above (that one splits a set of DUPLICATE
    CANDIDATE rows apart before a merge; this one splits a single ALREADY-
    MERGED row's own sources apart, for movie_language_split_dry_run_report/
    series_language_split_dry_run_report to find catalog entries merged back
    when auto_merge_movie_by_tmdb/auto_merge_series_by_tmdb gated on tmdb_id
    alone, before _split_by_language_conflict's language gate existed).
    Same union-not-exact-set-equality grouping as that function: {EN},
    {EN,ES}, {ES} sources all end up in one group (the middle one bridges
    them), not three. Returns one dict per resulting language group:
    {"langs": set[str], "source_ids": list[int]}, largest group first (ties
    broken by lowest source id, for determinism) -- callers keep group [0]
    on the original row and split the rest off into new rows."""
    rows = conn.execute(
        f"SELECT id, COALESCE(language, 'EN') AS lang FROM {sources_table} WHERE {fk_column}=?",
        (row_id,),
    ).fetchall()

    groups: list[dict] = []
    for row in rows:
        row_langs = {row["lang"]}
        joined = False
        for g in groups:
            if _languages_overlap(g["langs"], row_langs):
                g["source_ids"].append(row["id"])
                g["langs"] |= row_langs
                joined = True
                break
        if not joined:
            groups.append({"langs": row_langs, "source_ids": [row["id"]]})

    groups.sort(key=lambda g: (-len(g["source_ids"]), min(g["source_ids"])))
    return groups


def _row_columns_to_copy(table: str) -> list[str]:
    """Every real column on `table` except id/created_at/updated_at -- for
    cloning a movies/series row when splitting one language group off into
    a brand-new row. Read from the live schema (PRAGMA table_info) rather
    than a hardcoded list so a future column addition is copied
    automatically instead of silently dropped."""
    conn = _connect()
    try:
        cols = [r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()
                if r["name"] not in ("id", "created_at", "updated_at")]
        conn.close()
        return cols
    finally:
        conn.close()


def _movie_language_split_candidates(conn: sqlite3.Connection) -> list[int]:
    """Cheap first pass: only movies whose sources carry more than one
    distinct COALESCE(language,'EN') value at all can possibly be a split
    candidate -- the overwhelming majority of a real catalog has exactly
    one, so this SQL-side prefilter avoids running the full per-row
    union-conflict grouping (_group_source_languages_by_conflict) against
    every movie just to find the rare few actually worth it."""
    rows = conn.execute("""
        SELECT movie_id FROM movie_sources
        GROUP BY movie_id
        HAVING COUNT(DISTINCT COALESCE(language, 'EN')) > 1
    """).fetchall()
    return [r["movie_id"] for r in rows]


def movie_language_split_dry_run_report(sample_size: int = 20) -> dict:
    """Reports every existing movie whose movie_sources span more than one
    non-overlapping language group (see _group_source_languages_by_conflict)
    -- these were auto-merged together back when auto_merge_movie_by_tmdb
    gated on a shared tmdb_id alone, before the language gate
    (_split_by_language_conflict) existed to keep it from happening for new
    merges. Read-only -- see apply_movie_language_split for the actual
    re-split. {"count": N, "sample": [{"movie_id", "name",
    "groups": [{"languages": [...], "source_count": N}, ...]}, ...]}."""
    conn = _connect()
    try:
        candidates = []
        for movie_id in _movie_language_split_candidates(conn):
            groups = _group_source_languages_by_conflict(conn, "movie_sources", "movie_id", movie_id)
            if len(groups) <= 1:
                continue
            row = conn.execute("SELECT name FROM movies WHERE id=?", (movie_id,)).fetchone()
            if not row:
                continue
            candidates.append({
                "movie_id": movie_id,
                "name": row["name"],
                "groups": [{"languages": sorted(g["langs"]), "source_count": len(g["source_ids"])} for g in groups],
            })
        conn.close()
        return {"count": len(candidates), "sample": candidates[:sample_size]}
    finally:
        conn.close()


def apply_movie_language_split() -> dict:
    """Re-splits every movie found by movie_language_split_dry_run_report:
    the largest language group stays on the original row, every other group
    gets a brand-new movie row (cloned from the original -- name/year/
    tmdb_id/poster/etc, see _row_columns_to_copy) with that group's
    movie_sources reassigned onto it and the original's category placements
    copied (not moved -- both language editions belong in whatever
    categories the merged row was already in). Safe to re-run -- once every
    movie's sources agree on language, it's a no-op. Returns {"movies_split":
    N, "rows_created": N}."""
    copy_cols = _row_columns_to_copy("movies")
    movies_split = 0
    rows_created = 0
    with _WRITE_LOCK:
        conn = _connect()
        try:
            candidate_ids = _movie_language_split_candidates(conn)
            for movie_id in candidate_ids:
                groups = _group_source_languages_by_conflict(conn, "movie_sources", "movie_id", movie_id)
                if len(groups) <= 1:
                    continue
                original = conn.execute(f"SELECT {', '.join(copy_cols)} FROM movies WHERE id=?", (movie_id,)).fetchone()
                if not original:
                    continue
                placements = [r["category_id"] for r in conn.execute(
                    "SELECT category_id FROM movie_category_placements WHERE movie_id=?", (movie_id,)
                ).fetchall()]
                for group in groups[1:]:
                    now = _now()
                    placeholders = ", ".join("?" * len(copy_cols))
                    cur = conn.execute(
                        f"INSERT INTO movies ({', '.join(copy_cols)}, created_at, updated_at) VALUES ({placeholders}, ?, ?)",
                        (*[original[c] for c in copy_cols], now, now),
                    )
                    new_id = cur.lastrowid
                    placeholders = ",".join("?" * len(group["source_ids"]))
                    conn.execute(
                        f"UPDATE movie_sources SET movie_id=? WHERE id IN ({placeholders})",
                        (new_id, *group["source_ids"]),
                    )
                    # place_movie_in_category owns export_stream_id
                    # generation (a NOT NULL UNIQUE the raw INSERT this
                    # replaced didn't know how to fill in), but it opens
                    # its own connection and does its own BEGIN IMMEDIATE --
                    # which deadlocks against this function's still-open
                    # transaction on `conn`. Commit first so the new row it
                    # needs to see (and the write lock it needs to take) are
                    # both actually available.
                    _commit_with_retry(conn)
                    for category_id in placements:
                        # Its needs-year-review/archived guards can raise
                        # ValueError -- normally impossible here (an
                        # archived original strips its own placements
                        # before this loop ever sees them), but one
                        # unexpected candidate must not abort every other
                        # movie's split in the same batch.
                        try:
                            place_movie_in_category(new_id, category_id)
                        except ValueError as exc:
                            logger.warning("[apply_movie_language_split] movie_id=%s: couldn't place split-off row %s in category %s: %s",
                                            movie_id, new_id, category_id, exc)
                    rows_created += 1
                movies_split += 1
                if (movies_split % 25) == 0:
                    _commit_with_retry(conn)
                    _WRITE_LOCK.release()
                    _WRITE_LOCK.acquire()
            _commit_with_retry(conn)
        finally:
            conn.close()
    return {"movies_split": movies_split, "rows_created": rows_created}


def _series_language_split_candidates(conn: sqlite3.Connection) -> list[int]:
    """series_sources counterpart to _movie_language_split_candidates."""
    rows = conn.execute("""
        SELECT series_id FROM series_sources
        GROUP BY series_id
        HAVING COUNT(DISTINCT COALESCE(language, 'EN')) > 1
    """).fetchall()
    return [r["series_id"] for r in rows]


def series_language_split_dry_run_report(sample_size: int = 20) -> dict:
    """series counterpart to movie_language_split_dry_run_report, grouping
    by series_sources instead of movie_sources. See apply_series_language_
    split for the actual re-split (episodes included)."""
    conn = _connect()
    try:
        candidates = []
        for series_id in _series_language_split_candidates(conn):
            groups = _group_source_languages_by_conflict(conn, "series_sources", "series_id", series_id)
            if len(groups) <= 1:
                continue
            row = conn.execute("SELECT name FROM series WHERE id=?", (series_id,)).fetchone()
            if not row:
                continue
            candidates.append({
                "series_id": series_id,
                "name": row["name"],
                "groups": [{"languages": sorted(g["langs"]), "source_count": len(g["source_ids"])} for g in groups],
            })
        conn.close()
        return {"count": len(candidates), "sample": candidates[:sample_size]}
    finally:
        conn.close()


def apply_series_language_split() -> dict:
    """Re-splits every series found by series_language_split_dry_run_report.
    Same shape as apply_movie_language_split (largest group stays, every
    other group gets a new series row with series_sources reassigned and
    category placements copied), plus episode handling series_sources alone
    doesn't need: for every episode of the original series, whichever of
    its episode_sources belong to the group being split off (by their own
    language when they have one, else by provider) move with it -- into a matching (season, episode) row on the new
    series, created if it doesn't have one yet, same reassign-or-merge
    pattern _merge_series_row uses in the opposite direction. An episode
    left with zero remaining episode_sources on the original series (all of
    them moved) is purged, same as any other now-sourceless episode.
    import_provider_id/import_provider_series_id are left NULL on the new
    row rather than guessed -- the normal periodic re-sync re-establishes
    them the next time that provider's catalog is processed. Safe to
    re-run. Returns {"series_split": N, "rows_created": N}."""
    copy_cols = _row_columns_to_copy("series")
    copy_cols = [c for c in copy_cols if c not in ("import_provider_id", "import_provider_series_id")]
    series_split = 0
    rows_created = 0
    with _WRITE_LOCK:
        conn = _connect()
        try:
            candidate_ids = _series_language_split_candidates(conn)
            for series_id in candidate_ids:
                groups = _group_source_languages_by_conflict(conn, "series_sources", "series_id", series_id)
                if len(groups) <= 1:
                    continue
                original = conn.execute(f"SELECT {', '.join(copy_cols)} FROM series WHERE id=?", (series_id,)).fetchone()
                if not original:
                    continue
                placements = [r["category_id"] for r in conn.execute(
                    "SELECT category_id FROM series_category_placements WHERE series_id=?", (series_id,)
                ).fetchall()]
                all_langs = set().union(*(g["langs"] for g in groups))
                for group in groups[1:]:
                    now = _now()
                    placeholders = ", ".join("?" * len(copy_cols))
                    cur = conn.execute(
                        f"INSERT INTO series ({', '.join(copy_cols)}, created_at, updated_at) VALUES ({placeholders}, ?, ?)",
                        (*[original[c] for c in copy_cols], now, now),
                    )
                    new_series_id = cur.lastrowid
                    source_placeholders = ",".join("?" * len(group["source_ids"]))
                    moved_provider_ids = {
                        r["provider_id"] for r in conn.execute(
                            f"SELECT DISTINCT provider_id FROM series_sources WHERE id IN ({source_placeholders})",
                            group["source_ids"],
                        ).fetchall()
                    }
                    conn.execute(
                        f"UPDATE series_sources SET series_id=? WHERE id IN ({source_placeholders})",
                        (new_series_id, *group["source_ids"]),
                    )
                    # See apply_movie_language_split's identical note --
                    # place_series_in_category opens its own connection/
                    # transaction, which deadlocks against this one's still
                    # -open transaction without committing first.
                    _commit_with_retry(conn)
                    for category_id in placements:
                        # One unexpected ValueError must not abort the rest
                        # of this batch.
                        try:
                            place_series_in_category(new_series_id, category_id)
                        except ValueError as exc:
                            logger.warning("[apply_series_language_split] series_id=%s: couldn't place split-off row %s in category %s: %s",
                                            series_id, new_series_id, category_id, exc)

                    episodes = conn.execute(
                        "SELECT id, season_number, episode_number FROM episodes WHERE series_id=?", (series_id,)
                    ).fetchall()
                    for ep in episodes:
                        # A source with a known language follows its language, so a
                        # provider carrying both languages doesn't drag its original-
                        # language episodes along; only sources with no language (or
                        # one the series' own sources never mention) follow their
                        # provider.
                        moved_source_ids = [
                            r["id"] for r in conn.execute(
                                "SELECT id, provider_id, language FROM episode_sources WHERE episode_id=?",
                                (ep["id"],),
                            ).fetchall()
                            if (r["language"] in group["langs"]) or
                               (r["language"] not in all_langs and r["provider_id"] in moved_provider_ids)
                        ]
                        if not moved_source_ids:
                            continue
                        target_ep = conn.execute(
                            "SELECT id FROM episodes WHERE series_id=? AND season_number=? AND episode_number=?",
                            (new_series_id, ep["season_number"], ep["episode_number"]),
                        ).fetchone()
                        if target_ep:
                            target_ep_id = target_ep["id"]
                        else:
                            new_ep_cur = conn.execute(
                                "INSERT INTO episodes (series_id, season_number, episode_number, name, description, duration_secs, created_at) "
                                "SELECT ?, season_number, episode_number, name, description, duration_secs, ? FROM episodes WHERE id=?",
                                (new_series_id, now, ep["id"]),
                            )
                            target_ep_id = new_ep_cur.lastrowid
                        moved_es_placeholders = ",".join("?" * len(moved_source_ids))
                        conn.execute(
                            f"UPDATE episode_sources SET episode_id=? WHERE id IN ({moved_es_placeholders})",
                            (target_ep_id, *moved_source_ids),
                        )
                        _purge_if_sourceless_episode(conn, ep["id"])
                    rows_created += 1
                series_split += 1
                if (series_split % 25) == 0:
                    _commit_with_retry(conn)
                    _WRITE_LOCK.release()
                    _WRITE_LOCK.acquire()
            _commit_with_retry(conn)
        finally:
            conn.close()
    return {"series_split": series_split, "rows_created": rows_created}


# ── Placeholder / suspect TMDB IDs ───────────────────────────────────────────
# Some providers stamp one fake id (e.g. "999999") on hundreds of unrelated
# titles. tmdb_id equality is the auto-merge gate, so without a guard those
# all collapse into a single row. Two layers: a pattern check for known
# placeholder shapes (also applied at import, see vod_importer._clean_tmdb_id),
# and a cluster check for ids shared by several UNRELATED titles (real
# same-id clusters are one title in language/dub variants).
# Real same-id clusters are one film/show under translated or re-punctuated
# titles ("Thelma & Louise" / "Thelma y Louise" / "L'Immortale 4k" -- seen live,
# 4+ distinct normalized names is NORMAL). A placeholder stamped across a
# catalog looks different: many distinct names spread over several years.
_SUSPECT_CLUSTER_MIN_DISTINCT_TITLES = 8
_SUSPECT_CLUSTER_MIN_DISTINCT_YEARS = 3
_SUSPECT_CLUSTER_HARD_TITLE_CAP = 20


def _cluster_looks_unrelated(rows) -> bool:
    """rows: iterable of (name, year). True when the rows sharing one tmdb_id
    are too many unrelated titles to be translations of a single one."""
    rows = list(rows)
    if len(rows) < _SUSPECT_CLUSTER_MIN_DISTINCT_TITLES:
        return False
    keys = {_suspect_title_key(n) for n, _ in rows}
    if len(keys) < _SUSPECT_CLUSTER_MIN_DISTINCT_TITLES:
        return False
    if len(keys) >= _SUSPECT_CLUSTER_HARD_TITLE_CAP:
        return True
    return len({y for _, y in rows if y}) >= _SUSPECT_CLUSTER_MIN_DISTINCT_YEARS


def is_placeholder_tmdb_id(value) -> bool:
    """True for sentinel-shaped ids no real TMDB title carries: empty/zero/
    negative, or a run of 9s five or more long ("99999", "999999", ...)."""
    v = str(value if value is not None else "").strip()
    if v in ("", "0", "-1"):
        return True
    return len(v) >= 5 and set(v) == {"9"}


def _suspect_title_key(name: str) -> str:
    return _base_name_for_dedup(_strip_quality_lang_prefix_for_dedup(name or ""))


def is_suspect_tmdb_id(content_type: str, tmdb_id, conn=None) -> str | None:
    """Reason string if auto-merge must NOT trust this shared tmdb_id, else
    None. 'placeholder' = sentinel pattern; 'many_unrelated_titles' = the rows
    holding it carry too many distinct normalized titles across several years
    to be translations of one title (see _cluster_looks_unrelated)."""
    if tmdb_id is None or not str(tmdb_id).strip():
        return None
    if is_placeholder_tmdb_id(tmdb_id):
        return "placeholder"
    table = "movies" if content_type == "movie" else "series"
    own = conn is None
    if own:
        conn = _connect()
    try:
        rows = [(r["name"], r["year"]) for r in conn.execute(
            f"SELECT name, year FROM {table} WHERE tmdb_id=?", (str(tmdb_id),)).fetchall()]
    finally:
        if own:
            conn.close()
    return "many_unrelated_titles" if _cluster_looks_unrelated(rows) else None


def list_suspect_tmdb_ids(content_type: str | None = None) -> dict:
    """Review queue: every stored tmdb_id the auto-merge guard refuses to
    trust, with its holders. Cleared via clear_suspect_tmdb_ids."""
    conn = _connect()
    try:
        out: dict = {}
        for ctype, table, key in (("movie", "movies", "movies"), ("series", "series", "series")):
            if content_type not in (None, ctype):
                continue
            # Only pull candidate ids (placeholder-shaped, or shared by enough rows
            # to possibly be unrelated) -- not the whole catalog.
            cand = [r["tmdb_id"] for r in conn.execute(
                f"""SELECT tmdb_id FROM {table}
                    WHERE tmdb_id IS NOT NULL AND TRIM(tmdb_id) <> ''
                    GROUP BY tmdb_id
                    HAVING COUNT(*) >= ? OR tmdb_id IN ('0', '-1')
                        OR (LENGTH(tmdb_id) >= 5 AND tmdb_id NOT GLOB '*[^9]*')""",
                (_SUSPECT_CLUSTER_MIN_DISTINCT_TITLES,),
            ).fetchall()]
            by_id: dict[str, list[dict]] = {}
            for i in range(0, len(cand), 500):
                batch = cand[i:i + 500]
                for r in conn.execute(
                    f"SELECT id, name, year, tmdb_id FROM {table} "
                    f"WHERE tmdb_id IN ({','.join('?' * len(batch))}) ORDER BY name", batch,
                ).fetchall():
                    by_id.setdefault(str(r["tmdb_id"]), []).append(dict(r))
            groups = []
            for tid, items in by_id.items():
                if is_placeholder_tmdb_id(tid):
                    reason = "placeholder"
                elif _cluster_looks_unrelated((i["name"], i["year"]) for i in items):
                    reason = "many_unrelated_titles"
                else:
                    continue
                groups.append({
                    "tmdb_id": tid, "reason": reason, "count": len(items),
                    "sample": [{"id": i["id"], "name": i["name"], "year": i["year"]} for i in items[:8]],
                })
            groups.sort(key=lambda g: -g["count"])
            out[key] = groups
        return out
    finally:
        conn.close()


def clear_suspect_tmdb_ids(content_type: str, tmdb_ids: list[str]) -> dict:
    """Set tmdb_id=NULL on every row holding one of the given suspect ids so
    they fall back to normal unmatched handling (TMDB auto-match / review).
    Only ids currently flagged suspect are touched. Merges that already
    happened can't be undone (see clear_tmdb_id)."""
    table = "movies" if content_type == "movie" else "series"
    wanted = {str(t) for t in tmdb_ids}
    cleared = 0
    with _WRITE_LOCK:
        conn = _connect()
        try:
            for tid in wanted:
                if not is_suspect_tmdb_id(content_type, tid, conn):
                    continue
                ids = [r["id"] for r in conn.execute(f"SELECT id FROM {table} WHERE tmdb_id=?", (tid,)).fetchall()]
                conn.execute(f"UPDATE {table} SET tmdb_id=NULL, updated_at=? WHERE tmdb_id=?", (_now(), tid))
                for i in range(0, len(ids), 500):
                    batch = ids[i:i + 500]
                    conn.execute(
                        f"DELETE FROM tmdb_lookup_failures WHERE content_type=? AND item_id IN ({','.join('?' * len(batch))})",
                        (content_type, *batch))
                cleared += len(ids)
            _commit_with_retry(conn)
        finally:
            conn.close()
    logger.info("[clear_suspect_tmdb_ids] %s: cleared tmdb_id on %s rows (%s ids)", content_type, cleared, len(wanted))
    return {"cleared": cleared}


def auto_merge_movie_by_tmdb(movie_id: int) -> None:
    """Called right after enrichment confirms/refreshes `movie_id`'s tmdb_id
    (see vod_importer.enrich_movie) -- every OTHER movie row sharing that
    same non-null tmdb_id gets merged into it automatically, no human click,
    regardless of how many there are (a same-tmdb_id cluster is commonly 3+
    rows in practice -- one real film plus several provider language/dub
    variants).

    tmdb_id equality is the MUST-match gate -- it's independently
    corroborated by TMDB itself, not derived from our own name-normalization
    heuristics, so it's trusted enough to skip manual review, at any group
    size. Year agreement is a reinforcer only, never a requirement -- logged
    for audit, never blocks the merge.

    The just-enriched row (`movie_id`) is kept as the surviving `into_id`
    for every merge in the group -- its metadata was just refreshed from
    TMDB/provider, so it's the freshest -- each other matching row is
    deleted in turn after its sources/placements move over (see
    _merge_movie_row). Respects duplicate_ignores per-pair exactly like the
    manual flow: a pair a human already dismissed is skipped even if the
    rest of the group still qualifies and merges."""
    if not get_duplicate_finder_auto_merge_tmdb():
        return

    movie = get_movie(movie_id)
    tmdb_id = movie.get("tmdb_id") if movie else None
    if not tmdb_id:
        return
    reason = is_suspect_tmdb_id("movie", tmdb_id)
    if reason:
        logger.debug(
            "[auto_merge_movie_by_tmdb] tmdb_id=%s is suspect (%s) -- not auto-merging movie id=%s",
            tmdb_id, reason, movie_id,
        )
        return

    conn = _connect()
    try:
        other_rows = conn.execute(
            "SELECT id, name, year FROM movies WHERE tmdb_id=? AND id!=?", (tmdb_id, movie_id)
        ).fetchall()
        conn.close()
        if not other_rows:
            return

        ignored_sigs = set(list_ignored_duplicate_signatures("movie"))
        this_year = movie.get("year")
        for row in other_rows:
            signature = _duplicate_ignore_signature([movie_id, row["id"]])
            if signature in ignored_sigs:
                continue

            # other_rows was snapshotted above -- if this tmdb_id cluster has 3+
            # variants, a DIFFERENT concurrent/prior auto_merge_movie_by_tmdb
            # call for another member of the same cluster can have already
            # deleted or re-pointed movie_id or row["id"] by the time we get
            # here (each variant's own enrichment independently triggers this
            # function). Merging a stale id causes a merge cycle (A merges into
            # B while B is simultaneously merging into A) and a FOREIGN KEY
            # constraint failure. Re-check both rows still exist immediately
            # before merging, not just at the top of this function.
            if not get_movie(movie_id) or not get_movie(row["id"]):
                logger.warning(
                    "[auto_merge_movie_by_tmdb] tmdb_id=%s skipping id=%s -> id=%s -- one side no longer exists "
                    "(already merged by a concurrent auto-merge in this cluster)",
                    tmdb_id, row["id"], movie_id,
                )
                continue

            # tmdb_id equality alone used to be sufficient -- now also require
            # the two candidates to share at least one source language. Without
            # this, provider language/dub variants (the exact case this
            # function was built to merge) collapse into one card whose
            # playback failover can silently switch the user to an
            # unwanted-language stream (see _best_source_cte). Untagged sources
            # read as EN (same default _source_language uses at write time), so
            # this stays backward-compatible for the common no-language-tag
            # case.
            #
            # Deliberately the UNFILTERED source languages, not
            # config.get_enabled_languages() -- filtering this to enabled-only
            # languages would let "enabled for playback", a live/orthogonal/
            # user-configurable query-time setting, silently stand in for
            # "shares no actual language" whenever a side's only real language
            # wasn't currently enabled, which would merge real EN/ES (etc.)
            # variants of the same tmdb_id every enrichment cycle -- exactly
            # what the language-split maintenance tools exist to undo. Merge
            # safety must be judged on what language a source actually carries,
            # never on whether that language happens to be enabled for playback
            # right now.
            gate_conn = _connect()
            try:
                try:
                    row_langs = _source_languages(gate_conn, "movie_sources", "movie_id", row["id"])
                    movie_langs = _source_languages(gate_conn, "movie_sources", "movie_id", movie_id)
                finally:
                    gate_conn.close()
                if row_langs and movie_langs and not _languages_overlap(row_langs, movie_langs):
                    logger.warning(
                        "[auto_merge_movie_by_tmdb] tmdb_id=%s skipping id=%s -> id=%s -- no shared source language "
                        "(languages: %s vs %s)",
                        tmdb_id, row["id"], movie_id, sorted(row_langs), sorted(movie_langs),
                    )
                    continue

                other_year = row["year"]
                if this_year is None or other_year is None:
                    year_status = "one_missing"
                elif this_year == other_year:
                    year_status = "agree"
                else:
                    year_status = "MISMATCH"
                logger.warning(
                    "[auto_merge_movie_by_tmdb] tmdb_id=%s year_status=%s -- id=%s (%r, year=%s) auto-merging into id=%s (%r, year=%s)",
                    tmdb_id, year_status, row["id"], row["name"], other_year, movie_id, movie.get("name"), this_year,
                )
                merge_movie(row["id"], movie_id)
            finally:
                gate_conn.close()
    finally:
        conn.close()


def auto_merge_series_by_tmdb(series_id: int) -> None:
    """Called right after enrichment confirms/refreshes `series_id`'s tmdb_id
    (see vod_importer.enrich_series) -- every OTHER series row sharing that
    same non-null tmdb_id gets merged into a single survivor automatically,
    no human click, regardless of how many there are. Same design as
    auto_merge_movie_by_tmdb -- tmdb_id equality is the sole MUST-match
    gate, trusted at any group size because it's independently corroborated
    by TMDB, not derived from our own name-normalization heuristics. Year
    agreement is logged as an audit/reinforcer signal only, never a
    requirement or blocker.

    Survivor tiebreak differs from movies: movies keep the just-enriched
    row as survivor; series instead prefer whichever row in the cluster has
    the "cleanest" name -- no leftover provider/language prefix like
    "EN -"/"NF -" (see _strip_quality_lang_prefix_for_dedup). A prefixed
    name is very often the result of a raw provider feed field bleeding
    through un-normalized, so keeping the un-prefixed row's metadata
    (poster, description, etc.) as the survivor is more likely to already
    be clean. Ties (all names equally clean, or all equally prefixed) fall
    back to keeping series_id, the just-enriched row, same as movies.

    Respects duplicate_ignores per-pair exactly like movies' version and
    the manual Duplicate Finder flow -- a pair a human already dismissed is
    skipped even if the rest of the group still qualifies. Also carries the
    same concurrency guard: other_rows is snapshotted once, then
    immediately before each individual merge both rows are re-verified to
    still exist, since a tmdb_id cluster of 3+ variants means each
    variant's own enrichment independently triggers this function, and a
    later call in the same batch can find its target/source already
    deleted by an earlier concurrent call."""
    if not get_duplicate_finder_auto_merge_tmdb():
        return

    series = get_series(series_id)
    tmdb_id = series.get("tmdb_id") if series else None
    if not tmdb_id:
        return
    reason = is_suspect_tmdb_id("series", tmdb_id)
    if reason:
        logger.debug(
            "[auto_merge_series_by_tmdb] tmdb_id=%s is suspect (%s) -- not auto-merging series id=%s",
            tmdb_id, reason, series_id,
        )
        return

    conn = _connect()
    try:
        other_rows = conn.execute(
            "SELECT id, name, year FROM series WHERE tmdb_id=? AND id!=?", (tmdb_id, series_id)
        ).fetchall()
        conn.close()
        if not other_rows:
            return

        ignored_sigs = set(list_ignored_duplicate_signatures("series"))
        for row in other_rows:
            signature = _duplicate_ignore_signature([series_id, row["id"]])
            if signature in ignored_sigs:
                continue

            # See auto_merge_movie_by_tmdb's identical comment -- re-verify
            # both rows still exist immediately before merging (matters for
            # 3+-way clusters processed via a batch).
            current = get_series(series_id)
            other = get_series(row["id"])
            if not current or not other:
                logger.warning(
                    "[auto_merge_series_by_tmdb] tmdb_id=%s skipping id=%s -> id=%s -- one side no longer exists "
                    "(already merged by a concurrent auto-merge in this cluster)",
                    tmdb_id, row["id"], series_id,
                )
                continue

            # See auto_merge_movie_by_tmdb's identical gate for full rationale,
            # including why this must stay the UNFILTERED source languages
            # rather than config.get_enabled_languages(). Untagged sources read
            # as EN, same as _source_language's own default, so this stays
            # backward-compatible for untagged feeds.
            gate_conn = _connect()
            try:
                try:
                    row_langs = _source_languages(gate_conn, "series_sources", "series_id", row["id"])
                    series_langs = _source_languages(gate_conn, "series_sources", "series_id", series_id)
                finally:
                    gate_conn.close()
                if row_langs and series_langs and not _languages_overlap(row_langs, series_langs):
                    logger.warning(
                        "[auto_merge_series_by_tmdb] tmdb_id=%s skipping id=%s -> id=%s -- no shared source language "
                        "(languages: %s vs %s)",
                        tmdb_id, row["id"], series_id, sorted(row_langs), sorted(series_langs),
                    )
                    continue

                this_year = current.get("year")
                other_year = other.get("year")
                if this_year is None or other_year is None:
                    year_status = "one_missing"
                elif this_year == other_year:
                    year_status = "agree"
                else:
                    year_status = "MISMATCH"

                # Cleanest-name tiebreak: prefer whichever row's name has no
                # provider/language prefix to strip. If both (or neither) are
                # clean, default to keeping series_id (the just-enriched row).
                current_name = current.get("name") or ""
                other_name = other.get("name") or ""
                current_is_clean = _strip_quality_lang_prefix_for_dedup(current_name) == current_name
                other_is_clean = _strip_quality_lang_prefix_for_dedup(other_name) == other_name
                if other_is_clean and not current_is_clean:
                    keep_id, drop_id = row["id"], series_id
                else:
                    keep_id, drop_id = series_id, row["id"]

                logger.warning(
                    "[auto_merge_series_by_tmdb] tmdb_id=%s year_status=%s -- id=%s (%r) auto-merging into id=%s (%r) "
                    "[cleanest-name survivor]",
                    tmdb_id, year_status, drop_id,
                    (current_name if drop_id == series_id else other_name),
                    keep_id,
                    (current_name if keep_id == series_id else other_name),
                )
                merge_series(drop_id, keep_id)

                # If series_id itself was the row that got merged away, there's
                # nothing left for it to auto-merge into for the remaining rows in
                # other_rows -- keep_id is now the live survivor going forward.
                if drop_id == series_id:
                    series_id = keep_id
            finally:
                gate_conn.close()
    finally:
        conn.close()


def auto_merge_movies_by_tmdb_batch(movie_ids) -> None:
    """Bulk-enrich's end-of-run merge sweep used to fan out one
    asyncio.to_thread(auto_merge_movie_by_tmdb, id) task per affected id via
    asyncio.gather -- against a full-catalog run that's thousands of OS
    threads submitted to the executor at once. Each merge is already fully
    serialized by _WRITE_LOCK internally (merge_movie), so that fan-out
    bought zero real parallelism -- it only added thread-scheduling and
    per-call _connect() overhead. Looping sequentially in one thread does
    the identical merges in the identical order with none of that
    overhead.

    Per-item try/except (found live 2026-09-16, via auto_merge_series_tmdb_
    collisions' identical batch below hitting this live): a merge can still
    hit 'database is locked' under sustained heavy concurrent write load
    even with _WRITE_LOCK + a 60s busy_timeout -- confirmed via a 20+ minute
    live test against a real ~160k-row catalog with several providers
    importing/enriching at once. That's an isolated single-item failure,
    not a reason to abandon every other id still queued in this batch --
    the skipped pair simply stays split for now and gets picked up again on
    the next enrichment cycle that touches either row, same as any other
    transient miss."""
    for movie_id in movie_ids:
        try:
            auto_merge_movie_by_tmdb(movie_id)
        except Exception:
            logger.exception("[auto_merge_movies_by_tmdb_batch] skipped movie_id=%s", movie_id)


def auto_merge_series_by_tmdb_batch(series_ids) -> None:
    """Series counterpart to auto_merge_movies_by_tmdb_batch -- same
    single-thread-sequential fix for the same per-id asyncio.gather fan-out
    problem, and the same per-item try/except, see that function's
    docstring for both."""
    for series_id in series_ids:
        try:
            auto_merge_series_by_tmdb(series_id)
        except Exception:
            logger.exception("[auto_merge_series_by_tmdb_batch] skipped series_id=%s", series_id)


def auto_merge_series_tmdb_collisions(series_ids: set[int] | None = None) -> None:
    """Reconcile current exact-TMDB series collisions safely. With series_ids,
    only the collisions those series are part of -- a bulk enrichment run can
    only have created those, and re-checking every pair that already declined
    to merge (e.g. different-language siblings) each run is wasted work."""
    if not get_duplicate_finder_auto_merge_tmdb():
        return
    scope, params = "", []
    if series_ids is not None:
        ids = sorted({int(i) for i in series_ids})
        if not ids:
            return
        scope = f"AND tmdb_id IN (SELECT tmdb_id FROM series WHERE id IN ({','.join('?' * len(ids))}))"
        params = ids
    conn = _connect()
    try:
        rows = conn.execute(f"""
        SELECT id FROM series
        WHERE tmdb_id IS NOT NULL AND TRIM(tmdb_id) <> ''
          AND tmdb_id IN (
              SELECT tmdb_id FROM series
              WHERE tmdb_id IS NOT NULL AND TRIM(tmdb_id) <> ''
              GROUP BY tmdb_id HAVING COUNT(*) > 1
          )
          {scope}
        ORDER BY tmdb_id, id
    """, params).fetchall()
        conn.close()
        auto_merge_series_by_tmdb_batch([row["id"] for row in rows])
    finally:
        conn.close()


def archive_disabled_language_content() -> dict:
    """One-time (repeatable) catch-up for deployments that were already
    running before the auto-merge language gate fix (see the merge gate's
    own comment in auto_merge_movie_by_tmdb/auto_merge_series_by_tmdb).
    While that bug was live, real different-language tmdb_id siblings kept
    getting silently re-merged every enrichment cycle instead of staying
    split, so nothing ever flagged them for review -- they just sat at
    review_excluded=0, invisible to playback only because
    _enabled_languages_clause filters them out of _best_source_cte at query
    time. On a fresh install (merge gate correct from the start), this
    should have nothing to do; this exists to clean up the backlog on
    instances upgrading from before the fix.

    This ARCHIVES rather than deletes -- this is legitimately-imported
    content the user just doesn't currently want for playback, not content
    that should never have been stored. A row is archived only when NONE of
    its source languages (the unfiltered _source_languages set, same
    authority the merge gate uses) are in config.get_enabled_languages(); a
    row with even one eligible-language source is left alone, mirroring the
    merge gate's "shares at least one language" standard. A human's manual
    archive/unarchive (review_excluded_manual=1) is never touched in either
    direction -- and re-enabling a language later un-archives the same rows
    it archived. Only those: review_excluded_language marks rows this sweep
    archived, so a row archived for another reason (an excluded or newly
    discovered category at import) is not un-archived just because it has
    an enabled-language source.

    Holds _WRITE_LOCK for the whole call (found live 2026-09-15, same
    reasoning as bulk_place_movies_in_category): called from
    import_provider_catalog after every provider import, so an unlocked
    connection here can hold a long-running uncommitted transaction across
    the whole movies/series pool at the exact same time bulk enrichment's
    already-_WRITE_LOCK'd writes are running, producing real cross-connection
    'database is locked' contention."""
    enabled = set(get_enabled_languages())
    with _WRITE_LOCK:
        conn = _connect()
        try:

            movies_archived = 0
            movies_unarchived = 0
            for row in conn.execute(
                "SELECT id, review_excluded, review_excluded_language FROM movies WHERE review_excluded_manual=0"
            ).fetchall():
                langs = _source_languages(conn, "movie_sources", "movie_id", row["id"])
                eligible = _any_language_enabled(langs, enabled)
                if not eligible and not row["review_excluded"]:
                    conn.execute("UPDATE movies SET review_excluded=1, review_excluded_language=1 WHERE id=?", (row["id"],))
                    movies_archived += 1
                elif eligible and row["review_excluded_language"]:
                    if row["review_excluded"]:
                        movies_unarchived += 1
                    conn.execute("UPDATE movies SET review_excluded=0, review_excluded_language=0 WHERE id=?", (row["id"],))

            series_archived = 0
            series_unarchived = 0
            for row in conn.execute(
                "SELECT id, review_excluded, review_excluded_language FROM series WHERE review_excluded_manual=0"
            ).fetchall():
                langs = _source_languages(conn, "series_sources", "series_id", row["id"])
                eligible = _any_language_enabled(langs, enabled)
                if not eligible and not row["review_excluded"]:
                    conn.execute("UPDATE series SET review_excluded=1, review_excluded_language=1 WHERE id=?", (row["id"],))
                    series_archived += 1
                elif eligible and row["review_excluded_language"]:
                    if row["review_excluded"]:
                        series_unarchived += 1
                    conn.execute("UPDATE series SET review_excluded=0, review_excluded_language=0 WHERE id=?", (row["id"],))

            _commit_with_retry(conn)
            conn.close()
            return {
                "movies_archived": movies_archived,
                "movies_unarchived": movies_unarchived,
                "series_archived": series_archived,
                "series_unarchived": series_unarchived,
            }
        finally:
            conn.close()


def _group_by_provider(rows) -> list[tuple[int, list]]:
    grouped: dict[int, list] = {}
    for r in rows:
        grouped.setdefault(r["provider_id"], []).append(r)
    return list(grouped.items())


def _row_excluded_by_rule(
    name: str, category_names: set[str], provider_exclude_categories: list[str],
    exclude_uncategorized: bool, lang: dict,
) -> bool:
    """Same rule vod_importer._should_auto_archive applies per-item at
    import time, adapted for purge_excluded_archived_content's already-in-DB
    rows: category_names is every provider_category_name seen across a row's
    sources (movie_sources/series_sources) rather than one item's single
    category, since a row can carry sources from more than one provider.

    lang["enabled_languages"] (an include-list, from config.
    get_enabled_languages()) is the same language gate _should_auto_archive
    uses -- keep in sync with that function's identical EN fallback, or a
    purge could delete rows import-time archiving would treat differently."""
    code = _name_prefix_code(name) or "EN"
    if code not in lang["enabled_languages"]:
        return True
    if lang["exclude_non_latin"] and _is_non_latin_name(name):
        return True
    if category_names:
        if category_names & set(provider_exclude_categories):
            return True
    elif exclude_uncategorized:
        return True
    return False


def purge_excluded_archived_content(provider_exclusions: dict[int, tuple[list[str], bool]], lang: dict) -> dict:
    """One-time (repeatable) cleanup: deletes movies/series rows that are
    currently auto-archived (review_excluded=1, review_excluded_manual=0)
    AND still match a currently active import-exclusion rule -- content
    that, per the provider's CURRENT category/language exclusion settings,
    the user doesn't want in their library at all. Ported from knmplace's
    fork (which pairs this with a bigger "skip excluded content at import"
    behavior change we have not ported -- our import path still stores then
    auto-archives via vod_importer._should_auto_archive, so this purge
    still applies the same way here: it's the delete-instead-of-leave-
    archived-forever cleanup for whatever _should_auto_archive already
    flagged). A human's manual archive (review_excluded_manual=1, see
    bulk_set_review_excluded) is never touched -- same protection every
    other auto-archive path in this file already gives that flag.

    provider_exclusions: {provider_id: (exclude_categories, exclude_uncategorized)},
    one entry per provider currently configured with import exclusions --
    callers build this from providers.import_exclude_categories/
    import_exclude_uncategorized. A row is only ever evaluated against the
    exclusion rule(s) of the provider(s) it actually has a source from,
    mirroring _should_auto_archive's own per-provider scoping at import
    time.

    Holds _WRITE_LOCK for the whole call, same reasoning as
    archive_disabled_language_content (called from the same
    import_provider_catalog post-import step)."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            movie_rows = conn.execute(
                "SELECT id, name FROM movies WHERE review_excluded=1 AND review_excluded_manual=0"
            ).fetchall()
            movies_deleted = 0
            for row in movie_rows:
                sources = conn.execute(
                    "SELECT provider_id, provider_category_name FROM movie_sources WHERE movie_id=?", (row["id"],)
                ).fetchall()
                excluded = False
                for provider_id, group in _group_by_provider(sources):
                    rule = provider_exclusions.get(provider_id)
                    if not rule:
                        continue
                    exclude_categories, exclude_uncategorized = rule
                    category_names = {s["provider_category_name"] for s in group if s["provider_category_name"]}
                    if _row_excluded_by_rule(row["name"], category_names, exclude_categories, exclude_uncategorized, lang):
                        excluded = True
                        break
                if excluded:
                    conn.execute("DELETE FROM movies WHERE id=?", (row["id"],))
                    movies_deleted += 1

            series_rows = conn.execute(
                "SELECT id, name FROM series WHERE review_excluded=1 AND review_excluded_manual=0"
            ).fetchall()
            series_deleted = 0
            for row in series_rows:
                sources = conn.execute(
                    "SELECT provider_id, provider_category_name FROM series_sources WHERE series_id=?", (row["id"],)
                ).fetchall()
                excluded = False
                for provider_id, group in _group_by_provider(sources):
                    rule = provider_exclusions.get(provider_id)
                    if not rule:
                        continue
                    exclude_categories, exclude_uncategorized = rule
                    category_names = {s["provider_category_name"] for s in group if s["provider_category_name"]}
                    if _row_excluded_by_rule(row["name"], category_names, exclude_categories, exclude_uncategorized, lang):
                        excluded = True
                        break
                if excluded:
                    conn.execute("DELETE FROM series WHERE id=?", (row["id"],))
                    series_deleted += 1

            try:
                _commit_with_retry(conn)
            finally:
                conn.close()
            return {"movies_deleted": movies_deleted, "series_deleted": series_deleted}
        finally:
            conn.close()


def list_needs_year_review(content_type: str | None = None) -> dict:
    conn = _connect()
    try:
        out: dict = {}
        if content_type in (None, "movie"):
            rows = [dict(r) for r in conn.execute(
                "SELECT * FROM movies WHERE needs_year_review=1 AND review_excluded=0 ORDER BY name"
            ).fetchall()]
            for row in rows:
                # Transcoded fallback preview needs a specific movie_sources row
                # (that route is keyed by source, not movie -- see xc_server.py's
                # /preview/movie-source-transcoded/), for files whose codec the
                # browser can't decode natively (common for Plex-sourced .avi).
                src = conn.execute(
                    "SELECT id FROM movie_sources WHERE movie_id=? LIMIT 1", (row["id"],),
                ).fetchone()
                row["sample_source_id"] = src["id"] if src else None
            out["movies"] = rows
        if content_type in (None, "series"):
            rows = [dict(r) for r in conn.execute(
                "SELECT * FROM series WHERE needs_year_review=1 AND review_excluded=0 ORDER BY name"
            ).fetchall()]
            for row in rows:
                # A preview needs a specific episode (the XC preview route is keyed
                # by episode, not series -- see xc_server.py) so a reviewer can
                # actually watch a clip of the flagged item, not just read its name.
                ep = conn.execute(
                    "SELECT id FROM episodes WHERE series_id=? ORDER BY season_number, episode_number LIMIT 1",
                    (row["id"],),
                ).fetchone()
                row["sample_episode_id"] = ep["id"] if ep else None
                if ep:
                    src = conn.execute(
                        "SELECT id FROM episode_sources WHERE episode_id=? LIMIT 1", (ep["id"],),
                    ).fetchone()
                    row["sample_episode_source_id"] = src["id"] if src else None
                else:
                    row["sample_episode_source_id"] = None
                # Season/episode counts as a secondary signal alongside TMDB
                # suggestions -- if we've pulled 5 seasons/62 episodes and a
                # candidate's own TMDB counts are wildly different, that's a
                # useful hint even when the name/year alone are ambiguous. Not
                # every provider has a complete catalog, so this is corroborating
                # evidence, not proof either way.
                counts = conn.execute(
                    "SELECT COUNT(DISTINCT season_number) seasons, COUNT(*) episodes FROM episodes WHERE series_id=?",
                    (row["id"],),
                ).fetchone()
                row["imported_season_count"] = counts["seasons"]
                row["imported_episode_count"] = counts["episodes"]
            out["series"] = rows
        conn.close()
        return out
    finally:
        conn.close()


def list_metadata_review(content_type: str | None = None) -> dict:
    """Returns active pool items a person should identify in TMDB.

    This deliberately includes more than the older needs_year_review hold
    queue: a provider can supply a title with neither a TMDB id nor a year
    (the common duplicate-looking case), without ever having been through
    the ambiguity detector. A missing year alone is normal in provider
    catalogs, so it is deliberately not a review condition on its own. These
    are still review-only; this function never guesses or changes metadata.

    Doesn't populate sample_source_id/sample_episode_id/sample_episode_source_id
    the way list_needs_year_review does -- the frontend's NeedsReviewRow (shared
    between both queues) degrades to "no preview available" for a row missing
    those, so this is a correctness no-op, just a narrower feature than the
    older queue's preview support."""
    conn = _connect()
    try:
        out: dict = {}
        for requested_type, table, key in (
            ("movie", "movies", "movies"),
            ("series", "series", "series"),
        ):
            if content_type not in (None, requested_type):
                continue
            # UNION, not a single OR'd WHERE clause: SQLite's query planner
            # doesn't split an OR across two separate indexes on its own (the
            # "OR optimization" needs each side written as its own indexable
            # term), so the OR form was a full table scan even with
            # idx_*_metadata_review_flag/_missing in place (confirmed live via
            # EXPLAIN QUERY PLAN 2026-09-15). Written as a UNION of the same two
            # conditions those partial indexes were built for, each branch scans
            # its own tiny index instead of the whole table; UNION also
            # naturally dedupes the (rare) row matching both branches.
            rows = [dict(r) for r in conn.execute(_metadata_review_sql(table)).fetchall()]
            out[key] = rows
        conn.close()
        return out
    finally:
        conn.close()


# Auto-match results TMDB couldn't settle go to Metadata
# Review -- deliberately not via needs_year_review, which blocks placement.
def _ambiguous_auto_match_ids(table: str) -> str:
    content_type = "movie" if table == "movies" else "series"
    return f"SELECT item_id FROM tmdb_auto_match WHERE content_type='{content_type}' AND status='ambiguous'"


# A reviewer who set a year without an ID settled that title ('reviewed', see
# resolve_year_review) -- it must not come back to the queue as 'no TMDB ID'.
def _reviewed_auto_match_ids(table: str) -> str:
    content_type = "movie" if table == "movies" else "series"
    return f"SELECT item_id FROM tmdb_auto_match WHERE content_type='{content_type}' AND status='reviewed'"


def list_auto_match_work(content_type: str, limit: int, retry_days: int = 7) -> list[dict]:
    """No-ID active items not yet auto-matched, plus 'unmatched' ones whose
    last attempt is older than retry_days (TMDB gains titles over time)."""
    table = "movies" if content_type == "movie" else "series"
    cutoff = time.time() - retry_days * 86400
    conn = _connect()
    try:
        rows = conn.execute(
            f"""SELECT t.id, t.name, t.year FROM {table} t
            LEFT JOIN tmdb_auto_match a ON a.content_type=? AND a.item_id=t.id
            WHERE t.tmdb_id IS NULL AND t.review_excluded=0
              AND (a.item_id IS NULL OR (a.status='unmatched' AND CAST(a.attempted_at AS REAL) < ?))
            ORDER BY t.id LIMIT ?""",
            (content_type, cutoff, limit),
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def record_auto_match(content_type: str, item_id: int, status: str, reason: str | None = None,
                      candidates: list[dict] | None = None) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                """INSERT INTO tmdb_auto_match (content_type,item_id,status,reason,candidates_json,attempted_at)
               VALUES (?,?,?,?,?,?)
               ON CONFLICT(content_type,item_id) DO UPDATE SET status=excluded.status,
                 reason=excluded.reason, candidates_json=excluded.candidates_json,
                 attempted_at=excluded.attempted_at""",
                (content_type, item_id, status, reason, json.dumps(candidates) if candidates else None, _now()),
            )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def requeue_unmatched_auto_match() -> int:
    """Forget every 'unmatched' auto-match decision so those titles are tried
    again on the next pass. Used once, after language-tag stripping was added
    to the search: titles tagged "EN| ..." had been recorded as unmatched
    only because TMDB was searched for the tag text too."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            cur = conn.execute("DELETE FROM tmdb_auto_match WHERE status='unmatched'")
            _commit_with_retry(conn)
            return cur.rowcount
        finally:
            conn.close()


def _settle_auto_match(content_type: str, item_id: int, *, reviewed: bool = False) -> None:
    """A person (or auto-match) settled this item: drop its auto-match row, or
    keep it as 'reviewed' so a no-ID decision isn't re-attempted."""
    conn = _connect()
    try:
        if reviewed:
            # Upsert: a title auto-match never attempted has no row yet, and
            # the person's decision must still stick.
            conn.execute(
                "INSERT INTO tmdb_auto_match(content_type, item_id, status, attempted_at) VALUES(?,?,'reviewed',?) "
                "ON CONFLICT(content_type, item_id) DO UPDATE SET status='reviewed'",
                (content_type, item_id, _now()))
        else:
            conn.execute("DELETE FROM tmdb_auto_match WHERE content_type=? AND item_id=?", (content_type, item_id))
        _commit_with_retry(conn)
        conn.close()
    finally:
        conn.close()


def _metadata_review_sql(table: str) -> str:
    return f"""SELECT * FROM (
        SELECT * FROM {table} WHERE review_excluded=0 AND needs_year_review=1
        UNION
        SELECT * FROM {table} INDEXED BY idx_{table}_metadata_review_missing
          WHERE review_excluded=0 AND tmdb_id IS NULL AND year IS NULL
        UNION
        SELECT * FROM {table} INDEXED BY idx_{table}_metadata_review_no_tmdb
          WHERE review_excluded=0 AND tmdb_id IS NULL AND year IS NOT NULL
            AND id NOT IN ({_reviewed_auto_match_ids(table)})
        UNION
        SELECT * FROM {table}
          WHERE review_excluded=0 AND tmdb_id IS NOT NULL AND TRIM(tmdb_id)=''
        UNION
        SELECT * FROM {table} WHERE review_excluded=0 AND tmdb_id IS NULL
          AND id IN ({_ambiguous_auto_match_ids(table)})
    ) ORDER BY needs_year_review DESC, name"""


def count_metadata_review() -> dict:
    """Count the exact Metadata Review query, including its adult subset."""
    conn = _connect()
    try:
        result = {}
        for table, key in (("movies", "movies"), ("series", "series")):
            row = conn.execute(
                f"SELECT COUNT(*) AS total, COALESCE(SUM(is_adult), 0) AS adult FROM ({_metadata_review_sql(table)})"
            ).fetchone()
            result[key] = {"total": row["total"], "adult": row["adult"]}
        return result
    finally:
        conn.close()


def list_possible_metadata_matches(content_type: str, limit: int = 50, offset: int = 0, hide_adult: bool = True) -> dict:
    """Return missing-identity items with same-title catalog candidates."""
    if content_type not in ("movie", "series"):
        raise ValueError("content_type must be 'movie' or 'series'")
    table = "movies" if content_type == "movie" else "series"
    conn = _connect()
    try:
        active_review = _metadata_review_sql(table)
        adult_filter = "AND COALESCE(is_adult, 0)=0" if hide_adult else ""
        incoming = [dict(row) for row in conn.execute(
            f"""SELECT id, name, year, tmdb_id, poster_url FROM ({active_review})
                WHERE (tmdb_id IS NULL OR TRIM(tmdb_id)='') {adult_filter}
                ORDER BY name, id"""
        ).fetchall()]
        catalog = [dict(row) for row in conn.execute(
            f"SELECT id, name, year, tmdb_id, poster_url FROM {table} WHERE review_excluded=0 {adult_filter} ORDER BY id"
        ).fetchall()]
        by_name: dict[str, list[dict]] = {}
        for row in catalog:
            by_name.setdefault(_base_name_for_dedup(row["name"] or ""), []).append(row)
        ignored = set(list_ignored_duplicate_signatures(content_type))
        matched = []
        for row in incoming:
            candidates = [candidate for candidate in by_name.get(_base_name_for_dedup(row["name"] or ""), [])
                if candidate["id"] != row["id"]
                and _duplicate_ignore_signature([row["id"], candidate["id"]]) not in ignored
                and not (not str(candidate["tmdb_id"] or "").strip() and candidate["id"] > row["id"])
                and (row["year"] is None or candidate["year"] is None
                     or abs(int(row["year"]) - int(candidate["year"])) <= 3)]
            candidates.sort(key=lambda candidate: (
                0 if row["year"] is not None and candidate["year"] == row["year"] else 1,
                abs(int(row["year"]) - int(candidate["year"])) if row["year"] is not None and candidate["year"] is not None else 9999,
                not str(candidate["tmdb_id"] or "").strip(), candidate["id"],
            ))
            for candidate in candidates:
                if row["year"] is None:
                    candidate["match_reason"] = "same normalized title; incoming year missing"
                elif candidate["year"] is None:
                    candidate["match_reason"] = "same normalized title; existing year missing"
                elif row["year"] == candidate["year"]:
                    candidate["match_reason"] = "same title and year"
                else:
                    candidate["match_reason"] = f"same normalized title; year differs by {abs(int(row['year']) - int(candidate['year']))}"
            if candidates:
                matched.append({
                    "id": row["id"], "name": row["name"], "year": row["year"], "poster_url": row["poster_url"],
                    "candidates": [{key: candidate[key] for key in ("id", "name", "year", "tmdb_id", "poster_url", "match_reason")}
                                   for candidate in candidates[:5]],
                })
        total = len(matched)
        page_limit = max(1, min(int(limit), 200))
        page_offset = max(0, int(offset))
        return {"items": matched[page_offset:page_offset + page_limit], "total": total,
                "limit": page_limit, "offset": page_offset}
    finally:
        conn.close()


def bulk_merge_possible_metadata_matches(content_type: str, pairs: list[dict]) -> dict:
    """Merge explicitly approved same-title candidates with final rechecks."""
    if content_type not in ("movie", "series"):
        raise ValueError("content_type must be 'movie' or 'series'")
    if not pairs or len(pairs) > 250:
        raise ValueError("select between 1 and 250 matches")
    table = "movies" if content_type == "movie" else "series"
    merge = merge_movie if content_type == "movie" else merge_series
    merged, skipped = 0, []
    for pair in pairs:
        try:
            item_id, candidate_id = int(pair["item_id"]), int(pair["candidate_id"])
        except (KeyError, TypeError, ValueError):
            skipped.append({**pair, "reason": "invalid pair"})
            continue
        conn = _connect()
        try:
            item = conn.execute(f"SELECT name, year, tmdb_id, review_excluded FROM {table} WHERE id=?", (item_id,)).fetchone()
            candidate = conn.execute(f"SELECT name, year, review_excluded FROM {table} WHERE id=?", (candidate_id,)).fetchone()
            if not item or not candidate or item["review_excluded"] or candidate["review_excluded"]:
                skipped.append({"item_id": item_id, "candidate_id": candidate_id, "reason": "row no longer active"})
                continue
            years_ok = item["year"] is None or candidate["year"] is None or abs(int(item["year"]) - int(candidate["year"])) <= 3
            if str(item["tmdb_id"] or "").strip() or _base_name_for_dedup(item["name"] or "") != _base_name_for_dedup(candidate["name"] or "") or not years_ok:
                skipped.append({"item_id": item_id, "candidate_id": candidate_id, "reason": "identity changed or title/year no longer matches"})
                continue
        finally:
            conn.close()
        try:
            merge(item_id, candidate_id)
            merged += 1
        except Exception as exc:
            logger.warning("[vod_db] possible-match merge %s %s->%s failed: %s", content_type, item_id, candidate_id, exc)
            skipped.append({"item_id": item_id, "candidate_id": candidate_id, "reason": f"merge failed: {exc}"})
    return {"merged": merged, "skipped": skipped}


def bulk_ignore_possible_metadata_matches(content_type: str, rows: list[dict]) -> int:
    """Dismiss approved candidate pairs so the item remains a separate entry."""
    if content_type not in ("movie", "series") or not rows or len(rows) > 250:
        raise ValueError("select between 1 and 250 items")
    table = "movies" if content_type == "movie" else "series"
    pairs: set[tuple[int, int]] = set()
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        for row in rows:
            item_id = int(row["item_id"])
            item = conn.execute(f"SELECT name, year, tmdb_id, review_excluded FROM {table} WHERE id=?", (item_id,)).fetchone()
            if not item or item["review_excluded"] or str(item["tmdb_id"] or "").strip():
                continue
            for candidate_id in row.get("candidate_ids", []):
                candidate_id = int(candidate_id)
                candidate = conn.execute(f"SELECT name, year, review_excluded FROM {table} WHERE id=?", (candidate_id,)).fetchone()
                if not candidate or candidate["review_excluded"] or candidate_id == item_id:
                    continue
                same_title = _base_name_for_dedup(item["name"] or "") == _base_name_for_dedup(candidate["name"] or "")
                year_ok = item["year"] is None or candidate["year"] is None or abs(int(item["year"]) - int(candidate["year"])) <= 3
                if same_title and year_ok:
                    pairs.add((min(item_id, candidate_id), max(item_id, candidate_id)))
        if not pairs:
            conn.rollback()
            return 0
        conn.executemany(
            "INSERT OR IGNORE INTO duplicate_ignores (content_type, signature, created_at) VALUES (?,?,?)",
            [(content_type, _duplicate_ignore_signature(list(pair)), _now()) for pair in sorted(pairs)],
        )
        _commit_with_retry(conn)
        return len(pairs)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def record_tmdb_lookup_failure(content_type: str, item_id: int, tmdb_id: str, error: str = "TMDB returned 404 Not Found") -> None:
    """Persist a confirmed invalid TMDB identity for reviewer correction --
    called when tmdb_sync raises TmdbNotFoundError for an id already stored
    on this item (see enrich_movie / reconcile_known_series_identities)."""
    now = _now()
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                """INSERT INTO tmdb_lookup_failures
               (content_type,item_id,tmdb_id,last_error,first_failed_at,last_failed_at,attempts)
               VALUES (?,?,?,?,?,?,1)
               ON CONFLICT(content_type,item_id) DO UPDATE SET
                 tmdb_id=excluded.tmdb_id, last_error=excluded.last_error,
                 last_failed_at=excluded.last_failed_at, attempts=tmdb_lookup_failures.attempts+1""",
                (content_type, item_id, str(tmdb_id), error, now, now),
            )
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def clear_tmdb_lookup_failure(content_type: str, item_id: int) -> None:
    """Drop a tracked lookup failure once its tmdb_id is corrected/cleared
    (set_tmdb_id, clear_tmdb_id) or a later lookup for the same id succeeds."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("DELETE FROM tmdb_lookup_failures WHERE content_type=? AND item_id=?", (content_type, item_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def list_tmdb_lookup_failures(content_type: str | None = None) -> dict:
    """Reviewer queue for stored TMDB IDs that TMDB confirmed no longer
    exist -- distinct from list_metadata_review (no id at all / ambiguous),
    this is an id that WAS valid and now 404s."""
    conn = _connect()
    try:
        out: dict = {}
        for requested_type, table, key in (("movie", "movies", "movies"), ("series", "series", "series")):
            if content_type not in (None, requested_type):
                continue
            rows = [dict(r) for r in conn.execute(
                f"""SELECT t.*, f.tmdb_id AS invalid_tmdb_id, f.last_error,
                       f.last_failed_at, f.attempts
                FROM {table} t JOIN tmdb_lookup_failures f
                  ON f.content_type=? AND f.item_id=t.id
                WHERE t.review_excluded=0
                ORDER BY f.last_failed_at DESC, t.name""",
                (requested_type,),
            ).fetchall()]
            out[key] = rows
        conn.close()
        return out
    finally:
        conn.close()


def record_manual_library_match(content_type: str, item_id: int, *, tmdb_id: str | None,
                                name: str | None = None, year: int | None = None) -> int:
    """A human's TMDB decision (picked a match, or cleared a wrong one) on a
    movie/series must outlive rescans of any library source feeding it.
    Without this, library_matcher.resolve would keep reusing its OLD automatic
    decision -- so a cleared wrong match would be re-applied on the next scan.
    Writes source='manual' rows (never overwritten by automatic decisions):
    status 'matched' when tmdb_id is given, 'unmatched' when it is None.
    Returns how many library sources were updated (0 for non-library items)."""
    conn = _connect()
    try:
        try:
            if content_type == "movie":
                rows = conn.execute(
                    "SELECT ms.provider_id AS pid, ms.provider_stream_id AS key FROM movie_sources ms "
                    "JOIN providers p ON p.id=ms.provider_id WHERE ms.movie_id=? AND p.provider_type='library'",
                    (item_id,),
                ).fetchall()
                targets = [(r["pid"], r["key"], "movie") for r in rows]
            else:
                rows = conn.execute(
                    "SELECT ss.provider_id AS pid, ss.provider_series_id AS key FROM series_sources ss "
                    "JOIN providers p ON p.id=ss.provider_id WHERE ss.series_id=? AND p.provider_type='library'",
                    (item_id,),
                ).fetchall()
                targets = [(r["pid"], r["key"][4:] if r["key"].startswith("lib-") else r["key"], "series") for r in rows]
        finally:
            conn.close()
        for pid, key, kind in targets:
            upsert_library_match(
                pid, key, kind, status="matched" if tmdb_id else "unmatched", query="manual",
                tmdb_id=tmdb_id, title=name if tmdb_id else None, year=year if tmdb_id else None,
                confidence="manual" if tmdb_id else None,
                reason=None if tmdb_id else "match cleared manually", source="manual",
            )
        return len(targets)
    finally:
        conn.close()


def resolve_year_review(content_type: str, item_id: int, year: int, tmdb_id: str | None = None) -> dict:
    """Sets the correct year (and tmdb_id, if known) on a flagged item and
    clears the flag. If that year now exactly matches an existing item of
    the same name, merges into it instead of leaving two rows around."""
    with _WRITE_LOCK:
        table = "movies" if content_type == "movie" else "series"
        conn = _connect()
        try:
            row = conn.execute(f"SELECT * FROM {table} WHERE id=?", (item_id,)).fetchone()
            if not row:
                conn.close()
                raise ValueError(f"{content_type} {item_id} not found")

            my_tmdb = tmdb_id or row["tmdb_id"]
            existing = conn.execute(
                f"SELECT id, tmdb_id FROM {table} WHERE name=? AND year=? AND id != ? "
                f"ORDER BY (tmdb_id IS NOT NULL AND tmdb_id != ?) ASC, id ASC",
                (row["name"], year, item_id, my_tmdb or ""),
            ).fetchone()
            # Different confirmed tmdb_ids = different films sharing title+year.
            if existing and _tmdb_ids_conflict(my_tmdb, existing["tmdb_id"]):
                existing = None
            conn.close()

            if existing:
                if content_type == "movie":
                    merge_movie(item_id, existing["id"])
                else:
                    merge_series(item_id, existing["id"])
                if tmdb_id:
                    clear_tmdb_lookup_failure(content_type, item_id)
                    record_manual_library_match(content_type, existing["id"], tmdb_id=tmdb_id, name=row["name"], year=year)
                _settle_auto_match(content_type, item_id)
                return {"merged_into": existing["id"]}

            conn = _connect()
            try:
                fields = {"year": year, "needs_year_review": 0}
                if tmdb_id:
                    fields["tmdb_id"] = tmdb_id
                sets = ", ".join(f"{k}=?" for k in fields)
                conn.execute(f"UPDATE {table} SET {sets}, updated_at=? WHERE id=?", (*fields.values(), _now(), item_id))
                _commit_with_retry(conn)
                conn.close()
                if tmdb_id:
                    clear_tmdb_lookup_failure(content_type, item_id)
                    if content_type == "movie":
                        auto_merge_movie_by_tmdb(item_id)
                    else:
                        auto_merge_series_by_tmdb(item_id)
                    record_manual_library_match(content_type, item_id, tmdb_id=tmdb_id, name=row["name"], year=year)
                _settle_auto_match(content_type, item_id, reviewed=not tmdb_id)
                return {"resolved_id": item_id}
            finally:
                conn.close()
        finally:
            conn.close()


# ── Missing artwork ──────────────────────────────────────────────────────────
# Poster/tmdb_id normally come straight from the XC provider's own metadata
# (see vod_importer.enrich_movie/enrich_series) -- when a provider's catalog
# just doesn't have artwork for something (or its title is mangled enough
# that the provider's own match failed), this is the browse-and-fix queue: a
# real TMDB search (tmdb_sync.search_title) a human or the AI picks from,
# same review-before-apply shape as needs_year_review above.

# Broad non-Latin-script detector -- not tied to any one language (Arabic,
# Thai, Chinese/Japanese/Korean, Cyrillic, Greek, Hebrew, Devanagari all
# match) so "filter out foreign-script titles" works the same way for any
# deployment's actual catalog mix, not just the language a given provider
# happens to include a lot of.
_NON_LATIN_RE = re.compile(
    "[؀-ۿݐ-ݿ"   # Arabic
    "֐-׿"                 # Hebrew
    "฀-๿"                 # Thai
    "一-鿿㐀-䶿"    # CJK
    "぀-ヿ"                 # Hiragana/Katakana
    "가-힯"                 # Hangul
    "Ѐ-ӿ"                 # Cyrillic
    "Ͱ-Ͽ"                 # Greek
    "ऀ-ॿ]"                # Devanagari
)


def _is_non_latin_name(name: str) -> bool:
    return bool(_NON_LATIN_RE.search(name))


# Some real XC providers tag language/dub/sub variants with a leading
# "XX|" code (e.g. "AR| Apex", "ALB| Apex", "IN| TELUGU| Apex") -- a much
# broader and more precise signal than script detection alone, since it
# also flags Latin-script variants (French, German, Spanish...) and, unlike
# a fixed language list, works for whatever codes a given deployment's
# providers actually use rather than ones picked in advance.
_LANG_PREFIX_PIPE_RE = re.compile(r"^([A-Z]{2,6})\|")
# Colon-style prefixes ("AR: Movie Title") are only ever stripped/detected
# when the code is a KNOWN language code, never any 2-6 capital letters --
# unlike "|", a colon is common in real titles ("Kill Bill: Volume 1",
# "CSI: Miami", "NCIS: New Orleans"), so a fuzzy match here would misdetect
# real titles as language-tagged across every feature that reuses this
# (duplicate-sibling detection, missing-artwork/library-language filtering).
_LANG_PREFIX_COLON_RE = re.compile(r"^([A-Z]{2,6}):\s")
# Dash-style prefixes ("FR - Movie Title") -- same whitelist-only reasoning
# as colon below: a bare dash is common enough in real titles ("Spider-Man",
# "Stars 80, la suite") that fuzzy-matching any 2-6 capital letters would
# misdetect them, so this only fires for a KNOWN language code too.
_LANG_PREFIX_DASH_RE = re.compile(r"^([A-Z]{2,6})\s-\s")
_KNOWN_LANGUAGE_CODES = {
    "EN", "AR", "FR", "ES", "DE", "IT", "PT", "BR", "RU", "TR", "PL", "NL",
    "GR", "HU", "BG", "RO", "SE", "NO", "DK", "FI", "CZ", "SK", "HR", "SR",
    "SL", "UA", "IN", "HI", "ZH", "CN", "JA", "JP", "KO", "KR", "TH", "VI",
    "ID", "MY", "HE", "FA", "UR", "BN", "TA", "TE", "PK", "AF", "SW", "ALB",
    "EXYU", "LT", "LV", "EE", "GE", "AM", "AZ", "KZ", "SC", "IR",
}
# Real titles that happen to start with "<known code>: " or "<known code> - "
# -- checked against the colon/dash matches specifically (never the pipe
# match, which no real title ever collides with). Confirmed against TMDB:
# "IT: Chapter Two" (2019) is the only real title colliding with "IT"
# (Italian); add further entries here if another known code ever turns out
# to collide with a real title.
_LANG_PREFIX_COLON_EXCEPTIONS = {"it: chapter two"}
# KNM: "HI" (2014 Telugu/Bollywood horror-comedy) and "PK" (2014 Aamir Khan
# Bollywood comedy) are real bare titles; some providers tag them
# "HI - 2014" / "PK - 2014" (title + year, no separate title text), which
# the dash-prefix pattern misreads as a language-tagged foreign title.
# "SC - 3 Bed, 2 Bath, 1 Ghost (2023)" is a real EN title colliding with SC
# (Seychellois Creole), found via DB aggregate language counts. Matched as
# a startswith prefix (like the colon exceptions) so a real language-tagged
# title using the same bare code plus more text still detects correctly.
_LANG_PREFIX_DASH_EXCEPTIONS: set[str] = {"hi - 2014", "pk - 2014", "sc - 3 bed, 2 bath, 1 ghost"}


def _colon_prefix_code(name: str) -> str | None:
    m = _LANG_PREFIX_COLON_RE.match(name)
    if not m or m.group(1) not in _KNOWN_LANGUAGE_CODES:
        return None
    lowered = name.strip().lower()
    if any(lowered.startswith(exc) for exc in _LANG_PREFIX_COLON_EXCEPTIONS):
        return None
    return m.group(1)


def _dash_prefix_code(name: str) -> str | None:
    m = _LANG_PREFIX_DASH_RE.match(name)
    if not m or m.group(1) not in _KNOWN_LANGUAGE_CODES:
        return None
    lowered = name.strip().lower()
    if any(lowered.startswith(exc) for exc in _LANG_PREFIX_DASH_EXCEPTIONS):
        return None
    return m.group(1)


def _name_prefix_code(name: str) -> str | None:
    m = _LANG_PREFIX_PIPE_RE.match(name)
    if m:
        return m.group(1)
    code = _colon_prefix_code(name)
    if code:
        return code
    return _dash_prefix_code(name)


# Some providers only tag language at the category level ("[FR] NETFLIX")
# rather than per-title -- or per-title tagging exists but is malformed in a
# way _name_prefix_code doesn't catch (stray leading whitespace, a zero-width
# character before the code, lowercase, a typo'd separator). This is checked
# only as a fallback, never in place of a detected title prefix: ~2% of real
# rows carry a title prefix that legitimately disagrees with their category
# (e.g. a Kurdish-tagged title filed under an "Africa Movies" category) --
# the per-item tag is the more specific, more trustworthy signal when present.
_CATEGORY_PREFIX_BRACKET_RE = re.compile(r"^\[([A-Z]{2,6})\]")
# KNM: 2026-10-27 -- some providers tag the category at the end ("Series Korean [KR]")
_CATEGORY_SUFFIX_BRACKET_RE = re.compile(r"\[([A-Z]{2,6})\]$")


def _category_prefix_code(category_name: str | None) -> str | None:
    if not category_name:
        return None
    name = category_name.strip()
    m = _CATEGORY_PREFIX_BRACKET_RE.match(name) or _CATEGORY_SUFFIX_BRACKET_RE.search(name)
    if not m:
        return None
    code = m.group(1)
    return code if code in _KNOWN_LANGUAGE_CODES else None


def _strip_one_lang_prefix(name: str) -> str | None:
    """One leading language-style prefix removed, or None if there isn't
    one -- see _name_prefix_code for why colon/dash-matching is
    whitelist-only."""
    m = _LANG_PREFIX_PIPE_RE.match(name)
    if m:
        return name[m.end():].strip()
    if _colon_prefix_code(name):
        return _LANG_PREFIX_COLON_RE.sub("", name, count=1).strip()
    if _dash_prefix_code(name):
        return _LANG_PREFIX_DASH_RE.sub("", name, count=1).strip()
    return None


def _strip_lang_prefixes(name: str) -> str:
    """Repeated -- some providers double-tag (e.g. "IN| TELUGU| Apex") --
    strip every leading language-style layer to get the bare title, used to
    match a language-tagged row against its same-content sibling in another
    language (see smart_bulk_exclude)."""
    while True:
        new_name = _strip_one_lang_prefix(name)
        if new_name is None or new_name == name:
            return name
        name = new_name


# Providers tag genuinely multi-track content "[MULTI-LANG]" (category) and/or
# "[MULTI-SUB]" (title). It isn't a real language code, so it is its own bucket
# that language filters never hide and merge gates treat as compatible with any
# language (vod_manager-vsz).
MULTI_LANGUAGE = "MULTI"
_MULTI_TAG_RE = re.compile(r"MULTI[-_ ]?(?:LANG|SUB)S?", re.IGNORECASE)


def _languages_overlap(a: set[str], b: set[str]) -> bool:
    return bool(a & b) or MULTI_LANGUAGE in a or MULTI_LANGUAGE in b


def _any_language_enabled(langs: set[str], enabled: set[str]) -> bool:
    return bool(langs & enabled) or MULTI_LANGUAGE in langs


def _source_language(raw_name: str | None, category_name: str | None = None) -> str:
    """Per-source language for movie_sources/episode_sources/series_sources,
    computed from the provider's raw_name via the same prefix-detection used
    for import-time archiving (_name_prefix_code). Falls back to the
    provider category's own "[XX]" bracket tag (_category_prefix_code) when
    the title has no detected prefix -- catches titles under a
    correctly-tagged category whose own tag is missing or malformed.
    Defaults to "EN" when neither signal is present -- an untagged title
    under an untagged/generic category is treated as English/Spanish-safe,
    matching how providers actually tag things (the absence of a prefix is
    the common case for EN/ES content, not a sign of unknown language)."""
    code = _name_prefix_code(raw_name) if raw_name else None
    if code:
        return code
    # No explicit title prefix: a MULTI tag on the title or its category marks
    # multi-track content, which no single-language setting should hide.
    if (raw_name and _MULTI_TAG_RE.search(raw_name)) or (category_name and _MULTI_TAG_RE.search(category_name)):
        return MULTI_LANGUAGE
    return _category_prefix_code(category_name) or "EN"


def _enabled_languages_clause(column: str) -> tuple[str, list[str]]:
    """SQL fragment + bind params gating `column` to config.get_enabled_languages()
    (default EN+ES, user-adjustable). Sources whose language isn't in that
    set are excluded from playback/export/failover entirely -- rows stay in
    the DB untouched, just filtered out of read paths that opt into this
    clause. See config.get_enabled_languages for why this is separate from
    the import-time language exclusion."""
    codes = get_enabled_languages()
    placeholders = ",".join("?" * len(codes))
    return f"(COALESCE({column}, 'EN') IN ({placeholders}) OR {column} = '{MULTI_LANGUAGE}')", codes


_BACKFILL_TABLES = [
    ("movie_sources", "movie_id", "movies"),
    ("episode_sources", "episode_id", "episodes"),
    ("series_sources", "series_id", "series"),
]


def language_backfill_dry_run_report(sample_size: int = 5) -> dict:
    """Existing rows written before the language column existed (or by any
    write path not yet updated to populate it) still have language IS NULL.
    Reports what apply_language_backfill would set each of them to -- per
    table, per detected code, a count and a few sample parent titles --
    so the change can be sanity-checked before touching any data."""
    conn = _connect()
    try:
        report = {}
        for table, fk_col, parent_table in _BACKFILL_TABLES:
            rows = conn.execute(
                f"SELECT raw_name, provider_category_name, {fk_col} AS parent_id FROM {table} WHERE language IS NULL"
            ).fetchall()
            by_code: dict[str, dict] = {}
            for row in rows:
                code = _source_language(row["raw_name"], row["provider_category_name"])
                bucket = by_code.setdefault(code, {"count": 0, "sample_titles": [], "_parent_ids": set()})
                bucket["count"] += 1
                bucket["_parent_ids"].add(row["parent_id"])
            for code, bucket in by_code.items():
                sample_ids = list(bucket.pop("_parent_ids"))[:sample_size]
                if sample_ids:
                    placeholders = ",".join("?" for _ in sample_ids)
                    name_rows = conn.execute(
                        f"SELECT name FROM {parent_table} WHERE id IN ({placeholders})", sample_ids
                    ).fetchall()
                    bucket["sample_titles"] = [r["name"] for r in name_rows]
            report[table] = by_code
        conn.close()
        return report
    finally:
        conn.close()


def apply_language_backfill() -> int:
    """Writes the computed language (see language_backfill_dry_run_report)
    onto every existing movie_sources/episode_sources/series_sources row
    that doesn't have one yet. Can touch well over a million rows on a real
    catalog, so -- same reasoning as merge_duplicate_groups_bulk's identical
    pattern (see its docstring) -- this commits and releases/reacquires
    _WRITE_LOCK every batch_size rows rather than holding one giant
    transaction + the write lock for the whole run, which would starve
    every other writer (imports, enrichment) and balloon the WAL file for
    however many minutes the full pass takes. Returns the total number of
    rows updated."""
    batch_size = 25
    total = 0
    for table, _fk_col, _parent_table in _BACKFILL_TABLES:
        rows = _connect().execute(f"SELECT id, raw_name, provider_category_name FROM {table} WHERE language IS NULL").fetchall()
        _WRITE_LOCK.acquire()
        try:
            conn = _connect()
            try:
                for i, row in enumerate(rows):
                    conn.execute(
                        f"UPDATE {table} SET language = ? WHERE id = ?",
                        (_source_language(row["raw_name"], row["provider_category_name"]), row["id"]),
                    )
                    if (i + 1) % batch_size == 0:
                        _commit_with_retry(conn)
                        _WRITE_LOCK.release()
                        _WRITE_LOCK.acquire()
                _commit_with_retry(conn)
                conn.close()
            finally:
                conn.close()
        finally:
            _WRITE_LOCK.release()
        total += len(rows)
    return total


def _undecided_filter(table: str) -> str:
    # KNM: 2026-11-05 - recompute must not revert languages approved via probe review or manual
    # confirmation (series_sources has no decision column, so it is unaffected).
    if table in ("movie_sources", "episode_sources"):
        return " AND COALESCE(language_probe_decision, '') != 'approved'"
    return ""


def language_recompute_dry_run_report(sample_size: int = 5) -> dict:
    """Rows that already have a language set, but whose stored value no
    longer matches what _source_language would compute today -- i.e. they
    were classified by a since-fixed bug (e.g. a missing prefix code)
    rather than never classified at all. Distinct from
    language_backfill_dry_run_report, which only covers language IS NULL
    rows. Reports what apply_language_recompute would change, per table,
    per newly-detected code, so it can be sanity-checked before touching
    any data."""
    conn = _connect()
    try:
        report = {}
        for table, fk_col, parent_table in _BACKFILL_TABLES:
            rows = conn.execute(
                f"SELECT raw_name, provider_category_name, language, {fk_col} AS parent_id FROM {table} WHERE language IS NOT NULL{_undecided_filter(table)}"
            ).fetchall()
            by_code: dict[str, dict] = {}
            for row in rows:
                recomputed = _source_language(row["raw_name"], row["provider_category_name"])
                if recomputed == row["language"]:
                    continue
                bucket = by_code.setdefault(recomputed, {"count": 0, "sample_titles": [], "_parent_ids": set()})
                bucket["count"] += 1
                bucket["_parent_ids"].add(row["parent_id"])
            for code, bucket in by_code.items():
                sample_ids = list(bucket.pop("_parent_ids"))[:sample_size]
                if sample_ids:
                    placeholders = ",".join("?" for _ in sample_ids)
                    name_rows = conn.execute(
                        f"SELECT name FROM {parent_table} WHERE id IN ({placeholders})", sample_ids
                    ).fetchall()
                    bucket["sample_titles"] = [r["name"] for r in name_rows]
            if by_code:
                report[table] = by_code
        conn.close()
        return report
    finally:
        conn.close()


def apply_language_recompute() -> int:
    """Writes the recomputed language (see language_recompute_dry_run_report)
    onto every existing movie_sources/episode_sources/series_sources row
    whose stored value disagrees with what _source_language computes now.
    Safe to re-run -- once nothing disagrees, it becomes a no-op. The
    scan/recompute over every already-classified row (can be well over a
    million) runs without the write lock, since only real mismatches need
    one; those are then written in batches, releasing/reacquiring
    _WRITE_LOCK every batch_size rows -- same reasoning as
    apply_language_backfill (see its docstring). Returns the total number
    of rows updated."""
    batch_size = 25
    total = 0
    for table, _fk_col, _parent_table in _BACKFILL_TABLES:
        rows = _connect().execute(f"SELECT id, raw_name, provider_category_name, language FROM {table} WHERE language IS NOT NULL{_undecided_filter(table)}").fetchall()
        mismatches = [(row["id"], recomputed) for row in rows
                      if (recomputed := _source_language(row["raw_name"], row["provider_category_name"])) != row["language"]]
        if not mismatches:
            continue
        _WRITE_LOCK.acquire()
        try:
            conn = _connect()
            try:
                for i, (row_id, recomputed) in enumerate(mismatches):
                    conn.execute(f"UPDATE {table} SET language = ? WHERE id = ?", (recomputed, row_id))
                    if (i + 1) % batch_size == 0:
                        _commit_with_retry(conn)
                        _WRITE_LOCK.release()
                        _WRITE_LOCK.acquire()
                _commit_with_retry(conn)
                conn.close()
            finally:
                conn.close()
        finally:
            _WRITE_LOCK.release()
        total += len(mismatches)
    return total


def _missing_artwork_clause(search: str | None, excluded: bool, hide_adult: bool = True) -> tuple[str, list]:
    missing = "(poster_url IS NULL OR TRIM(poster_url) = '' OR (poster_url LIKE 'https://image.tmdb.org/t/p/%' AND poster_url NOT LIKE 'https://image.tmdb.org/t/p/%/%'))"
    where = [missing, "review_excluded = ?"]
    params: list = [1 if excluded else 0]
    if hide_adult:
        where.append("COALESCE(is_adult, 0) = 0")
    if search:
        where.append("name LIKE ?")
        params.append(f"%{search}%")
    return f"WHERE {' AND '.join(where)}", params


def _missing_artwork_rows(table: str, search: str | None, excluded: bool, script: str | None, prefixes: list[str] | None = None, hide_adult: bool = True) -> list:
    """script/prefix filtering can't be expressed in SQL (SQLite has no
    Unicode script/category matching, and a leading-substring group-by is
    awkward in plain SQL), so when either is requested this fetches every
    matching row (already bounded by the poster/search/excluded filters,
    same as any other admin scan in this file) and filters in Python."""
    clause, params = _missing_artwork_clause(search, excluded, hide_adult)
    conn = _connect()
    try:
        rows = conn.execute(f"SELECT * FROM {table} {clause} ORDER BY name", params).fetchall()
        conn.close()
        if script == "non_latin":
            rows = [r for r in rows if _is_non_latin_name(r["name"])]
        if prefixes:
            wanted = set(prefixes)
            rows = [r for r in rows if _name_prefix_code(r["name"]) in wanted]
        return rows
    finally:
        conn.close()


def list_missing_artwork_prefixes(content_type: str, search: str | None = None, excluded: bool = False, script: str | None = None, hide_adult: bool = True) -> list[dict]:
    """Distinct "XX|"-style language-prefix codes actually present in the
    current filter scope, with counts -- powers a picker showing real
    options instead of a fixed guessed-in-advance language list."""
    table = "movies" if content_type == "movie" else "series"
    rows = _missing_artwork_rows(table, search, excluded, script, hide_adult=hide_adult)
    counts: dict[str, int] = {}
    for r in rows:
        code = _name_prefix_code(r["name"])
        if code:
            counts[code] = counts.get(code, 0) + 1
    return sorted(({"code": c, "count": n} for c, n in counts.items()), key=lambda x: -x["count"])


def list_missing_artwork(
    content_type: str, limit: int = 50, offset: int = 0, search: str | None = None,
    excluded: bool = False, script: str | None = None, prefixes: list[str] | None = None, hide_adult: bool = True,
) -> list[dict]:
    table = "movies" if content_type == "movie" else "series"
    rows = _missing_artwork_rows(table, search, excluded, script, prefixes, hide_adult)
    return [dict(r) for r in rows[offset:offset + limit]]


def count_missing_artwork(
    content_type: str, search: str | None = None, excluded: bool = False,
    script: str | None = None, prefixes: list[str] | None = None, hide_adult: bool = True,
) -> int:
    table = "movies" if content_type == "movie" else "series"
    if script or prefixes:
        return len(_missing_artwork_rows(table, search, excluded, script, prefixes, hide_adult))
    clause, params = _missing_artwork_clause(search, excluded, hide_adult)
    conn = _connect()
    try:
        n = conn.execute(f"SELECT COUNT(*) c FROM {table} {clause}", params).fetchone()["c"]
        conn.close()
        return n
    finally:
        conn.close()


def list_missing_artwork_page(
    content_type: str, limit: int = 50, offset: int = 0, search: str | None = None,
    excluded: bool = False, script: str | None = None, prefixes: list[str] | None = None, hide_adult: bool = True,
) -> dict:
    """Combined items+total in one pass -- calling list_missing_artwork and
    count_missing_artwork separately each re-runs the same full-table Python
    scan+filter whenever script/prefixes is set (once per call, so twice per
    page load, on top of the separate /prefixes/ scan), which is pure waste
    since it's the exact same row set both times."""
    table = "movies" if content_type == "movie" else "series"
    rows = _missing_artwork_rows(table, search, excluded, script, prefixes, hide_adult)
    return {"items": [dict(r) for r in rows[offset:offset + limit]], "total": len(rows)}


def list_missing_artwork_ids(
    content_type: str, search: str | None = None, excluded: bool = False,
    script: str | None = None, prefixes: list[str] | None = None, hide_adult: bool = True,
) -> list[int]:
    """Every matching id, not just one page -- backs the "select all
    matching this search" bulk actions (apply-poster/exclude), same pattern
    as list_all_movie_ids for category bulk-place."""
    table = "movies" if content_type == "movie" else "series"
    if script or prefixes:
        return [r["id"] for r in _missing_artwork_rows(table, search, excluded, script, prefixes, hide_adult)]
    clause, params = _missing_artwork_clause(search, excluded, hide_adult)
    conn = _connect()
    try:
        rows = conn.execute(f"SELECT id FROM {table} {clause}", params).fetchall()
        conn.close()
        return [r["id"] for r in rows]
    finally:
        conn.close()


def bulk_set_poster_url(content_type: str, ids: list[int], poster_url: str) -> int:
    """Blanket-apply one poster/placeholder image to many items at once --
    e.g. a generic logo for a whole batch of items a real per-title poster
    will never exist for (stock/creator content, local recordings)."""
    with _WRITE_LOCK:
        if not ids:
            return 0
        table = "movies" if content_type == "movie" else "series"
        conn = _connect()
        try:
            placeholders = ",".join("?" for _ in ids)
            conn.execute(
                f"UPDATE {table} SET poster_url=?, updated_at=? WHERE id IN ({placeholders})",
                (poster_url, _now(), *ids),
            )
            _commit_with_retry(conn)
            conn.close()
            return len(ids)
        finally:
            conn.close()


def bulk_set_review_excluded(content_type: str, ids: list[int], excluded: bool) -> int:
    """Archives/unarchives items out of (or back into) every review queue --
    Missing Artwork, Needs Review, Duplicate Finder -- without touching the
    content itself: still fully browsable/playable/categorizable, just no
    longer flagged as something that needs attention. For content a given
    deployment doesn't care to curate (e.g. a foreign-language catalog a
    user has no interest in enriching) rather than something to delete.

    Every caller of this is a human clicking an archive/un-archive control,
    so this always stamps review_excluded_manual=1 too -- the signal that
    stops import-time auto-archive (see vod_importer._should_auto_archive)
    from silently re-archiving something a human deliberately restored, the
    same is_adult/is_adult_manual pattern already used for adult-content
    auto-detection."""
    with _WRITE_LOCK:
        if not ids:
            return 0
        table = "movies" if content_type == "movie" else "series"
        id_col = "movie_id" if content_type == "movie" else "series_id"
        placements_table = "movie_category_placements" if content_type == "movie" else "series_category_placements"
        conn = _connect()
        try:
            placeholders = ",".join("?" for _ in ids)
            conn.execute(
                f"UPDATE {table} SET review_excluded=?, review_excluded_manual=1, updated_at=? WHERE id IN ({placeholders})",
                (1 if excluded else 0, _now(), *ids),
            )
            if excluded:
                # Archiving must be a TRUE archive: pull it out of every category
                # placement (manual AND smart) immediately, not just flip the flag
                # and wait for the next smart-category re-evaluation -- a manually
                # placed item would otherwise keep exporting to Dispatcharr forever,
                # the same visibility bug already fixed for import-time auto-archive
                # (see evaluate_smart_category's review_excluded filter).
                conn.execute(f"DELETE FROM {placements_table} WHERE {id_col} IN ({placeholders})", ids)
            _commit_with_retry(conn)
            conn.close()
            return len(ids)
        finally:
            conn.close()


def bulk_archive_language_probe_parents(items: list[dict]) -> dict:
    """Archive unique movie/series parents from Unknown Language Review atomically."""
    if not items or len(items) > 3000:
        raise ValueError("select between 1 and 3000 parent items")
    grouped: dict[str, set[int]] = {"movie": set(), "episode": set()}
    for item in items:
        kind = str(item.get("kind") or "")
        if kind not in grouped:
            raise ValueError("parent kind must be movie or episode")
        try:
            parent_id = int(item.get("item_id"))
        except (TypeError, ValueError):
            raise ValueError("parent id must be an integer") from None
        if parent_id <= 0:
            raise ValueError("parent ids must be positive")
        grouped[kind].add(parent_id)

    count = sum(len(ids) for ids in grouped.values())
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            for kind, ids in grouped.items():
                if not ids:
                    continue
                table = "movies" if kind == "movie" else "series"
                placements = "movie_category_placements" if kind == "movie" else "series_category_placements"
                fk = "movie_id" if kind == "movie" else "series_id"
                ordered_ids = sorted(ids)
                placeholders = ",".join("?" for _ in ordered_ids)
                found = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE id IN ({placeholders})", ordered_ids).fetchone()[0]
                if int(found) != len(ordered_ids):
                    raise ValueError("one or more selected parent items no longer exist")
                conn.execute(
                    f"UPDATE {table} SET review_excluded=1, review_excluded_manual=1, updated_at=? "
                    f"WHERE id IN ({placeholders})",
                    (_now(), *ordered_ids),
                )
                conn.execute(f"DELETE FROM {placements} WHERE {fk} IN ({placeholders})", ordered_ids)
            _commit_with_retry(conn)
            return {"action": "archived", "count": count}
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def smart_bulk_exclude(content_type: str, ids: list[int], keep_codes: list[str] | None, dry_run: bool = False) -> dict:
    """Archives each id UNLESS it's the only copy of that content in the
    pool -- e.g. don't archive "AR| Apex" if there's no "EN| Apex" (or
    unprefixed "Apex") to fall back on, since that would remove the only
    way to watch it at all, not just the non-preferred-language copy.
    Matches siblings by bare title (language prefix stripped) across the
    WHOLE table, not just the filtered candidate set -- the keeper sibling
    might already be fully enriched and outside whatever scope produced
    `ids` (e.g. it already has a poster, so it's not in a Missing Artwork
    scan). keep_codes: prefix codes that count as an acceptable sibling,
    in addition to no-prefix-at-all (always treated as the base/native
    listing). dry_run: compute the same archived/skipped counts without
    writing anything -- backs a live "this is what would happen" preview,
    since changing keep_codes has no visible effect otherwise until after
    you've already committed the archive."""
    if not ids:
        return {"archived": 0, "skipped": 0, "skipped_examples": []}
    table = "movies" if content_type == "movie" else "series"
    conn = _connect()
    try:
        all_rows = conn.execute(f"SELECT id, name FROM {table}").fetchall()
        conn.close()

        by_id: dict[int, dict] = {}
        by_bare: dict[str, list[dict]] = {}
        for r in all_rows:
            code = _name_prefix_code(r["name"])
            entry = {"id": r["id"], "name": r["name"], "code": code}
            by_id[r["id"]] = entry
            by_bare.setdefault(_strip_lang_prefixes(r["name"]), []).append(entry)

        keep_set = set(keep_codes or [])
        to_archive = []
        skipped_names = []
        for item_id in ids:
            entry = by_id.get(item_id)
            if not entry:
                continue
            bare = _strip_lang_prefixes(entry["name"])
            has_keeper = any(
                sib["id"] != item_id and (sib["code"] is None or sib["code"] in keep_set)
                for sib in by_bare.get(bare, [])
            )
            if has_keeper:
                to_archive.append(item_id)
            else:
                skipped_names.append(entry["name"])

        if dry_run:
            return {"archived": len(to_archive), "skipped": len(skipped_names), "skipped_examples": skipped_names[:10]}
        archived = bulk_set_review_excluded(content_type, to_archive, True)
        return {"archived": archived, "skipped": len(skipped_names), "skipped_examples": skipped_names[:10]}
    finally:
        conn.close()


# ── Whole-library language filter ───────────────────────────────────────────
# Same script/prefix filtering as Missing Artwork, but over the entire pool
# rather than just the poster-missing subset -- lets a deployment curate its
# catalog by language broadly, not only where a poster happens to be
# missing (a title with a real poster is just as much "not in my language"
# as one without).

def _library_clause(search: str | None, excluded: bool | None) -> tuple[str, list]:
    where = []
    params: list = []
    if excluded is not None:
        where.append("review_excluded = ?")
        params.append(1 if excluded else 0)
    if search:
        where.append("name LIKE ?")
        params.append(f"%{search}%")
    clause = f"WHERE {' AND '.join(where)}" if where else ""
    return clause, params


def _library_rows(table: str, search: str | None, excluded: bool | None, script: str | None, prefixes: list[str] | None) -> list:
    clause, params = _library_clause(search, excluded)
    conn = _connect()
    try:
        rows = conn.execute(f"SELECT * FROM {table} {clause} ORDER BY name", params).fetchall()
        conn.close()
        if script == "non_latin":
            rows = [r for r in rows if _is_non_latin_name(r["name"])]
        if prefixes:
            wanted = set(prefixes)
            rows = [r for r in rows if _name_prefix_code(r["name"]) in wanted]
        return rows
    finally:
        conn.close()


def list_library_filtered(
    content_type: str, limit: int = 50, offset: int = 0, search: str | None = None,
    excluded: bool | None = None, script: str | None = None, prefixes: list[str] | None = None,
) -> list[dict]:
    table = "movies" if content_type == "movie" else "series"
    if not script and not prefixes:
        clause, params = _library_clause(search, excluded)
        conn = _connect()
        try:
            rows = conn.execute(f"SELECT * FROM {table} {clause} ORDER BY name LIMIT ? OFFSET ?", (*params, limit, offset)).fetchall()
            conn.close()
            return [dict(r) for r in rows]
        finally:
            conn.close()
    rows = _library_rows(table, search, excluded, script, prefixes)
    return [dict(r) for r in rows[offset:offset + limit]]


def count_library_filtered(
    content_type: str, search: str | None = None, excluded: bool | None = None,
    script: str | None = None, prefixes: list[str] | None = None,
) -> int:
    table = "movies" if content_type == "movie" else "series"
    if not script and not prefixes:
        clause, params = _library_clause(search, excluded)
        conn = _connect()
        try:
            n = conn.execute(f"SELECT COUNT(*) c FROM {table} {clause}", params).fetchone()["c"]
            conn.close()
            return n
        finally:
            conn.close()
    return len(_library_rows(table, search, excluded, script, prefixes))


def list_library_page(
    content_type: str, limit: int = 50, offset: int = 0, search: str | None = None,
    excluded: bool | None = None, script: str | None = None, prefixes: list[str] | None = None,
) -> dict:
    """Combined items+total in one pass when script/prefixes forces the
    Python-side scan (same reasoning as list_missing_artwork_page) -- the
    plain search/excluded-only case still uses cheap SQL-native
    LIMIT/OFFSET + COUNT(*), not a full-table fetch, since that's the
    common case (no language filter engaged at all)."""
    table = "movies" if content_type == "movie" else "series"
    if not script and not prefixes:
        return {
            "items": list_library_filtered(content_type, limit, offset, search, excluded, script, prefixes),
            "total": count_library_filtered(content_type, search, excluded, script, prefixes),
        }
    rows = _library_rows(table, search, excluded, script, prefixes)
    return {"items": [dict(r) for r in rows[offset:offset + limit]], "total": len(rows)}


def list_library_ids(
    content_type: str, search: str | None = None, excluded: bool | None = None,
    script: str | None = None, prefixes: list[str] | None = None,
) -> list[int]:
    table = "movies" if content_type == "movie" else "series"
    if not script and not prefixes:
        clause, params = _library_clause(search, excluded)
        conn = _connect()
        try:
            rows = conn.execute(f"SELECT id FROM {table} {clause}", params).fetchall()
            conn.close()
            return [r["id"] for r in rows]
        finally:
            conn.close()
    return [r["id"] for r in _library_rows(table, search, excluded, script, prefixes)]


# Real pool data turns up name-prefix codes that match the language-tag
# pattern (2-6 capital letters + separator) but aren't a language at all --
# a provider's own content-category shorthand riding the same convention
# (confirmed live: "SOCCER|" tags sports content in a real test catalog).
# Excluded only from the Import Language Exclusion picker specifically --
# _name_prefix_code itself is unchanged, so duplicate-sibling detection and
# the other features that reuse it still see these codes normally.
_NON_LANGUAGE_PIPE_TAGS = {"SOCCER"}


def list_all_pool_prefixes() -> list[dict]:
    """Every distinct language-style name prefix ("AR|", "EN|", ...)
    actually present across the WHOLE pool right now (movies and series
    combined, no filters) -- these are arbitrary provider-chosen tags, not
    a fixed ISO list, so the only reliable source of "what codes exist" is
    the pool itself. Backs the Import Language Exclusion picker so an admin
    can select real, currently-seen codes instead of guessing/typing them
    blind."""
    conn = _connect()
    try:
        counts: dict[str, int] = {}
        for table in ("movies", "series"):
            rows = conn.execute(f"SELECT name FROM {table}").fetchall()
            for r in rows:
                code = _name_prefix_code(r["name"])
                if code and code not in _NON_LANGUAGE_PIPE_TAGS:
                    counts[code] = counts.get(code, 0) + 1
        conn.close()
        return sorted(({"code": c, "count": n} for c, n in counts.items()), key=lambda x: -x["count"])
    finally:
        conn.close()


def list_all_pool_country_suffixes() -> list[dict]:
    """Every known trailing "(<country code>)" tag (_country_suffix_code,
    allowlist-only against _KNOWN_COUNTRY_SUFFIX_CODES) actually present
    across the WHOLE pool right now, with live counts -- same shape and
    reasoning as list_all_pool_prefixes above, just for Import Country
    Exclusion's picker instead of Import Language Exclusion's."""
    conn = _connect()
    try:
        counts: dict[str, int] = {}
        for table in ("movies", "series"):
            rows = conn.execute(f"SELECT name FROM {table}").fetchall()
            for r in rows:
                code = _country_suffix_code(r["name"])
                if code:
                    counts[code] = counts.get(code, 0) + 1
        conn.close()
        return sorted(({"code": c, "count": n} for c, n in counts.items()), key=lambda x: -x["count"])
    finally:
        conn.close()


def list_library_prefixes(content_type: str, search: str | None = None, excluded: bool | None = None, script: str | None = None) -> list[dict]:
    table = "movies" if content_type == "movie" else "series"
    rows = _library_rows(table, search, excluded, script, None)
    counts: dict[str, int] = {}
    for r in rows:
        code = _name_prefix_code(r["name"])
        if code:
            counts[code] = counts.get(code, 0) + 1
    return sorted(({"code": c, "count": n} for c, n in counts.items()), key=lambda x: -x["count"])


def resolve_missing_artwork(
    content_type: str, item_id: int, poster_url: str,
    tmdb_id: str | None = None, name: str | None = None, year: int | None = None,
) -> dict:
    """Applies a chosen TMDB match (or a manually-entered poster URL) to a
    missing-artwork item. name/year are optional -- a corrected search query
    often reveals the *stored* name was the actual problem, so a reviewer or
    the AI can fix that at the same time, not just the poster. Same
    merge-on-collision safety as resolve_year_review: if the corrected
    name/year now matches an existing pool entry exactly, merge into it
    rather than leaving two rows with the same identity."""
    with _WRITE_LOCK:
        table = "movies" if content_type == "movie" else "series"
        conn = _connect()
        try:
            row = conn.execute(f"SELECT * FROM {table} WHERE id=?", (item_id,)).fetchone()
            if not row:
                conn.close()
                raise ValueError(f"{content_type} {item_id} not found")

            final_name = name.strip() if name and name.strip() else row["name"]
            final_year = year if year is not None else row["year"]

            existing = None
            if (final_name, final_year) != (row["name"], row["year"]):
                existing = conn.execute(
                    f"SELECT id, tmdb_id FROM {table} WHERE name=? AND year IS ? AND id != ? "
                    f"ORDER BY (tmdb_id IS NOT NULL AND tmdb_id != ?) ASC, id ASC",
                    (final_name, final_year, item_id, (tmdb_id or row["tmdb_id"]) or ""),
                ).fetchone()
                # Different confirmed tmdb_ids = different films; don't merge.
                if existing and _tmdb_ids_conflict(tmdb_id or row["tmdb_id"], existing["tmdb_id"]):
                    existing = None

            if existing:
                # Give the surviving row the poster/tmdb_id before folding this one
                # into it, in case it was ALSO missing artwork.
                conn.execute(
                    f"UPDATE {table} SET poster_url=COALESCE(NULLIF(poster_url,''), ?), "
                    f"tmdb_id=COALESCE(tmdb_id, ?), updated_at=? WHERE id=?",
                    (poster_url, tmdb_id, _now(), existing["id"]),
                )
                _commit_with_retry(conn)
                conn.close()
                if content_type == "movie":
                    merge_movie(item_id, existing["id"])
                else:
                    merge_series(item_id, existing["id"])
                if tmdb_id:
                    record_manual_library_match(content_type, existing["id"], tmdb_id=tmdb_id, name=final_name, year=final_year)
                return {"merged_into": existing["id"]}

            fields = {"poster_url": poster_url, "name": final_name, "year": final_year}
            if tmdb_id:
                fields["tmdb_id"] = tmdb_id
            sets = ", ".join(f"{k}=?" for k in fields)
            conn.execute(f"UPDATE {table} SET {sets}, updated_at=? WHERE id=?", (*fields.values(), _now(), item_id))
            _commit_with_retry(conn)
            conn.close()
            if tmdb_id:
                record_manual_library_match(content_type, item_id, tmdb_id=tmdb_id, name=final_name, year=final_year)
            return {"resolved_id": item_id}
        finally:
            conn.close()


def backfill_tmdb_id_if_missing(content_type: str, item_id: int, tmdb_id: str) -> None:
    """Real bug found live 2026-07-31: apply_tmdb_title_movie/series calls
    rename_item with TMDB's own title, which can trigger rename_item's
    merge-on-collision (an existing row already has that exact name+year) --
    merge_movie/merge_series move sources/episodes/categories but never
    touch tmdb_id, so the confirmed match just fetched from TMDB was
    silently lost on the surviving row. Only backfills when the survivor
    has no tmdb_id of its own -- never overwrites an existing (possibly
    different) confirmed match."""
    table = "movies" if content_type == "movie" else "series"
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(f"UPDATE {table} SET tmdb_id=? WHERE id=? AND tmdb_id IS NULL", (tmdb_id, item_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()


def clear_tmdb_id(content_type: str, item_id: int) -> dict:
    """Manual escape hatch (GH issue #6): a wrong tmdb_id -- however it got
    attached -- has no UI-visible undo today. Clearing it breaks the bad
    match (name/year/sources/poster untouched) so the item falls back to
    being unmatched instead of confirmed-wrong, and can pick up a correct
    id on the next enrichment pass or TMDB List sync. Does NOT touch
    anything a merge already did -- if the item was already merged into
    another row (see merge_movie/merge_series), the pre-merge row is gone
    and this can't bring it back; that needs a backup restore."""
    with _WRITE_LOCK:
        table = "movies" if content_type == "movie" else "series"
        conn = _connect()
        try:
            row = conn.execute(f"SELECT id, name, tmdb_id FROM {table} WHERE id=?", (item_id,)).fetchone()
            if not row:
                conn.close()
                raise ValueError(f"{content_type} {item_id} not found")
            conn.execute(f"UPDATE {table} SET tmdb_id=NULL, updated_at=? WHERE id=?", (_now(), item_id))
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()
    clear_tmdb_lookup_failure(content_type, item_id)
    record_manual_library_match(content_type, item_id, tmdb_id=None)
    logger.info("[clear_tmdb_id] %s id=%s (%r) tmdb_id %s -> NULL", content_type, item_id, row["name"], row["tmdb_id"])
    return {"cleared_id": item_id}


def set_tmdb_id(content_type: str, item_id: int, tmdb_id: int, *, manual: bool = True) -> dict:
    """Manual counterpart to clear_tmdb_id -- lets a reviewer directly
    correct a wrong (or missing) tmdb_id when they already know the right
    one, right from the item's own detail view, instead of only being able
    to clear it and hope a later enrichment/List Sync pass happens to find
    the right match on its own. Same merge-on-collision safety as
    rename_item: if another item already carries this exact tmdb_id, merge
    into it rather than leaving two rows claiming the same real title.
    manual=False (auto-match) skips the manual Library-match record."""
    with _WRITE_LOCK:
        table = "movies" if content_type == "movie" else "series"
        conn = _connect()
        try:
            row = conn.execute(f"SELECT id, name, tmdb_id FROM {table} WHERE id=?", (item_id,)).fetchone()
            if not row:
                conn.close()
                raise ValueError(f"{content_type} {item_id} not found")
            existing = conn.execute(
                f"SELECT id FROM {table} WHERE tmdb_id=? AND id != ?", (tmdb_id, item_id),
            ).fetchone()
            conn.close()

            if existing:
                if content_type == "movie":
                    merge_movie(item_id, existing["id"])
                else:
                    merge_series(item_id, existing["id"])
                clear_tmdb_lookup_failure(content_type, item_id)
                _settle_auto_match(content_type, item_id)
                if manual:
                    record_manual_library_match(content_type, existing["id"], tmdb_id=str(tmdb_id))
                return {"merged_into": existing["id"]}

            conn = _connect()
            try:
                conn.execute(f"UPDATE {table} SET tmdb_id=?, updated_at=? WHERE id=?", (tmdb_id, _now(), item_id))
                _commit_with_retry(conn)
                conn.close()
            finally:
                conn.close()
        finally:
            conn.close()
    clear_tmdb_lookup_failure(content_type, item_id)
    _settle_auto_match(content_type, item_id)
    if manual:
        record_manual_library_match(content_type, item_id, tmdb_id=str(tmdb_id))
    logger.info("[set_tmdb_id] %s id=%s (%r) tmdb_id %s -> %s", content_type, item_id, row["name"], row["tmdb_id"], tmdb_id)
    return {"resolved_id": item_id}


def update_episode(episode_id: int, name: str | None = None, season_number: int | None = None, episode_number: int | None = None) -> dict:
    """Manual correction for a wrong episode name/season/episode number --
    provider-supplied episode metadata is often wrong (off-by-one numbering,
    a placeholder/garbage name) with no existing way to fix it short of
    deleting and re-fetching the whole series. Only touches the fields
    actually passed (None = leave as-is), same convention as rename_item's
    caller-provides-final-values contract."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            row = conn.execute("SELECT id FROM episodes WHERE id=?", (episode_id,)).fetchone()
            if not row:
                conn.close()
                raise ValueError(f"episode {episode_id} not found")
            sets, vals = [], []
            if name is not None:
                name = name.strip()
                if not name:
                    conn.close()
                    raise ValueError("name cannot be blank")
                sets.append("name=?")
                vals.append(name)
                sets.append("name_locked=1")  # a manual name survives provider re-syncs
            if season_number is not None:
                sets.append("season_number=?")
                vals.append(season_number)
            if episode_number is not None:
                sets.append("episode_number=?")
                vals.append(episode_number)
            if sets:
                sets.append("updated_at=?")
                vals.append(_now())
                vals.append(episode_id)
                conn.execute(f"UPDATE episodes SET {', '.join(sets)} WHERE id=?", vals)
                _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()
    return {"id": episode_id}


_EMBEDDED_EPISODE_CODE = re.compile(r"(?<![a-z0-9])s\d{1,3}\s*e\d{1,3}(?![a-z0-9])", re.IGNORECASE)
_PLACEHOLDER_EPISODE_NAME = re.compile(r"^\s*((episode|ep\.?)\s*\d+|s\d+\s*e\d+|\d+x\d+|\d+)\s*$", re.IGNORECASE)


def _is_placeholder_episode_name(name: str | None, series_name: str | None) -> bool:
    """A blank/auto-generated episode name ("Episode 5", "S01E05", "1x05", a
    bare number, or the series' own name) -- the only names the fill-gaps mode
    of apply_tmdb_episode_titles is willing to replace."""
    n = (name or "").strip()
    if not n:
        return True
    if series_name and n.lower() == series_name.strip().lower():
        return True
    # A provider-formatted name that embeds the SxxExx code ("Show (2008) -
    # S01E01 - Pilot") is catalog noise, not a real title.
    return bool(_PLACEHOLDER_EPISODE_NAME.match(n) or _EMBEDDED_EPISODE_CODE.search(n))


def apply_tmdb_episode_titles(series_id: int, names: dict[tuple[int, int], str], mode: str = "fill", dry_run: bool = False) -> dict:
    """Sets a series' episode names from TMDB's (season, episode) -> name map.

    mode="fill": only blank/placeholder names are replaced, and a name locked by
    a manual edit or an earlier apply is left alone. mode="replace": every
    matched episode takes TMDB's name. Renamed episodes are locked so a provider
    re-sync does not revert them. Episodes TMDB has no entry for are counted as
    `unmatched` and never touched. dry_run reports the counts without writing."""
    if mode not in ("fill", "replace"):
        raise ValueError("mode must be 'fill' or 'replace'")
    with _WRITE_LOCK:
        conn = _connect()
        try:
            series = conn.execute("SELECT name FROM series WHERE id=?", (series_id,)).fetchone()
            if not series:
                raise ValueError(f"series {series_id} not found")
            rows = conn.execute(
                "SELECT id, season_number, episode_number, name, name_locked FROM episodes WHERE series_id=?", (series_id,)
            ).fetchall()
            checked = renamed = no_change = unmatched = skipped = 0
            examples: list[str] = []
            for r in rows:
                checked += 1
                new = (names.get((r["season_number"], r["episode_number"])) or "").strip()
                if not new:
                    unmatched += 1
                    continue
                if new == r["name"]:
                    no_change += 1
                    continue
                if mode == "fill" and (r["name_locked"] or not _is_placeholder_episode_name(r["name"], series["name"])):
                    skipped += 1
                    continue
                renamed += 1
                if len(examples) < 5:
                    examples.append(f"S{r['season_number']:02d}E{r['episode_number']:02d}: {r['name']} -> {new}")
                if not dry_run:
                    conn.execute("UPDATE episodes SET name=?, name_locked=1, updated_at=? WHERE id=?", (new, _now(), r["id"]))
            if not dry_run and renamed:
                _commit_with_retry(conn)
            return {"checked": checked, "renamed": renamed, "no_change": no_change, "skipped_existing": skipped,
                    "unmatched": unmatched, "examples": examples, "dry_run": dry_run, "mode": mode}
        finally:
            conn.close()


def list_genre_counts(min_items: int = 1) -> dict[str, list[dict]]:
    """Distinct genres across the active (non-archived) pool with how many movies /
    series carry each. Providers write several genres into one string, separated by
    commas, slashes or pipes ("Action, Comedy", "Comedia / Drama"). Genres on fewer
    than `min_items` titles are left out."""
    import html
    import re
    conn = _connect()
    try:
        out: dict[str, list[dict]] = {}
        for key, table in (("movie", "movies"), ("series", "series")):
            counts: dict[str, int] = {}
            display: dict[str, str] = {}
            for r in conn.execute(f"SELECT genre FROM {table} WHERE review_excluded=0 AND genre IS NOT NULL AND genre != ''"):
                for g in {x.strip() for x in re.split(r"[,/|]", html.unescape(r["genre"])) if x.strip()}:
                    low = g.lower()
                    counts[low] = counts.get(low, 0) + 1
                    display.setdefault(low, g)
            out[key] = sorted(({"genre": display[k], "count": n} for k, n in counts.items() if n >= min_items), key=lambda x: (-x["count"], x["genre"]))
        return out
    finally:
        conn.close()


def create_genre_categories(genres: list[str], content_types: list[str], min_items: int = 1) -> dict:
    """One smart category per (content type, genre), named after the genre, with a
    'genre contains <genre>' rule. A category that already has that name is left
    alone and reported as skipped; genres with fewer than `min_items` titles are
    not created. Returns {"created": [{id, name, content_type}], "skipped": [...]}."""
    import json
    counts = list_genre_counts()
    created: list[dict] = []
    skipped: list[dict] = []
    for ctype in content_types:
        have = {g["genre"].lower(): g["count"] for g in counts.get(ctype, [])}
        existing = {c["name"].lower() for c in list_categories(ctype)}
        for genre in genres:
            name = genre.strip()
            if not name or have.get(name.lower(), 0) < min_items:
                skipped.append({"name": name, "content_type": ctype, "reason": "no titles with this genre"})
            elif name.lower() in existing:
                skipped.append({"name": name, "content_type": ctype, "reason": "a category with this name already exists"})
            else:
                rule = json.dumps({"match": "all", "conditions": [{"field": "genre", "op": "contains", "value": name}]})
                cid = upsert_category(name, ctype, True, 0, rule)
                existing.add(name.lower())
                created.append({"id": cid, "name": name, "content_type": ctype})
    return {"created": created, "skipped": skipped}


def mark_series_auto_episode_titles(series_ids: list[int]) -> None:
    """Opt these series in to automatic TMDB episode titles (the user applied them)."""
    if not series_ids:
        return
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.executemany(
                "UPDATE series SET auto_episode_titles=1, episode_titles_checked_at=NULL WHERE id=?", [(i,) for i in series_ids])
            _commit_with_retry(conn)
        finally:
            conn.close()


def mark_series_episode_titles_checked(series_id: int, when: float) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE series SET episode_titles_checked_at=? WHERE id=?", (when, series_id))
            _commit_with_retry(conn)
        finally:
            conn.close()


def list_series_due_for_auto_episode_titles(applied_only: bool, checked_before: float, limit: int) -> list[dict]:
    """Series with a TMDB id that have at least one unlocked placeholder-named
    episode and were not checked since `checked_before`. Placeholder detection is
    the same rule the manual fill uses, so a series is only sent to TMDB when a
    fill could actually change something."""
    conn = _connect()
    try:
        flag = "AND s.auto_episode_titles=1" if applied_only else ""
        rows = conn.execute(
            f"""SELECT s.id, s.name, s.tmdb_id, e.name AS ep_name FROM series s
                JOIN episodes e ON e.series_id = s.id AND e.name_locked = 0
                WHERE s.tmdb_id IS NOT NULL AND s.review_excluded = 0 {flag}
                  AND (s.episode_titles_checked_at IS NULL OR s.episode_titles_checked_at < ?)
                ORDER BY COALESCE(s.episode_titles_checked_at, 0), s.id""",
            (checked_before,),
        ).fetchall()
        out: dict[int, dict] = {}
        for r in rows:
            if r["id"] in out:
                continue
            if _is_placeholder_episode_name(r["ep_name"], r["name"]):
                out[r["id"]] = {"id": r["id"], "name": r["name"], "tmdb_id": r["tmdb_id"]}
                if len(out) >= limit:
                    break
        return list(out.values())
    finally:
        conn.close()


# Lets the automatic pass skip TMDB once local names filled everything.
def series_has_placeholder_episodes(series_id: int) -> bool:
    """True while the series still has an unlocked placeholder-named episode."""
    conn = _connect()
    try:
        series = conn.execute("SELECT name FROM series WHERE id=?", (series_id,)).fetchone()
        if not series:
            return False
        rows = conn.execute("SELECT name FROM episodes WHERE series_id=? AND name_locked=0", (series_id,)).fetchall()
        return any(_is_placeholder_episode_name(r["name"], series["name"]) for r in rows)
    finally:
        conn.close()


def _tmdb_ids_conflict(a, b) -> bool:
    """True when both ids are set and differ -- i.e. provably different titles."""
    return bool(a) and bool(b) and str(a) != str(b)


def rename_item(content_type: str, item_id: int, name: str, year: int | None) -> dict:
    """Manually corrects a movie/series' own name/year -- the general
    escape hatch for whatever a provider's own catalog data got wrong (most
    commonly a blank/garbled title with no other tooling to fix it). Same
    merge-on-collision safety as resolve_missing_artwork/resolve_year_review:
    if the corrected name+year now matches an existing pool entry exactly,
    merge into it rather than leaving two rows with the same identity."""
    with _WRITE_LOCK:
        table = "movies" if content_type == "movie" else "series"
        name = name.strip()
        if not name:
            raise ValueError("name is required")

        conn = _connect()
        try:
            row = conn.execute(f"SELECT * FROM {table} WHERE id=?", (item_id,)).fetchone()
            if not row:
                conn.close()
                raise ValueError(f"{content_type} {item_id} not found")

            existing = None
            if (name, year) != (row["name"], row["year"]):
                existing = conn.execute(
                    f"SELECT id, tmdb_id FROM {table} WHERE name=? AND year IS ? AND id != ? "
                    f"ORDER BY (tmdb_id IS NOT NULL AND tmdb_id != ?) ASC, id ASC",
                    (name, year, item_id, row["tmdb_id"] or ""),
                ).fetchone()
                # Two rows with confirmed, DIFFERENT tmdb_ids are different
                # films that merely share a title+year (e.g. remakes in
                # different categories) -- never fold one into the other.
                if existing and _tmdb_ids_conflict(row["tmdb_id"], existing["tmdb_id"]):
                    existing = None
            conn.close()

            if existing:
                if content_type == "movie":
                    merge_movie(item_id, existing["id"])
                else:
                    merge_series(item_id, existing["id"])
                return {"merged_into": existing["id"]}

            conn = _connect()
            try:
                conn.execute(
                    f"UPDATE {table} SET name=?, year=?, needs_year_review=0, updated_at=? WHERE id=?",
                    (name, year, _now(), item_id),
                )
                _commit_with_retry(conn)
                conn.close()
                return {"renamed_id": item_id}
            finally:
                conn.close()
        finally:
            conn.close()


# ── Content-mismatch flagging ────────────────────────────────────────────────
# "This isn't actually what its label says" -- distinct from needs_year_review
# (ambiguous year) and review_excluded (language/category exclusion), reported
# by a human at whichever granularity they actually noticed it: the whole
# movie/series, one episode, or one specific provider's copy (a source can be
# wrong even when every other source of the same movie/episode is correct).
_FLAG_MISMATCH_TABLES = {
    "movie": "movies", "series": "series", "episode": "episodes",
    "movie_source": "movie_sources", "episode_source": "episode_sources",
}
# Only these three tables have their own updated_at column to stamp.
_FLAG_MISMATCH_HAS_UPDATED_AT = {"movies", "series", "episodes"}


def flag_content_mismatch(level: str, item_id: int, reason: str) -> dict:
    table = _FLAG_MISMATCH_TABLES.get(level)
    if table is None:
        raise ValueError(f"unknown level {level!r}")
    reason = reason.strip()[:500]
    with _WRITE_LOCK:
        conn = _connect()
        try:
            row = conn.execute(f"SELECT id FROM {table} WHERE id=?", (item_id,)).fetchone()
            if not row:
                conn.close()
                raise ValueError(f"{level} #{item_id} not found")
            extra = ", updated_at=?" if table in _FLAG_MISMATCH_HAS_UPDATED_AT else ""
            params = [1, reason, _now()] + ([_now()] if extra else []) + [item_id]
            conn.execute(f"UPDATE {table} SET flagged_mismatch=?, flagged_reason=?, flagged_at=?{extra} WHERE id=?", params)
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()
    return {"ok": True}


def resolve_content_mismatch(level: str, item_id: int) -> dict:
    table = _FLAG_MISMATCH_TABLES.get(level)
    if table is None:
        raise ValueError(f"unknown level {level!r}")
    with _WRITE_LOCK:
        conn = _connect()
        try:
            row = conn.execute(f"SELECT id FROM {table} WHERE id=?", (item_id,)).fetchone()
            if not row:
                conn.close()
                raise ValueError(f"{level} #{item_id} not found")
            extra = ", updated_at=?" if table in _FLAG_MISMATCH_HAS_UPDATED_AT else ""
            params = [0, None, None] + ([_now()] if extra else []) + [item_id]
            conn.execute(f"UPDATE {table} SET flagged_mismatch=?, flagged_reason=?, flagged_at=?{extra} WHERE id=?", params)
            _commit_with_retry(conn)
            conn.close()
        finally:
            conn.close()
    return {"ok": True}


def list_flagged_content() -> list[dict]:
    """One row per flagged item across all 5 granularities, newest first.
    `context` carries whatever the frontend needs to open the right detail
    view (a movie/series id, since episode/source rows aren't independently
    viewable -- they only ever open inside their parent series' modal)."""
    conn = _connect()
    try:
        out: list[dict] = []

        for r in conn.execute("SELECT id, name, flagged_reason, flagged_at FROM movies WHERE flagged_mismatch=1").fetchall():
            out.append({"level": "movie", "id": r["id"], "title": r["name"], "reason": r["flagged_reason"],
                        "flagged_at": r["flagged_at"], "context": {"movie_id": r["id"]}})

        for r in conn.execute("SELECT id, name, flagged_reason, flagged_at FROM series WHERE flagged_mismatch=1").fetchall():
            out.append({"level": "series", "id": r["id"], "title": r["name"], "reason": r["flagged_reason"],
                        "flagged_at": r["flagged_at"], "context": {"series_id": r["id"]}})

        for r in conn.execute("""
        SELECT e.id, e.season_number, e.episode_number, e.name, e.flagged_reason, e.flagged_at,
               s.id AS series_id, s.name AS series_name
        FROM episodes e JOIN series s ON s.id = e.series_id
        WHERE e.flagged_mismatch=1
    """).fetchall():
            out.append({
                "level": "episode", "id": r["id"],
                "title": f"{r['series_name']} S{r['season_number']}E{r['episode_number']} — {r['name'] or '(untitled)'}",
                "reason": r["flagged_reason"], "flagged_at": r["flagged_at"], "context": {"series_id": r["series_id"]},
            })

        for r in conn.execute("""
        SELECT ms.id, ms.movie_id, ms.flagged_reason, ms.flagged_at, m.name AS movie_name, p.name AS provider_name
        FROM movie_sources ms JOIN movies m ON m.id = ms.movie_id JOIN providers p ON p.id = ms.provider_id
        WHERE ms.flagged_mismatch=1
    """).fetchall():
            out.append({
                "level": "movie_source", "id": r["id"], "title": f"{r['movie_name']} — {r['provider_name']}'s copy",
                "reason": r["flagged_reason"], "flagged_at": r["flagged_at"], "context": {"movie_id": r["movie_id"]},
            })

        for r in conn.execute("""
        SELECT es.id, es.flagged_reason, es.flagged_at, e.season_number, e.episode_number,
               s.id AS series_id, s.name AS series_name, p.name AS provider_name
        FROM episode_sources es
        JOIN episodes e ON e.id = es.episode_id
        JOIN series s ON s.id = e.series_id
        JOIN providers p ON p.id = es.provider_id
        WHERE es.flagged_mismatch=1
    """).fetchall():
            out.append({
                "level": "episode_source", "id": r["id"],
                "title": f"{r['series_name']} S{r['season_number']}E{r['episode_number']} — {r['provider_name']}'s copy",
                "reason": r["flagged_reason"], "flagged_at": r["flagged_at"], "context": {"series_id": r["series_id"]},
            })

        conn.close()
        out.sort(key=lambda r: r["flagged_at"] or "", reverse=True)
        return out
    finally:
        conn.close()


# ── Smart categories ─────────────────────────────────────────────────────────
# rule_json shape: {"match": "all"|"any", "conditions": [{"field", "op", "value"}, ...]}
# field: name | genre | year | country | director (movies/series share these)
# op: contains | equals | starts_with | gte | lte

_SMART_CATEGORY_FIELDS = {"name", "genre", "year", "country", "language", "director", "is_adult", "provider_category", "content_rating"}
# "language" isn't a real column — providers report spoken language(s) in what
# we store as "country" (e.g. "English, Español"), so it's an alias onto that
# same data rather than a separate field. Named clearly for the UI since
# "country" reads as country-of-origin, not language.
# "provider_category" isn't a movies/series column either -- it's the
# provider's own category name(s), captured per-SOURCE at import time
# (movie_sources/episode_sources.provider_category_name), since a title can
# have sources from more than one provider with different category names.
# evaluate_smart_category's query below aggregates every distinct value seen
# across an item's own sources into one comma-joined string before rule
# matching, so "contains" works naturally against it like any other field.
_FIELD_ALIASES = {"language": "country"}


def _to_num(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _condition_matches(row: dict, cond: dict) -> bool:
    # a nested group ({"match", "conditions"}) lets one rule mix fields, e.g. genre in (A, B) AND provider_category X
    if isinstance(cond.get("conditions"), list):
        checks = (_condition_matches(row, c) for c in cond["conditions"])
        return bool(cond["conditions"]) and (all(checks) if cond.get("match", "all") == "all" else any(checks))
    field = cond.get("field")
    op    = cond.get("op")
    value = cond.get("value")
    if field not in _SMART_CATEGORY_FIELDS:
        return False
    actual = row.get(_FIELD_ALIASES.get(field, field))
    if field == "genre" and isinstance(actual, str) and "&" in actual:
        import html
        actual = html.unescape(actual)  # some providers store "Action &amp; Adventure"

    if op == "contains":
        return str(value or "").strip().lower() in str(actual or "").lower()
    if op == "starts_with":
        return str(actual or "").lower().startswith(str(value or "").strip().lower())
    if op == "equals":
        return str(actual if actual is not None else "").strip().lower() == str(value or "").strip().lower()
    if op in ("gte", "lte"):
        a, v = _to_num(actual), _to_num(value)
        if a is None or v is None:
            return False
        return a >= v if op == "gte" else a <= v
    return False


def _rule_matches(row: dict, rule: dict) -> bool:
    # match_all: true is a distinct opt-in mode (used by the built-in "All
    # Movies"/"All TV Shows" catch-all categories) -- deliberately separate
    # from conditions=[] below, which stays "matches nothing" so a
    # user-created smart category with no conditions configured yet doesn't
    # silently swallow the whole pool.
    if rule.get("match_all"):
        if rule.get("exclude_adult") and row.get("is_adult"):
            return False
        return True
    conditions = rule.get("conditions") or []
    if not conditions:
        return False
    checks = (_condition_matches(row, c) for c in conditions)
    return all(checks) if rule.get("match", "all") == "all" else any(checks)


def list_catchall_category_ids() -> list[int]:
    """The match_all smart categories from _seed_default_categories (and any
    a user has since built the same way) -- narrowly scoped to just these
    two, used ONLY by the first-run "include 18+?" prompt check
    (get_default_categories_prompt), which is specifically about the
    built-in catch-alls, not smart categories in general. For the periodic
    re-evaluation sweep, see list_smart_category_ids_with_rules below --
    broadened 2026-07-29 to cover every smart category, not just these two."""
    import json
    conn = _connect()
    try:
        rows = conn.execute("SELECT id, rule_json FROM categories WHERE is_smart=1 AND rule_json IS NOT NULL").fetchall()
        conn.close()
        ids = []
        for r in rows:
            try:
                if json.loads(r["rule_json"]).get("match_all"):
                    ids.append(r["id"])
            except (ValueError, TypeError):
                continue
        return ids
    finally:
        conn.close()


def list_smart_category_ids_with_rules() -> list[int]:
    """Every smart category with a rule configured -- what the general
    re-evaluation sweep (vod_importer.resweep_smart_categories) keeps
    current, tied to the same triggers as a provider's own catalog refresh
    (see main.py's _vod_catalog_refresher due-check) rather than requiring
    each category to opt into its own explicit schedule. Broadened
    2026-07-29 from the original catch-all-only sweep, per user direction:
    rule-based evaluation is free (no external API call) and purely
    additive (evaluate_smart_category never un-places an existing match),
    so keeping every smart category fresh by default has no real downside
    the way scheduling AI-assisted evaluation by default would. A category
    with its own explicit schedule_interval_seconds (see
    categories_due_for_scheduled_evaluation) still gets that on top, for a
    faster/slower cadence than whatever a provider's own refresh triggers."""
    conn = _connect()
    try:
        rows = conn.execute("SELECT id FROM categories WHERE is_smart=1 AND rule_json IS NOT NULL").fetchall()
        conn.close()
        return [r["id"] for r in rows]
    finally:
        conn.close()


def set_catchall_include_adult(include_adult: bool) -> list[dict]:
    """Answers the first-run "include 18+ in the built-in All Movies/All TV
    Shows categories?" prompt -- flips exclude_adult on every match_all
    category (there are exactly two, seeded together) and re-evaluates them
    immediately so the change is visible right away instead of waiting for
    the next periodic refresh cycle."""
    with _WRITE_LOCK:
        import json
        conn = _connect()
        try:
            rows = conn.execute("SELECT id, rule_json FROM categories WHERE is_smart=1 AND rule_json IS NOT NULL").fetchall()
            results = []
            for r in rows:
                try:
                    rule = json.loads(r["rule_json"])
                except (ValueError, TypeError):
                    continue
                if not rule.get("match_all"):
                    continue
                rule["exclude_adult"] = not include_adult
                conn.execute("UPDATE categories SET rule_json=? WHERE id=?", (json.dumps(rule), r["id"]))
                results.append(r["id"])
            _commit_with_retry(conn)
            conn.close()
            return [evaluate_smart_category(cid) for cid in results]
        finally:
            conn.close()


def evaluate_smart_category(category_id: int, ids: set[int] | None = None, prune: bool = False) -> dict:
    """Evaluate a smart category's rule_json against the whole pool (movies or
    series, per the category's content_type) and auto-place every match.
    Never un-places existing matches — same additive semantics as manual
    placement. Returns counts for the caller to surface in the UI.

    Excludes review_excluded=1 rows from the candidate pool entirely --
    without this, an archived item (see _should_auto_archive) still gets
    auto-placed into any smart category whose rule it happens to match,
    including the match_all catch-all categories, which defeats the whole
    point of archiving it: "archived" only means "hidden from VOD Manager's
    own review queues" at the row level (see bulk_set_review_excluded), it
    was never wired into category placement/export visibility on its own --
    this filter is what actually makes an archived item invisible to
    Dispatcharr, since visibility is governed by placement, not the flag.

    ids: optional scoping to just this set of movie/series ids instead of
    the whole table (see resweep_smart_categories' matching parameter) --
    None (every caller today) means the full-pool scan, unchanged. An empty
    (but not None) set means nothing to evaluate; skip the query entirely.

    prune: after a rule is EDITED, also take out the placements that no longer
    match it (a plain evaluate only ever adds). Full-pool scans only, and it
    leaves category_exclusions alone, since this is the rule changing, not a
    person removing a title on purpose."""
    category = get_category(category_id)
    if not category:
        raise ValueError(f"category {category_id} not found")
    if not category["is_smart"]:
        raise ValueError(f"category {category_id} is not a smart category")
    if not category["rule_json"]:
        raise ValueError(f"category {category_id} has no rule_json configured")

    import json
    rule = json.loads(category["rule_json"])

    if ids is not None and not ids:
        rows: list[dict] = []
    else:
        conn = _connect()
        try:
            id_list = list(ids) if ids is not None else None
            if category["content_type"] == "movie":
                if id_list is None:
                    rows = [dict(r) for r in conn.execute("""
                    SELECT m.*, (
                        SELECT GROUP_CONCAT(DISTINCT ms.provider_category_name) FROM movie_sources ms
                        WHERE ms.movie_id = m.id AND ms.provider_category_name IS NOT NULL
                    ) AS provider_category
                    FROM movies m WHERE m.review_excluded=0
                """).fetchall()]
                else:
                    rows = []
                    for chunk in _chunked(id_list):
                        placeholders = ",".join("?" for _ in chunk)
                        rows.extend(dict(r) for r in conn.execute(f"""
                        SELECT m.*, (
                            SELECT GROUP_CONCAT(DISTINCT ms.provider_category_name) FROM movie_sources ms
                            WHERE ms.movie_id = m.id AND ms.provider_category_name IS NOT NULL
                        ) AS provider_category
                        FROM movies m WHERE m.review_excluded=0 AND m.id IN ({placeholders})
                    """, chunk).fetchall())
            else:
                if id_list is None:
                    rows = [dict(r) for r in conn.execute("""
                    SELECT s.*, (
                        SELECT GROUP_CONCAT(DISTINCT es.provider_category_name) FROM episode_sources es
                        JOIN episodes e ON e.id = es.episode_id
                        WHERE e.series_id = s.id AND es.provider_category_name IS NOT NULL
                    ) AS provider_category
                    FROM series s WHERE s.review_excluded=0
                """).fetchall()]
                else:
                    rows = []
                    for chunk in _chunked(id_list):
                        placeholders = ",".join("?" for _ in chunk)
                        rows.extend(dict(r) for r in conn.execute(f"""
                        SELECT s.*, (
                            SELECT GROUP_CONCAT(DISTINCT es.provider_category_name) FROM episode_sources es
                            JOIN episodes e ON e.id = es.episode_id
                            WHERE e.series_id = s.id AND es.provider_category_name IS NOT NULL
                        ) AS provider_category
                        FROM series s WHERE s.review_excluded=0 AND s.id IN ({placeholders})
                    """, chunk).fetchall())
            conn.close()
        finally:
            conn.close()

    matched_ids = [row["id"] for row in rows if _rule_matches(row, rule)]
    if category["content_type"] == "movie":
        newly_placed = bulk_place_movies_in_category(matched_ids, category_id, respect_exclusions=True)
    else:
        newly_placed = bulk_place_series_in_category(matched_ids, category_id, respect_exclusions=True)
    result = {"evaluated": len(rows), "matched": len(matched_ids), "newly_placed": newly_placed}
    if prune and ids is None:
        result["pruned"] = _prune_category_placements(category_id, category["content_type"], set(matched_ids))
    mark_category_evaluated(category_id)
    return result


def _prune_category_placements(category_id: int, content_type: str, keep_ids: set[int]) -> int:
    table, col = ("movie_category_placements", "movie_id") if content_type == "movie" else ("series_category_placements", "series_id")
    with _WRITE_LOCK:
        conn = _connect()
        try:
            placed = [r[col] for r in conn.execute(f"SELECT {col} FROM {table} WHERE category_id=?", (category_id,)).fetchall()]
            stale = [i for i in placed if i not in keep_ids]
            for chunk in _chunked(stale):
                conn.execute(f"DELETE FROM {table} WHERE category_id=? AND {col} IN ({','.join('?' for _ in chunk)})", (category_id, *chunk))
            _commit_with_retry(conn)
            return len(stale)
        finally:
            conn.close()


RULE_OPS = ("contains", "equals", "starts_with", "gte", "lte")


def validate_rule_json(rule_json: str) -> dict:
    """Parses and checks a smart-category rule the way _rule_matches reads it, so a bad edit is
    refused up front instead of saving a rule that silently matches nothing. Raises ValueError."""
    import json
    try:
        rule = json.loads(rule_json)
    except (TypeError, ValueError):
        raise ValueError("The rule is not valid JSON.")
    if not isinstance(rule, dict) or rule.get("match_all"):
        raise ValueError("Only a rule made of conditions can be saved here.")
    conditions = rule.get("conditions")
    if not isinstance(conditions, list) or not conditions:
        raise ValueError("Add at least one condition.")
    if rule.get("match", "all") not in ("all", "any"):
        raise ValueError("match must be 'all' or 'any'.")
    for c in conditions:
        if isinstance(c, dict) and "conditions" in c:
            # one level of grouping only: a group holds plain conditions
            if c.get("match", "all") not in ("all", "any"):
                raise ValueError("match must be 'all' or 'any'.")
            if not isinstance(c["conditions"], list) or not c["conditions"]:
                raise ValueError("Add at least one condition.")
            for g in c["conditions"]:
                _validate_rule_condition(g)
        else:
            _validate_rule_condition(c)
    return rule


def _validate_rule_condition(c) -> None:
    if not isinstance(c, dict) or c.get("field") not in _SMART_CATEGORY_FIELDS:
        raise ValueError("Unknown rule field.")
    if c.get("op") not in RULE_OPS:
        raise ValueError("Unknown rule operator.")
    if not str(c.get("value") if c.get("value") is not None else "").strip():
        raise ValueError("Every condition needs a value.")


def set_category_rule(category_id: int, rule_json: str) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE categories SET rule_json=? WHERE id=? AND is_smart=1", (rule_json, category_id))
            _commit_with_retry(conn)
        finally:
            conn.close()


def get_ai_candidate_rows(
    content_type: str, prefilter_rule_json: str | None, limit: int, search: str | None = None,
) -> tuple[list[dict], int]:
    """Bounded candidate pool for AI Evaluate (see ai_assist.py's
    evaluate_candidates_for_category) -- real per-item API cost means this
    can never run over the raw pool. Reuses the exact same rule_json
    pre-filter mechanism as rule-based smart categories (see
    evaluate_smart_category above) to narrow the field before applying the
    cap.

    Real bug found live 2026-09-06: with neither prefilter_rule_json nor
    search given (the common case -- nothing in the caller ever actually
    supplied either), this fell back to "the first `limit` rows by id" --
    an arbitrary, content-irrelevant slice of the whole catalog. The AI then
    dutifully picked its "best fits" from that meaningless sample, producing
    exactly the garbage results you'd expect ("kids halloween movies"
    matching unrelated titles). Now raises a clear error instead of
    silently evaluating nonsense when there's no way to build a meaningful
    candidate set at all. Also excludes review_excluded=1 rows, matching
    evaluate_smart_category's identical guard -- an archived item should
    never surface as an AI-evaluate match any more than it auto-places via
    a rule.

    Returns (candidates, total_before_cap) so the caller can tell the user
    how much was left out, rather than silently truncating."""
    import json
    if not prefilter_rule_json and not search:
        raise ValueError(
            "This category has no usable rule and no search term was given, so there's no way to build a "
            "relevant set of candidates -- the AI can only judge titles it's shown, it can't search your "
            "whole catalog. Save a rule first (e.g. via \"Suggest rule\"), or narrow by a name keyword."
        )

    conn = _connect()
    try:
        if content_type == "movie":
            rows = [dict(r) for r in conn.execute("SELECT * FROM movies WHERE review_excluded=0").fetchall()]
        else:
            rows = [dict(r) for r in conn.execute("SELECT * FROM series WHERE review_excluded=0").fetchall()]
        conn.close()

        if prefilter_rule_json:
            rule = json.loads(prefilter_rule_json)
            rows = [r for r in rows if _rule_matches(r, rule)]
        if search:
            needle = search.strip().lower()
            rows = [r for r in rows if needle in (r.get("name") or "").lower()]

        return rows[:limit], len(rows)
    finally:
        conn.close()


# ── Watch session history (per-person VOD viewing, from Dispatcharr's live
# connection stats) ──────────────────────────────────────────────────────
# See the watch_sessions table comment for why this exists and what
# client_id means here; dispatcharr_dvr_importer.poll_watch_sessions is the
# only caller.

def upsert_watch_session(
    dispatcharr_connection_id: int, client_id: str,
    dispatcharr_user_id: int | None, dispatcharr_username: str | None,
    content_type: str | None, content_name: str | None, content_uuid: str | None,
    client_ip: str | None, bytes_sent: int, position_seconds: float | None,
) -> None:
    """One poll's worth of a live VOD watch session. Reopens (clears
    ended_at on) a session that was previously marked ended if Dispatcharr's
    own client_id somehow reappears -- in practice this shouldn't happen
    given its embedded timestamp, but a reconnect reusing the same id
    should still be treated as the same session rather than silently
    dropped or duplicated."""
    conn = _connect()
    try:
        now = _now()
        existing = conn.execute(
            "SELECT id FROM watch_sessions WHERE dispatcharr_connection_id=? AND client_id=?",
            (dispatcharr_connection_id, client_id),
        ).fetchone()
        if existing:
            conn.execute(
                """UPDATE watch_sessions SET last_seen_at=?, bytes_sent=?, position_seconds=?,
               dispatcharr_user_id=?, dispatcharr_username=?, ended_at=NULL WHERE id=?""",
                (now, bytes_sent, position_seconds, dispatcharr_user_id, dispatcharr_username, existing["id"]),
            )
        else:
            conn.execute(
                """INSERT INTO watch_sessions
               (dispatcharr_connection_id, client_id, dispatcharr_user_id, dispatcharr_username,
                content_type, content_name, content_uuid, client_ip, bytes_sent, position_seconds,
                started_at, last_seen_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (dispatcharr_connection_id, client_id, dispatcharr_user_id, dispatcharr_username,
                 content_type, content_name, content_uuid, client_ip, bytes_sent, position_seconds,
                 now, now),
            )
        _commit_with_retry(conn)
        conn.close()
    finally:
        conn.close()


def close_stale_watch_sessions(dispatcharr_connection_id: int, active_client_ids: list[str]) -> int:
    """Marks ended_at on any still-open session for this connection whose
    client_id wasn't in Dispatcharr's most recent /proxy/stats/ response --
    Dispatcharr only ever reports current state, so a session dropping out
    of that list is the only signal we get that it ended (no explicit
    'stopped' event to listen for)."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            now = _now()
            if active_client_ids:
                placeholders = ",".join("?" for _ in active_client_ids)
                cur = conn.execute(
                    f"""UPDATE watch_sessions SET ended_at=? WHERE dispatcharr_connection_id=? AND ended_at IS NULL
                    AND client_id NOT IN ({placeholders})""",
                    (now, dispatcharr_connection_id, *active_client_ids),
                )
            else:
                cur = conn.execute(
                    "UPDATE watch_sessions SET ended_at=? WHERE dispatcharr_connection_id=? AND ended_at IS NULL",
                    (now, dispatcharr_connection_id),
                )
            _commit_with_retry(conn)
            conn.close()
            return cur.rowcount
        finally:
            conn.close()


def list_watch_sessions(
    dispatcharr_user_id: int | None = None, active_only: bool = False, limit: int = 500,
) -> list[dict]:
    conn = _connect()
    try:
        query = "SELECT * FROM watch_sessions WHERE 1=1"
        params: list = []
        if dispatcharr_user_id is not None:
            query += " AND dispatcharr_user_id=?"
            params.append(dispatcharr_user_id)
        if active_only:
            query += " AND ended_at IS NULL"
        query += " ORDER BY started_at DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(query, params).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    finally:
        conn.close()


# ── Opt-in downloads (vod_downloader.py) ─────────────────────────────────────

def enqueue_download(kind: str, item_id: int, title: str, preset: str, source_id: int | None = None,
                     prefer_provider_id: int | None = None, audio_languages: str | None = None) -> int | None:
    """Queues one movie/episode. Returns the new job id, or None when the same
    item is already queued or running (so a double click never downloads twice)."""
    if kind not in ("movie", "episode"):
        raise ValueError("kind must be 'movie' or 'episode'")
    with _WRITE_LOCK:
        conn = _connect()
        try:
            if conn.execute("SELECT 1 FROM download_jobs WHERE kind=? AND item_id=? AND status IN ('queued','running')",
                            (kind, item_id)).fetchone():
                return None
            cur = conn.execute(
                "INSERT INTO download_jobs (kind, item_id, source_id, prefer_provider_id, title, preset, audio_languages, created_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (kind, item_id, source_id, prefer_provider_id, title, preset, audio_languages, _now()))
            _commit_with_retry(conn)
            return cur.lastrowid
        finally:
            conn.close()


def get_download_job(job_id: int) -> dict | None:
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM download_jobs WHERE id=?", (job_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def list_download_jobs(limit: int = 300) -> list[dict]:
    """Active work first (running, then queued in order), then the most recent finished."""
    conn = _connect()
    try:
        rows = conn.execute("""
            SELECT * FROM download_jobs
            ORDER BY CASE status WHEN 'running' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END,
                     CASE WHEN status IN ('running','queued') THEN id END ASC,
                     id DESC
            LIMIT ?""", (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def download_job_counts() -> dict:
    conn = _connect()
    try:
        return {r["status"]: r["c"] for r in conn.execute("SELECT status, COUNT(*) c FROM download_jobs GROUP BY status")}
    finally:
        conn.close()


def next_download_jobs(limit: int, now: float, exclude_ids: set[int] | None = None) -> list[dict]:
    exclude_ids = exclude_ids or set()
    conn = _connect()
    try:
        rows = conn.execute("SELECT * FROM download_jobs WHERE status='queued' AND next_try_at<=? ORDER BY id LIMIT ?",
                            (now, limit + len(exclude_ids))).fetchall()
        return [dict(r) for r in rows if r["id"] not in exclude_ids][:limit]
    finally:
        conn.close()


_DOWNLOAD_FIELDS = {"status", "note", "error", "bytes_done", "total_bytes", "progress", "provider_name",
                    "final_path", "final_size", "next_try_at", "started_at", "finished_at"}


_IMPORT_FIELDS = {"import_status", "import_stage", "import_note", "arr_id", "import_cmd_id", "import_cmd_at",
                  "import_seen_size", "import_seen_at", "import_since"}
_DOWNLOAD_FIELDS |= _IMPORT_FIELDS


def update_import(job_id: int, **fields) -> bool:
    """Updates only the library-handoff columns of a job."""
    bad = set(fields) - _IMPORT_FIELDS
    if bad:
        raise ValueError(f"not an import field: {sorted(bad)}")
    return update_download_job(job_id, **fields)


def mark_import_waiting(job_id: int) -> None:
    """A finished download being handed to Radarr/Sonarr now waits for its file in the
    finished folder; starts the stall clock. No-op for jobs without the handoff."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE download_jobs SET import_status='waiting', import_stage=0, import_since=? "
                         "WHERE id=? AND import_status IN ('add','ready','needs_manual')", (time.time(), job_id))
            _commit_with_retry(conn)
        finally:
            conn.close()


def list_import_jobs(statuses: tuple[str, ...]) -> list[dict]:
    conn = _connect()
    try:
        rows = conn.execute("SELECT * FROM download_jobs WHERE import_status IN (" + ",".join("?" for _ in statuses)
                            + ") ORDER BY id", statuses).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def add_notice(kind: str, severity: str, title: str, body: str | None, job_id: int | None) -> int:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            cur = conn.execute("INSERT INTO notices (kind, severity, title, body, job_id, created_at) VALUES (?,?,?,?,?,?)",
                               (kind, severity, title, body, job_id, _now()))
            _commit_with_retry(conn)
            return cur.lastrowid
        finally:
            conn.close()


def list_open_notices() -> list[dict]:
    conn = _connect()
    try:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM notices WHERE acknowledged_at IS NULL ORDER BY id DESC").fetchall()]
    finally:
        conn.close()


def acknowledge_notice(notice_id: int) -> bool:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            n = conn.execute("UPDATE notices SET acknowledged_at=? WHERE id=? AND acknowledged_at IS NULL",
                             (_now(), notice_id)).rowcount
            _commit_with_retry(conn)
            return n > 0
        finally:
            conn.close()


# ── In Library badge (library_presence.py) ──────────────────────────────────
def has_open_notice_kind(kind: str) -> bool:
    conn = _connect()
    try:
        return bool(conn.execute(
            "SELECT 1 FROM notices WHERE kind=? AND acknowledged_at IS NULL LIMIT 1", (kind,)
        ).fetchone())
    finally:
        conn.close()


# ── In Library badge (library_presence.py) ── KNM: 2026-10-18 ────────────────

_PRESENCE_COLS = ("library", "kind", "tmdb_id", "imdb_id", "tvdb_id", "title", "year", "season", "episode")


def _insert_presence(conn: sqlite3.Connection, server: str, server_name: str, rows: list[dict]) -> None:
    now = _now()
    conn.executemany(
        "INSERT INTO library_presence (server, server_name, " + ", ".join(_PRESENCE_COLS) + ", seen_at) "
        "VALUES (?,?," + ",".join("?" for _ in _PRESENCE_COLS) + ",?)",
        [(server, server_name, *(r.get(c) for c in _PRESENCE_COLS), now) for r in rows])


def replace_library_presence(server: str, server_name: str, rows: list[dict]) -> None:
    """The whole set for one server, replaced in one transaction."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("DELETE FROM library_presence WHERE server=?", (server,))
            _insert_presence(conn, server, server_name, rows)
            _commit_with_retry(conn)
        finally:
            conn.close()


def add_library_presence_rows(server: str, server_name: str, rows: list[dict]) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            _insert_presence(conn, server, server_name, rows)
            _commit_with_retry(conn)
        finally:
            conn.close()


def delete_library_presence(servers_to_keep: list[str] | None = None, server: str | None = None) -> None:
    """Drops one server's rows, or every server's rows except servers_to_keep."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            if server is not None:
                conn.execute("DELETE FROM library_presence WHERE server=?", (server,))
            else:
                keep = list(servers_to_keep or [])
                conn.execute("DELETE FROM library_presence WHERE server NOT IN (" + ",".join("?" for _ in keep) + ")"
                             if keep else "DELETE FROM library_presence", keep)
            _commit_with_retry(conn)
        finally:
            conn.close()


# prune individual import marks once a server lists them or they age out
def delete_library_presence_ids(ids: list[int]) -> None:
    if not ids:
        return
    with _WRITE_LOCK:
        conn = _connect()
        try:
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                conn.execute("DELETE FROM library_presence WHERE id IN (" + ",".join("?" for _ in chunk) + ")", chunk)
            _commit_with_retry(conn)
        finally:
            conn.close()


def list_library_presence() -> list[dict]:
    conn = _connect()
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM library_presence ORDER BY id").fetchall()]
    finally:
        conn.close()


def library_presence_summary() -> dict:
    """Per server: row count and when it was last scanned."""
    conn = _connect()
    try:
        return {r["server"]: {"count": r["n"], "seen_at": r["seen_at"]} for r in conn.execute(
            "SELECT server, COUNT(*) n, MAX(seen_at) seen_at FROM library_presence GROUP BY server").fetchall()}
    finally:
        conn.close()


def presence_match_inputs() -> dict:
    """Everything matching needs from the catalog, in three reads."""
    conn = _connect()
    try:
        return {
            "movies": [dict(r) for r in conn.execute("SELECT id, name, year, tmdb_id, imdb_id FROM movies").fetchall()],
            "series": [dict(r) for r in conn.execute("SELECT id, name, year, tmdb_id, imdb_id FROM series").fetchall()],
            "episodes": [dict(r) for r in conn.execute(
                "SELECT id, series_id, season_number, episode_number FROM episodes").fetchall()],
        }
    finally:
        conn.close()


def presence_catalog_fingerprint() -> tuple:
    """Changes whenever matching could give a different answer (titles, ids, rows added/removed)."""
    conn = _connect()
    try:
        out = []
        for table in ("movies", "series"):
            out.extend(conn.execute(f"SELECT COUNT(*), MAX(id), MAX(updated_at) FROM {table}").fetchone())
        out.extend(conn.execute("SELECT COUNT(*), MAX(id) FROM episodes").fetchone())
        out.extend(conn.execute("SELECT COUNT(*), MAX(id) FROM library_presence").fetchone())
        return tuple(out)
    finally:
        conn.close()


def replace_presence_items(items: list[tuple[str, int, str]]) -> None:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("DELETE FROM library_presence_items")
            conn.executemany("INSERT OR REPLACE INTO library_presence_items (kind, item_id, label) VALUES (?,?,?)", items)
            _commit_with_retry(conn)
        finally:
            conn.close()


def add_presence_items(items: list[tuple[str, int, str]]) -> None:
    """Marks items present now, keeping any label they already have."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.executemany("INSERT OR IGNORE INTO library_presence_items (kind, item_id, label) VALUES (?,?,?)", items)
            _commit_with_retry(conn)
        finally:
            conn.close()


def presence_labels(kind: str, ids: list[int]) -> dict[int, str]:
    if not ids:
        return {}
    conn = _connect()
    try:
        out = {}
        ids = list(ids)
        for i in range(0, len(ids), 900):
            chunk = ids[i:i + 900]
            for r in conn.execute("SELECT item_id, label FROM library_presence_items WHERE kind=? AND item_id IN ("
                                  + ",".join("?" for _ in chunk) + ")", (kind, *chunk)).fetchall():
                out[r["item_id"]] = r["label"]
        return out
    finally:
        conn.close()


def _in_library_clause(alias: str, kind: str, in_library: str | None) -> str | None:
    if in_library == "only":
        return f"{alias}.id IN (SELECT item_id FROM library_presence_items WHERE kind='{kind}')"
    if in_library == "hide":
        return f"{alias}.id NOT IN (SELECT item_id FROM library_presence_items WHERE kind='{kind}')"
    return None


def update_download_job(job_id: int, only_if_status: tuple[str, ...] | None = None, **fields) -> bool:
    """Updates a job. only_if_status guards against overwriting a cancel that
    arrived while the worker was mid-write."""
    bad = set(fields) - _DOWNLOAD_FIELDS
    if bad:
        raise ValueError(f"unknown download field(s): {sorted(bad)}")
    if not fields:
        return False
    sql = "UPDATE download_jobs SET " + ", ".join(f"{k}=?" for k in fields) + " WHERE id=?"
    params = [*fields.values(), job_id]
    if only_if_status:
        sql += " AND status IN (" + ",".join("?" for _ in only_if_status) + ")"
        params += list(only_if_status)
    with _WRITE_LOCK:
        conn = _connect()
        try:
            n = conn.execute(sql, params).rowcount
            _commit_with_retry(conn)
            return n > 0
        finally:
            conn.close()


def requeue_interrupted_downloads() -> int:
    """After a restart a 'running' job has no worker; put it back in the queue
    (a partial file is resumed where the source allows)."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            n = conn.execute("UPDATE download_jobs SET status='queued', note='Resuming after restart' WHERE status='running'").rowcount
            _commit_with_retry(conn)
            return n
        finally:
            conn.close()


def retry_download_job(job_id: int) -> bool:
    with _WRITE_LOCK:
        conn = _connect()
        try:
            n = conn.execute(
                "UPDATE download_jobs SET status='queued', error=NULL, note=NULL, next_try_at=0, finished_at=NULL "
                "WHERE id=? AND status IN ('failed','cancelled')", (job_id,)).rowcount
            _commit_with_retry(conn)
            return n > 0
        finally:
            conn.close()


def cancel_download_jobs(job_ids: list[int] | None = None) -> list[int]:
    """Cancels queued/running jobs (all of them when job_ids is None). Returns the ids changed."""
    with _WRITE_LOCK:
        conn = _connect()
        try:
            if job_ids is None:
                ids = [r["id"] for r in conn.execute("SELECT id FROM download_jobs WHERE status IN ('queued','running')")]
            else:
                ids = []
                for chunk in _chunked(list(job_ids)):
                    ph = ",".join("?" for _ in chunk)
                    ids += [r["id"] for r in conn.execute(
                        f"SELECT id FROM download_jobs WHERE status IN ('queued','running') AND id IN ({ph})", chunk)]
            for chunk in _chunked(ids):
                ph = ",".join("?" for _ in chunk)
                conn.execute(f"UPDATE download_jobs SET status='cancelled', note=NULL, finished_at=? WHERE id IN ({ph})", (_now(), *chunk))
            _commit_with_retry(conn)
            return ids
        finally:
            conn.close()


# rows whose Radarr/Sonarr import is still in flight must survive "Clear finished"
PENDING_IMPORT_STATUSES = ("add", "ready", "waiting", "importing")
# a failed/cancelled download never reaches the library, so a handoff state left from enqueue doesn't hold it
_CLEARABLE = ("(status IN ('failed','cancelled') OR (status='done' AND "
              "(import_status IS NULL OR import_status NOT IN ("
              + ",".join(f"'{s}'" for s in PENDING_IMPORT_STATUSES) + "))))")


def clear_finished_downloads(job_ids: list[int] | None = None, failed_only: bool = False,
                             force: bool = False) -> int:
    """Removes finished/failed/cancelled rows from the list (never touches files).
    Downloaded rows still waiting on a Radarr/Sonarr import are kept unless force. job_ids
    limits it to those rows; failed_only to failed/cancelled downloads."""
    where = "status IN ('done','failed','cancelled')" if force else _CLEARABLE
    params = []
    if failed_only:
        where += " AND status IN ('failed','cancelled')"
    if job_ids is not None:
        if not job_ids:
            return 0
        where += f" AND id IN ({','.join('?' * len(job_ids))})"
        params = list(job_ids)
    with _WRITE_LOCK:
        conn = _connect()
        try:
            n = conn.execute(f"DELETE FROM download_jobs WHERE {where}", params).rowcount
            _commit_with_retry(conn)
            return n
        finally:
            conn.close()
