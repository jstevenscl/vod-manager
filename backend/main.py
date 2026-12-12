import asyncio
import logging
import os
import re
import time
from contextlib import asynccontextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import ai_assist
import arr_handoff
from backup import router as backup_router
from config import APP_VERSION, LOG_BACKUP_COUNT, LOG_FILE, get_last_enrichment_run, get_refresh_settings, get_strm_export_settings, save_last_enrichment_run
from diagnostics import router as diagnostics_router
import dispatcharr_dvr_importer
import emby_vod_importer
import library_importer
import library_presence
import memory_trim
import rclone_client
import plex_importer
import auto_episode_titles
import strm_export
import vod_downloader
import air_date_backfill
import tmdb_fill
from portal_routes import router as portal_router
from routes import router
from tmdb_store_routes import router as tmdb_store_router
import vod_db
import vod_importer
import vod_list_sync
import vod_probe
import language_autoclean
from vod_routes import router as vod_router
from xc_server import _redact_upstream_url, hls_sweep_loop, router as xc_router

_LOG_FORMAT = "%(asctime)s  %(levelname)-8s  %(name)s  %(message)s"
logging.basicConfig(level=logging.INFO, format=_LOG_FORMAT)

LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
_file_handler = RotatingFileHandler(LOG_FILE, maxBytes=10 * 1024 * 1024, backupCount=LOG_BACKUP_COUNT, encoding="utf-8")
_file_handler.setFormatter(logging.Formatter(_LOG_FORMAT))
logging.getLogger().addHandler(_file_handler)
# uvicorn configures "uvicorn.access"/"uvicorn.error" with propagate=False and
# their own stdout/stderr handlers *before* this module is imported -- adding
# the file handler to the root logger alone would silently miss both, so it
# has to be attached to them directly too.
logging.getLogger("uvicorn.access").addHandler(_file_handler)
logging.getLogger("uvicorn.error").addHandler(_file_handler)

_PASSWORD_QS_RE = re.compile(r"(password=)[^&\s\"]*")
# xc_server.py's stream/preview routes are all /.../{username}/{password}/...
# -- the XC protocol's own convention (client library requires it in the
# URL), not ours. vod_db._generate_xc_username always produces "vm-" + 8 hex
# chars, which is specific enough to match the password segment that
# immediately follows without needing to enumerate every route prefix here.
_PASSWORD_PATH_RE = re.compile(r"(/vm-[0-9a-f]{8}/)[^/\s\"]+(/)")


class _RedactPasswordFilter(logging.Filter):
    """xc_server's XC-protocol auth puts the password in the URL query string
    or path (the client library's own convention, not ours) -- uvicorn's
    built-in access log otherwise writes that raw URL, password included,
    straight to stdout/container logs on every request."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.args:
            record.args = tuple(
                _PASSWORD_PATH_RE.sub(r"\1***\2", _PASSWORD_QS_RE.sub(r"\1***", arg)) if isinstance(arg, str) else arg
                for arg in record.args
            )
        return True


logging.getLogger("uvicorn.access").addFilter(_RedactPasswordFilter())


def _redact_arg(arg):
    if isinstance(arg, str):
        return _redact_upstream_url(arg)
    if isinstance(arg, (int, float, bool)) or arg is None:
        return arg
    # httpx logs its request URL as an httpx.URL object, not a str -- an
    # isinstance(arg, str) check alone silently skips it, and the raw
    # credential-bearing URL only becomes a plain string when the handler
    # later formats the record (str(arg)), by which point this filter has
    # already returned. Any other non-scalar arg gets the same treatment
    # since %s accepts a pre-stringified value fine; only numeric/bool/None
    # args are left untouched since httpx's own format string uses %d for
    # the status code and would raise if that arg became a str.
    return _redact_upstream_url(str(arg))


class _RedactUpstreamCredentialsFilter(logging.Filter):
    """httpx logs every outgoing request URL at INFO level by default --
    upstream provider URLs embed real, working credentials (see
    xc_server._redact_upstream_url), so without this a real paid-subscription
    login lands in plaintext in stdout/container logs on every stream open."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = _redact_upstream_url(record.msg)
        if record.args:
            record.args = tuple(_redact_arg(arg) for arg in record.args)
        return True


logging.getLogger("httpx").addFilter(_RedactUpstreamCredentialsFilter())

logger     = logging.getLogger("vod_manager")
STATIC_DIR = Path(__file__).parent / "static"

_CATALOG_REFRESH_POLL_SECONDS = 300


async def _vod_catalog_refresher() -> None:
    """Background task: periodically re-imports each active VOD provider's
    catalog so new titles show up without a manual 'Import catalog' click.
    Each provider_type has its own configurable interval (Settings -> Refresh
    Schedule) -- a Plex/Emby library scan can take 18+ minutes of real disk
    I/O, so forcing it onto the same cadence as a cheap XC catalog pull
    either starves XC providers waiting on Plex's schedule or rescans
    Plex/Emby far more often than needed. This polls every
    _CATALOG_REFRESH_POLL_SECONDS and refreshes whichever providers are
    actually due (tracked per-provider via last_catalog_refresh_at), rather
    than looping every active provider on one shared sleep."""
    await asyncio.sleep(15)
    while True:
        try:
            # dispatcharr_dvr providers are refreshed by their own dedicated
            # _dispatcharr_dvr_poller loop instead -- this loop's dispatch
            # below has no branch for them and would otherwise try (and
            # fail) to build an XC URL from their blank base_url every cycle.
            providers = [
                p for p in await asyncio.to_thread(vod_db.list_providers)
                if p["is_active"] and p.get("provider_type") != "dispatcharr_dvr"
            ]
            now = time.time()
            due = [
                p for p in providers
                if now - float(p.get("last_catalog_refresh_at") or 0)
                   >= vod_db.get_catalog_refresh_interval_seconds(p.get("provider_type", "xc"))
            ]
            if due:
                logger.info("[vod_catalog_refresher] refreshing %d of %d active provider(s)…", len(due), len(providers))
                for p in due:
                    try:
                        if p.get("provider_type") == "plex":
                            result = await vod_importer.run_tracked_import(p["id"], plex_importer.import_plex_library)
                        elif p.get("provider_type") in ("emby", "jellyfin"):
                            result = await vod_importer.run_tracked_import(p["id"], emby_vod_importer.import_emby_library)
                        elif p.get("provider_type") == "library":
                            result = await vod_importer.run_tracked_import(p["id"], library_importer.import_library)
                        else:
                            # Deferred (schedule_enrichment=False): firing
                            # identity reconciliation once per provider here
                            # would have each new pass compete with the
                            # NEXT due provider's import for SQLite's one
                            # writer -- run it once after the whole batch
                            # below instead.
                            result = await vod_importer.import_provider_catalog(p["id"], schedule_enrichment=False)
                        await asyncio.to_thread(vod_db.mark_provider_catalog_refreshed, p["id"])
                        logger.info("[vod_catalog_refresher] %s: %s", p["name"], result)
                    except Exception as exc:
                        logger.warning("[vod_catalog_refresher] provider=%s failed: %s", p["name"], exc)
                # Every smart category gets re-evaluated after new content
                # actually landed this cycle -- nobody's expected to
                # remember to click "Evaluate rule now" every time a
                # provider's catalog changes (vod_importer.
                # resweep_smart_categories's own docstring has the full
                # reasoning). (Also called directly after a manual "Import
                # catalog" click -- see vod_routes.py -- so that doesn't have
                # to wait for this loop's next cycle either.)
                await vod_importer.resweep_smart_categories()
                vod_importer.schedule_known_series_identity_reconciliation()
        except Exception as exc:
            logger.warning("[vod_catalog_refresher] cycle failed: %s", exc)

        await asyncio.sleep(_CATALOG_REFRESH_POLL_SECONDS)


_DVR_POLL_SECONDS = 300  # kept separate from the configurable XC/Plex/Emby
# refresh-interval settings -- Phase 1a scope only, a fixed cadence rather
# than a new Settings->Refresh Schedule slider. Recordings finish at
# unpredictable times, so a short fixed poll keeps the visible-in-VOD-Manager
# delay small without needing per-deployment tuning yet.


async def _dispatcharr_dvr_poller() -> None:
    """Background task: pulls newly-finished Dispatcharr DVR recordings into
    the VOD pool, rescans every channel-scoped recording profile for
    newly-visible upcoming episodes to schedule (dispatcharr_dvr_importer.
    rescan_recording_profiles), then checks for recordings that genuinely
    failed and reschedules the same episode's next airing elsewhere
    (dispatcharr_dvr_importer.reschedule_failed_recordings) -- all three are
    "did anything change on Dispatcharr's side" checks for the same
    provider, so they share this loop and cadence rather than each getting
    their own. The rescan exists because VOD Manager's own direct-Recording
    scheduling (see dispatcharr_dvr_client.schedule_channel_recordings)
    bypasses Dispatcharr's own recurring series-rules re-evaluation entirely
    -- see that function's docstring for why. The failed-recording rescue
    exists because Dispatcharr never retries a recording that never
    started, or whose mid-recording outage-retry window ran out -- see
    reschedule_failed_recordings' own docstring. Kept as its own loop rather
    than folded into _vod_catalog_refresher -- that refresher's due-time
    tracking is keyed off provider_type-specific Settings intervals (XC/
    Plex/Emby/Jellyfin only), and DVR's Phase 1a scope doesn't need that
    configurability yet."""
    await asyncio.sleep(20)
    while True:
        try:
            providers = [
                p for p in await asyncio.to_thread(vod_db.list_providers)
                if p["is_active"] and p.get("provider_type") == "dispatcharr_dvr"
            ]
            for p in providers:
                try:
                    result = await dispatcharr_dvr_importer.import_dvr_recordings(p["id"])
                    logger.info("[dispatcharr_dvr_poller] %s: %s", p["name"], result)
                except Exception as exc:
                    logger.warning("[dispatcharr_dvr_poller] provider=%s failed: %s", p["name"], exc)
                try:
                    rescan = await dispatcharr_dvr_importer.rescan_recording_profiles(p["id"])
                    if rescan["scheduled"]:
                        logger.info("[dispatcharr_dvr_poller] %s: rescan %s", p["name"], rescan)
                except Exception as exc:
                    logger.warning("[dispatcharr_dvr_poller] provider=%s rescan failed: %s", p["name"], exc)
                try:
                    rescue = await dispatcharr_dvr_importer.reschedule_failed_recordings(p["id"])
                    if rescue["rescheduled"] or rescue["unresolved"]:
                        logger.info("[dispatcharr_dvr_poller] %s: failed-recording rescue %s", p["name"], rescue)
                except Exception as exc:
                    logger.warning("[dispatcharr_dvr_poller] provider=%s failed-recording rescue failed: %s", p["name"], exc)
        except Exception as exc:
            logger.warning("[dispatcharr_dvr_poller] cycle failed: %s", exc)
        await asyncio.sleep(_DVR_POLL_SECONDS)


_WATCH_SESSION_POLL_SECONDS = 45  # frequent enough to catch short viewing
# sessions and keep bytes_sent/position_seconds reasonably fresh, without
# hammering Dispatcharr with more than one request per connection every
# ~45s. Deliberately shorter than _DVR_POLL_SECONDS -- Dispatcharr only
# exposes this as current state (no persisted history on its side), so a
# session shorter than the poll interval would be missed entirely rather
# than just seen a little late.


async def _watch_session_poller() -> None:
    """Background task: turns Dispatcharr's real-time-only VOD connection
    stats into VOD Manager's own persisted watch-session history --
    Dispatcharr never keeps this once a connection ends (confirmed live,
    see dispatcharr_dvr_importer.poll_watch_sessions), so something has to
    poll while a session is still active. Runs per Dispatcharr connection,
    not per provider or per DVR provider specifically -- any VOD content
    served through a connection's relay can be watched, not just
    DVR-recorded content."""
    await asyncio.sleep(20)
    while True:
        try:
            connections = await asyncio.to_thread(vod_db.list_dispatcharr_connections)
            for c in connections:
                try:
                    result = await dispatcharr_dvr_importer.poll_watch_sessions(c)
                    if result["active"] or result["closed"]:
                        logger.info("[watch_session_poller] connection=%s: %s", c["label"], result)
                except Exception as exc:
                    logger.warning("[watch_session_poller] connection=%s failed: %s", c["label"], exc)
        except Exception as exc:
            logger.warning("[watch_session_poller] cycle failed: %s", exc)
        await asyncio.sleep(_WATCH_SESSION_POLL_SECONDS)


_ENRICHMENT_MIN_REST_SECONDS = 15 * 60


def _enrichment_sleep_seconds(ttl: float, elapsed: float) -> float:
    """Wait before the next pass so starts are ~ttl apart. When a pass runs
    as long as (or longer than) the TTL there's nothing left to wait for, but
    never go back-to-back: keep a rest (capped at the TTL itself) so a
    catalog whose pass overruns a short TTL doesn't hit the providers
    non-stop."""
    return max(ttl - elapsed, min(ttl, _ENRICHMENT_MIN_REST_SECONDS))


async def _episode_trickle_scheduler() -> None:
    """Slowly discover episode lists the first time a series is enriched."""
    await asyncio.sleep(120)
    while True:
        try:
            await vod_importer.run_episode_trickle_tick()
        except Exception as exc:
            logger.warning("[episode_trickle] tick failed: %s", exc)
        interval = get_refresh_settings()["episode_trickle_interval_seconds"]
        await asyncio.sleep(max(300, int(interval)))


async def _vod_enrichment_scheduler() -> None:
    """Background task: periodically runs bulk_enrich_all so newly-imported or
    stale (past ENRICHMENT_TTL_SECONDS) items get enriched without a manual
    click. Cheap to run on this interval — anything still fresh is skipped
    by enrich_movie/enrich_series's own TTL check, so most runs are a no-op
    scan rather than a real re-fetch.

    The due time is anchored to the last real run (persisted in config), not
    to when this process happened to start — otherwise every container
    restart resets the clock and fires a full pass ~45s later regardless of
    how recently it last ran, which is exactly the kind of background write
    load that competes with anything else the app is doing at that moment."""
    last_run = get_last_enrichment_run()
    if last_run is not None:
        due_in = vod_db.get_enrichment_ttl_seconds() - (time.time() - last_run)
        await asyncio.sleep(max(due_in, 45))
    else:
        await asyncio.sleep(45)
    while True:
        # Anchor to the run's START, not its finish. Stamping the finish time
        # and then sleeping a flat TTL spaced consecutive run starts
        # (run duration + TTL) apart: a pass that takes 9h against a 24h TTL
        # started every 33h, so every item enriched during the previous pass
        # (even one enriched at its very start) was already past the TTL by
        # the time the next pass reached it. enrich_movie/enrich_series's
        # per-item TTL check never got to skip anything, and the whole catalog
        # was re-fetched from the providers on every run. Starting runs ~TTL
        # apart lets items enriched earlier in a pass still be fresh (and skip
        # almost instantly) when the next one reaches them.
        run_started_at = time.time()
        try:
            await vod_importer.bulk_enrich_all()
        except Exception as exc:
            logger.warning("[vod_enrichment_scheduler] run failed: %s", exc)
        # Outside the try: a failed attempt still took that long and still
        # counts for the boot-time catch-up above, which already reads this
        # value as "when the last run started".
        save_last_enrichment_run(run_started_at)
        elapsed = time.time() - run_started_at
        await asyncio.sleep(_enrichment_sleep_seconds(vod_db.get_enrichment_ttl_seconds(), elapsed))


_CATEGORY_SCHEDULE_POLL_SECONDS = 3600  # hourly is plenty -- apply_category_schedules
# only actually acts on the exact calendar day a transition is due, and is a
# no-op (cheap DB scan) every other check; checking hourly rather than once
# a day just bounds how late a transition can land after a container restart
# without adding meaningful load.


async def _category_schedule_loop() -> None:
    """Background task: applies any due annual category on/off schedule
    (Halloween/Christmas/etc. -- see vod_db.set_category_schedule). Fires the
    transition only on its exact scheduled day, so a manual toggle in
    between two transitions is never fought -- see apply_category_schedules's
    own docstring for why that's deliberate, not an oversight."""
    while True:
        try:
            results = await asyncio.to_thread(vod_db.apply_category_schedules)
            if results:
                logger.info("[category_schedule_loop] applied: %s", results)
        except Exception as exc:
            logger.warning("[category_schedule_loop] run failed: %s", exc)
        await asyncio.sleep(_CATEGORY_SCHEDULE_POLL_SECONDS)


_UNCATEGORIZED_SWEEP_POLL_SECONDS = 900  # 15 min -- independent of any
# provider's own configured refresh interval, closing a real gap: before
# this loop existed, resweep_smart_categories only ever ran as a side
# effect of a provider's catalog refresh actually being "due" (main.py's
# _vod_catalog_refresher) or a manual "Import catalog" click, so a Plex/Emby
# provider with a long configured interval (or one nobody's manually
# re-imported in a while) could leave newly-imported items sitting outside
# All Movies/All TV Shows -- and therefore invisible to Dispatcharr -- for
# up to that whole interval. Cheap to run this often: it's one purge query
# plus a full-table scan per smart category, not a full provider refresh.


async def _uncategorized_sweep_loop() -> None:
    """Optional 15-minute safety-net pass for all smart categories.

    This is deliberately separate from event-driven evaluations: imports,
    provider syncs, curation changes, and saved-rule changes still evaluate
    their affected category/content when they occur. The setting controls
    only this full-pool reconciliation pass; its cadence is intentionally not
    user-configurable.
    """
    while True:
        try:
            if get_refresh_settings().get("smart_category_reconciliation_enabled", True):
                await vod_importer.resweep_smart_categories()
        except Exception as exc:
            logger.warning("[uncategorized_sweep_loop] run failed: %s", exc)
        await asyncio.sleep(_UNCATEGORIZED_SWEEP_POLL_SECONDS)


_SMART_CATEGORY_SCHEDULE_POLL_SECONDS = 300  # 5 min -- matches the minimum
# interval a rule can even be configured with (vod_routes.set_category_schedule),
# so no due rule waits longer than its own configured interval to actually run.
_SCHEDULED_AI_EVAL_CANDIDATE_LIMIT = 2000  # same hard ceiling as the manual
# AI Evaluate button (vod_routes.ai_evaluate_category) -- unattended AI
# evaluation needs this even more than the manual path does: nobody's
# watching to notice a runaway cost the way they would clicking a button.


async def _smart_category_scheduler() -> None:
    """Background task: re-evaluates every smart category that's opted into
    a recurring schedule (vod_db.categories_due_for_scheduled_evaluation) --
    off by default for every category (schedule_interval_seconds is null
    until an admin sets one), so this is a true no-op for anyone who hasn't
    opted in. Rule-based evaluation is free (no external API call); AI-
    assisted evaluation only runs here if use_ai_evaluation was ALSO
    explicitly turned on for that specific rule -- real recurring API cost
    otherwise, see set_category_schedule_interval's docstring."""
    while True:
        try:
            for category in await asyncio.to_thread(vod_db.categories_due_for_scheduled_evaluation):
                try:
                    if category.get("use_ai_evaluation") and category.get("ai_description"):
                        candidates, _total = await asyncio.to_thread(
                            vod_db.get_ai_candidate_rows, category["content_type"], category["rule_json"],
                            _SCHEDULED_AI_EVAL_CANDIDATE_LIMIT,
                        )
                        matched_ids = await ai_assist.evaluate_candidates_for_category(
                            category["ai_description"], category["content_type"], candidates,
                        )
                        if category["content_type"] == "movie":
                            await asyncio.to_thread(vod_db.bulk_place_movies_in_category, matched_ids, category["id"])
                        else:
                            await asyncio.to_thread(vod_db.bulk_place_series_in_category, matched_ids, category["id"])
                        await asyncio.to_thread(vod_db.mark_category_evaluated, category["id"])
                        logger.info("[smart_category_scheduler] category=%s AI-evaluated: %d/%d matched",
                                    category["id"], len(matched_ids), len(candidates))
                    else:
                        result = await asyncio.to_thread(vod_db.evaluate_smart_category, category["id"])
                        logger.info("[smart_category_scheduler] category=%s: %s", category["id"], result)
                except Exception as exc:
                    logger.warning("[smart_category_scheduler] category=%s failed: %s", category["id"], exc)
            # Per-category list-sync cadence -- shares schedule_interval_seconds/
            # last_evaluated_at with the smart-rule categories above (a category
            # is realistically one or the other, not both), so this rides the
            # same poll tick rather than needing its own loop. A category with a
            # list source but no OWN schedule falls to _tmdb_sync_scheduler's
            # global interval instead -- see categories_due_for_scheduled_list_
            # sync's docstring.
            for category in await asyncio.to_thread(vod_db.categories_due_for_scheduled_list_sync):
                try:
                    result = await vod_list_sync.sync_category(category["id"])
                    await asyncio.to_thread(vod_db.mark_category_evaluated, category["id"])
                    logger.info("[smart_category_scheduler] category=%s list-synced: %s", category["id"], result)
                except Exception as exc:
                    logger.warning("[smart_category_scheduler] category=%s list-sync failed: %s", category["id"], exc)
        except Exception as exc:
            logger.warning("[smart_category_scheduler] run failed: %s", exc)
        await asyncio.sleep(_SMART_CATEGORY_SCHEDULE_POLL_SECONDS)


_TMDB_SYNC_DISABLED_POLL_SECONDS = 300


async def _tmdb_sync_scheduler() -> None:
    """Background task: periodically re-syncs every list-sourced category
    that HASN'T opted into its own schedule_interval_seconds (see
    vod_list_sync.py) -- a true fallback default, not a duplicate of the
    per-category cadence _smart_category_scheduler also runs. Disabled by
    default (Settings -> Refresh Schedule) -- this is new background API
    traffic that didn't run at all before this was exposed, so it's opt-in
    rather than silently started for existing deployments. Re-checks
    whether it's been turned on every _TMDB_SYNC_DISABLED_POLL_SECONDS
    while disabled."""
    while True:
        interval = vod_db.get_tmdb_sync_interval_seconds()
        if not interval:
            await asyncio.sleep(_TMDB_SYNC_DISABLED_POLL_SECONDS)
            continue
        try:
            results = await vod_list_sync.sync_all(only_without_own_schedule=True)
            if results:
                logger.info("[tmdb_sync_scheduler] synced %d categor(y/ies): %s", len(results), results)
        except Exception as exc:
            logger.warning("[tmdb_sync_scheduler] run failed: %s", exc)
        await asyncio.sleep(interval)


async def _strm_export_scheduler() -> None:
    """Re-runs the .strm export every `interval_hours` (Emby / Jellyfin export
    settings; 0 = off, manual Export now only). Polls every few minutes so a
    changed interval takes effect without a restart."""
    await asyncio.sleep(60)
    while True:
        try:
            settings = get_strm_export_settings()
            hours = settings.get("interval_hours") or 0
            last = strm_export.get_status().get("last_run_at") or 0
            if hours and strm_export.validate_settings(settings) is None and time.time() - last >= hours * 3600:
                result = await asyncio.to_thread(strm_export.run_tracked_export, settings, False)
                logger.info("[strm_export] scheduled export: %s", result)
        except Exception as exc:
            logger.warning("[strm_export] scheduled export failed: %s", exc)
        await asyncio.sleep(300)


async def _auto_episode_titles_scheduler() -> None:
    """Hourly pass that fills placeholder episode names from TMDB for the series
    the user opted in (see auto_episode_titles.py; mode 'off' = never)."""
    await asyncio.sleep(120)
    while True:
        try:
            result = await auto_episode_titles.run_once()
            if result["series_checked"]:
                logger.info("[auto_episode_titles] %s", result)
        except Exception as exc:
            logger.warning("[auto_episode_titles] run failed: %s", exc)
        await asyncio.sleep(3600)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("VOD Manager started")
    closed = await asyncio.to_thread(vod_db.close_orphaned_catalog_sync_runs)
    if closed:
        logger.info("Closed %d Sync History run(s) interrupted by the previous process", closed)
    # KNM: 2026-11-19 -- continue a one-time air date backfill the last process died in the middle of.
    air_date_backfill.resume_if_interrupted()
    tasks = [
        asyncio.create_task(_vod_catalog_refresher()),
        asyncio.create_task(_strm_export_scheduler()),
        asyncio.create_task(_auto_episode_titles_scheduler()),
        asyncio.create_task(vod_downloader.download_loop()),
        asyncio.create_task(arr_handoff.handoff_loop()),  # Radarr/Sonarr import watcher
        asyncio.create_task(library_presence.scan_loop()),  # In Library scans of the user's media servers
        asyncio.create_task(_dispatcharr_dvr_poller()),
        asyncio.create_task(_watch_session_poller()),
        asyncio.create_task(_vod_enrichment_scheduler()),
        asyncio.create_task(_episode_trickle_scheduler()),
        asyncio.create_task(vod_probe.language_trickle_loop()),
        asyncio.create_task(language_autoclean.autoclean_loop()),  # KNM: 2026-11-05 default off
        asyncio.create_task(_tmdb_sync_scheduler()),
        asyncio.create_task(tmdb_fill.fill_loop()),
        asyncio.create_task(_category_schedule_loop()),
        asyncio.create_task(_uncategorized_sweep_loop()),
        asyncio.create_task(_smart_category_scheduler()),
        asyncio.create_task(hls_sweep_loop()),
        asyncio.create_task(memory_trim.trim_loop(memory_trim.clamp_interval(memory_trim.DEFAULT_INTERVAL_SECONDS))),  # return freed heap to the OS
    ]
    yield
    for task in tasks:
        task.cancel()
    for task in tasks:
        try:
            await task
        except asyncio.CancelledError:
            pass
    await vod_importer.close_all_provider_clients()
    await rclone_client.stop_all_daemons()


app = FastAPI(title="VOD & DVR Manager", version=APP_VERSION, lifespan=lifespan)
app.include_router(router)
app.include_router(vod_router)
app.include_router(portal_router)
app.include_router(xc_router)
app.include_router(backup_router)
app.include_router(diagnostics_router)
app.include_router(tmdb_store_router)

if os.environ.get("VODMANAGER_TEST_UPSTREAM"):
    from test_upstream import router as test_upstream_router
    logger.warning("[main] VODMANAGER_TEST_UPSTREAM set — fake upstream test router is mounted")
    app.include_router(test_upstream_router)

if STATIC_DIR.exists():
    app.mount("/assets", StaticFiles(directory=str(STATIC_DIR / "assets")), name="assets")
    # Bundled placeholder art (e.g. a properly poster-shaped logo for
    # bulk-applying to content that will never have a real per-title
    # poster) -- see frontend/public/placeholders/.
    if (STATIC_DIR / "placeholders").exists():
        app.mount("/placeholders", StaticFiles(directory=str(STATIC_DIR / "placeholders")), name="placeholders")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str):
        # Anything Vite copied from frontend/public/ to the dist root (e.g.
        # favicon.svg) lands directly under STATIC_DIR, not under /assets --
        # without this check it fell through to the SPA fallback below and
        # got served as index.html (wrong content-type, wrong bytes). Real
        # client-side routes (e.g. /settings) don't correspond to a file, so
        # they still correctly fall through to the index.html fallback.
        if full_path:
            candidate = (STATIC_DIR / full_path).resolve()
            if candidate.is_file() and candidate.is_relative_to(STATIC_DIR.resolve()):
                return FileResponse(str(candidate))
        return FileResponse(str(STATIC_DIR / "index.html"))
