"""
Imports a real provider's VOD catalog into our own pool.

Two-phase, matching how Dispatcharr itself (and every XC client) actually
handles this: a cheap bulk list import (name/year/category/stream_id — one
call for the whole catalog) now, and expensive per-item detail enrichment
(genre, cast, tmdb_id, poster, description) fetched lazily on demand and
cached (see vod_db.ENRICHMENT_TTL_SECONDS). bulk_enrich_all() below covers
the whole pool at once, still one item at a time under the hood, just with
bounded concurrency instead of a human clicking one movie at a time.
"""

import asyncio
import contextvars
import functools
import logging
import os
import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

import config
import emby_vod_client
import tmdb_sync
import vod_db
from xc_server import _redact_upstream_url


def _matches_import_title_exclusion(
    check_name: str, lang: dict | None = None, country: list[str] | None = None,
) -> bool:
    """The title-based half of _should_auto_archive: Import Language Exclusion
    (leading prefix / non-Latin) and Import Country Exclusion (trailing
    country tag). The XC importer skips these at intake, the same as a saved
    category exclusion -- storing them archived only for
    purge_excluded_archived_content to delete them again made every import
    re-create and re-purge the same titles."""
    lang = lang if lang is not None else config.get_import_language_exclusion()
    if lang["exclude_prefixes"]:
        code = vod_db._name_prefix_code(check_name)
        if code and code in lang["exclude_prefixes"]:
            return True
    if lang["exclude_non_latin"] and vod_db._is_non_latin_name(check_name):
        return True
    country = country if country is not None else config.get_import_country_exclusion()
    if country:
        code = vod_db._country_suffix_code(check_name)
        if code and code in country:
            return True
    return False


def _should_auto_archive(
    name: str, provider_category_name: str | None = None, provider_exclude_categories: list[str] = (),
    exclude_uncategorized: bool = False, lang: dict | None = None, country: list[str] | None = None,
    raw_name: str | None = None,
) -> bool:
    """Import-time equivalent of the manual Language Filter archive tool --
    deliberately NOT sibling-safe (see USERGUIDE's Language Filter section
    for that tool's "don't archive the only copy" behavior): an explicit
    exclusion rule means "I don't want this content in my library at all",
    not "prefer another language's copy if one exists". Language rules are
    global (config.get_import_language_exclusion); category rules are
    per-provider (providers.import_exclude_categories), since available
    categories genuinely differ provider to provider.

    provider_category_name/provider_exclude_categories default to no-ops
    for callers that only want language rules -- plex_importer.py/
    emby_vod_importer.py (GH#9) pass their own provider's library/
    collection-folder name in this same field, since a Plex library
    section (or Emby/Jellyfin virtual folder) is exactly what a user means
    by "category" for those provider types, even though it's not an
    XC-style flat category list under the hood.

    exclude_uncategorized (GH issue #7): a real provider was found shipping
    movies with no category attached at all -- the category-name check below
    can never catch that (there's no name to compare), so this is a
    dedicated switch, checked only when the item truly has no category,
    never as a substitute for an actual category-name match.

    lang/country are optional so any caller that doesn't pre-fetch them
    keeps working -- falls back to the original per-call read below. Import
    callers (import_provider_catalog, plex_importer.py, emby_vod_importer.py)
    fetch both once per provider-import call and pass them through instead
    of re-reading them (a disk read + JSON parse) once per catalog item --
    against a real ~275k-item catalog this cut ~274,600 redundant reads to 1
    per import run.

    country (Import Country Exclusion): a separate provider convention from
    the leading language prefix above -- a trailing "(<country code>)" tag
    (vod_db._country_suffix_code, the same allowlist-only check Duplicate
    Finder's normalization already uses, so the two features never disagree
    on what counts as a country tag). Real motivating case: an
    internationally-franchised show ("Married at First Sight") importing
    several genuinely-different country editions under the same base
    title -- there was no way to keep just the ones you want without
    archiving them one at a time by hand.

    raw_name: the provider's own unmodified title, checked instead of `name`
    for the language/non-latin/country signals below when given. Real bug
    (found live, credit @Knm): `name` here is the DISPLAY name, already run
    through Title & Metadata Rules by the caller -- a rule that strips a
    leading language prefix for display (e.g. "ES - Title" -> "Title") also
    silently erases the only signal this function had to exclude it, so an
    admin excluding Spanish would still get Spanish content imported the
    moment a "strip ES - " display rule existed. `name` remains the default
    for any caller that doesn't have a separate raw title to pass."""
    check_name = raw_name if raw_name is not None else name
    if _matches_import_title_exclusion(check_name, lang, country):
        return True
    if provider_category_name:
        if provider_category_name in provider_exclude_categories:
            return True
    elif exclude_uncategorized:
        return True
    return False


def _as_dict(value) -> dict:
    """get_vod_info/get_series_info are documented as returning an object,
    but at least one real provider returns a bare list (e.g. `[]`) instead
    of `{}` for "no data" -- either at the top level or nested under
    "info" -- which crashed every .get() downstream with 'list' object has
    no attribute 'get', silently failing that item's whole enrichment (and,
    for series, its episodes -- see enrich_series). Treat anything that
    isn't actually a dict as "no data" instead of raising."""
    return value if isinstance(value, dict) else {}

logger = logging.getLogger(__name__)

_YEAR_SUFFIX_RE = re.compile(
    # (?<!\d) keeps this from firing inside a genuine in-title year range like
    # "... (1987-1997)" or "Wartorn: 1861-2010" -- without it, the dash/paren
    # right before the second year in the range looks identical to a real
    # trailing year suffix and the title gets mangled.
    r"^(.*?)\s*(?<!\d)[-(]\s*(19\d{2}|20\d{2})\)?\s*(?:\[[^\]]*\]|[A-Z][A-Z\- ]{2,})?\s*$"
)

# Some real XC providers silently drop the connection -- no HTTP response
# at all -- for requests without a browser-like User-Agent,
# httpx's default ("python-httpx/x.y.z") included. A generic desktop-browser
# UA is enough to get a normal response.
_UPSTREAM_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"}


def _coerce_int(value) -> int | None:
    """Same reasoning as _coerce_year below, generalized -- bitrate in
    particular has been observed as a plain int from one real provider and
    there's no guarantee another sends it consistently."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _coerce_year(value) -> int | None:
    """Some XC providers send the series "year" field as a string (or an
    empty string, or junk like "N/A") rather than a number -- SQLite's
    INTEGER column affinity happens to silently coerce a clean numeric
    string on insert, which is exactly why this went unnoticed here, but
    anything that doesn't look like a plain year would still get stored
    as-is and quietly break every exact (name, year) match downstream
    (series import's own dedup lookup, needs_year_review, the duplicate
    finder's group scan)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _clean_tmdb_id(value) -> str | None:
    """Real user data found live 2026-09-05: at least one provider sends
    tmdb="0" as its own "no id known" sentinel rather than omitting the
    field -- a plain `value or None` check treats the non-empty string "0"
    as truthy, so that sentinel was getting stored as a real tmdb_id (149 of
    ~11k series in one real pool). Every tmdb_id extraction site should run
    through this instead of a bare truthiness check."""
    if value in (None, "", 0, "0"):
        return None
    # Also provider placeholder ids like 999999 (see vod_db.is_placeholder_tmdb_id)
    # -- stored, they'd make unrelated titles look like the same TMDB title.
    if vod_db.is_placeholder_tmdb_id(value):
        return None
    return str(value)


def parse_name_year(raw_name: str) -> tuple[str, int | None]:
    """Real XC providers commonly bake the year into the title string itself,
    not always as a clean trailing "(YYYY)" -- also seen: "Title - YYYY",
    "Title (YYYY) [MULTI-SUB]", "Title (YYYY) HINDI", and even an unclosed
    "Title (YYYY". Some catalogs duplicate it (e.g. "1 1 (2018) (2018)") --
    strip every trailing year layer, not just one, or the leftover copy in
    the name doubles up with the year we display alongside it."""
    name = raw_name.strip()
    year = None
    while True:
        m = _YEAR_SUFFIX_RE.match(name)
        if not m:
            break
        new_name = m.group(1).strip()
        if new_name == name:
            break
        name, year = new_name, int(m.group(2))
    return name, year


class ProviderBackoffError(Exception):
    """Raised in place of an actual network call while a provider is under
    an active backoff cooldown (see _PROVIDER_BACKOFF below) -- lets a
    caller (bulk_enrich_all's per-item loop) skip the item cheaply, with no
    request sent, instead of piling more load onto a provider that's
    already shown signs of rate-limiting/blocking."""


# Per-provider backoff state, keyed by provider_id: {"failures": int,
# "until": float (time.time() timestamp, 0.0 if not currently backing off)}.
# Real user report 2026-09-02: bulk enrich against a large catalog reliably
# started throwing "Temporary failure in name resolution" (DNS-level, i.e.
# the provider or the network path to it stopped responding at all) after a
# sustained burst of requests, then 403s once it came back -- classic
# provider-side throttling/blocking under load, not anything the app was
# doing wrong per item. Bulk enrich has no per-provider rate limit of its
# own (just a flat concurrency=8 semaphore shared across every source), so
# once a provider starts rejecting/dropping connections, every one of those
# 8 concurrent slots kept hammering it in lockstep instead of backing off --
# maximizing exactly the load pattern that trips a provider's own rate
# limiter, and guaranteeing every retry attempt (this run or the next) would
# hit the exact same wall.
_PROVIDER_BACKOFF: dict[int, dict] = {}
_BACKOFF_FAILURE_THRESHOLD = 3
_BACKOFF_BASE_SECONDS = 15.0
_BACKOFF_MAX_SECONDS = 600.0
# Status codes and exception types that indicate the PROVIDER itself is
# throttling/blocking -- as opposed to e.g. a 404 for one missing/removed
# item, which says nothing about the provider's overall health and would
# otherwise trip the same backoff for every other item for no reason.
_BACKOFF_STATUS_CODES = {403, 429, 503}
_BACKOFF_EXCEPTION_TYPES = (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout, httpx.PoolTimeout)


def _provider_backoff_remaining(provider_id: int) -> float:
    state = _PROVIDER_BACKOFF.get(provider_id)
    if not state:
        return 0.0
    return max(0.0, state["until"] - time.time())


def _record_provider_failure(provider_id: int, provider_name: str) -> None:
    state = _PROVIDER_BACKOFF.setdefault(provider_id, {"failures": 0, "until": 0.0})
    state["failures"] += 1
    if state["failures"] >= _BACKOFF_FAILURE_THRESHOLD:
        # Exponential in how many threshold-lengths of failures have piled
        # up, so a provider that keeps failing through one cooldown gets a
        # longer one next time instead of getting hammered again the moment
        # the short cooldown expires.
        tier = state["failures"] // _BACKOFF_FAILURE_THRESHOLD
        delay = min(_BACKOFF_MAX_SECONDS, _BACKOFF_BASE_SECONDS * (2 ** (tier - 1)))
        already_backing_off = _provider_backoff_remaining(provider_id) > 0
        state["until"] = time.time() + delay
        if not already_backing_off:
            logger.warning(
                "[vod_importer] provider=%s looks rate-limited/blocked (%d consecutive failures) -- "
                "backing off enrichment requests to it for %.0fs",
                provider_name, state["failures"], delay,
            )


def _record_provider_success(provider_id: int) -> None:
    state = _PROVIDER_BACKOFF.get(provider_id)
    if state and (state["failures"] or state["until"]):
        logger.info("[vod_importer] provider=%s recovered -- clearing backoff", provider_id)
    _PROVIDER_BACKOFF.pop(provider_id, None)


# Adaptive per-provider concurrency cap, layered on top of the binary
# backoff above -- raised in a 2026-09-04 discussion prompted by a user still
# seeing real provider rate-limiting: the binary backoff only ever goes from
# "full concurrency" to "fully paused", with no middle ground. This narrows a
# provider's own share of the concurrency budget gradually the moment it
# shows trouble (halves it, floor 1), then creeps back up by 1 after a run of
# clean calls -- an AIMD approach, same shape as TCP congestion control, so a
# genuinely-throttled provider settles near whatever concurrency it can
# actually sustain instead of alternating between "wide open" and "fully
# stopped". A healthy provider is never artificially slowed down -- every
# provider starts at _PROVIDER_MAX_CONCURRENCY (today's unrestricted
# behavior) and only narrows in response to an actual failure signal (the
# same _BACKOFF_STATUS_CODES/_BACKOFF_EXCEPTION_TYPES the binary backoff
# already watches for). In-memory only, same as _PROVIDER_BACKOFF -- resets
# on restart, which just means a provider gets to prove itself healthy again
# rather than staying permanently throttled from a stale prior run. This is
# independent of bulk_enrich_all's own `concurrency` semaphore (which caps
# TOTAL in-flight movie/series work across every provider combined) -- this
# caps one specific provider's share of that budget, which the shared
# semaphore alone can't do when several providers' items are interleaved in
# the same run.
_PROVIDER_MIN_CONCURRENCY = 1
_PROVIDER_MAX_CONCURRENCY = 8
_PROVIDER_RAMP_SUCCESSES = 25  # consecutive clean calls at the current cap before nudging it up by 1


class _AdaptiveLimiter:
    def __init__(self) -> None:
        self.cap = _PROVIDER_MAX_CONCURRENCY
        self._in_use = 0
        self._streak = 0
        self._cond = asyncio.Condition()

    async def acquire(self) -> None:
        async with self._cond:
            while self._in_use >= self.cap:
                await self._cond.wait()
            self._in_use += 1

    async def release(self) -> None:
        async with self._cond:
            self._in_use -= 1
            self._cond.notify_all()

    async def note_failure(self) -> None:
        async with self._cond:
            self._streak = 0
            self.cap = max(_PROVIDER_MIN_CONCURRENCY, self.cap // 2)

    async def note_success(self) -> None:
        async with self._cond:
            if self.cap >= _PROVIDER_MAX_CONCURRENCY:
                self._streak = 0
                return
            self._streak += 1
            if self._streak >= _PROVIDER_RAMP_SUCCESSES:
                self.cap += 1
                self._streak = 0
                self._cond.notify_all()  # newly-available slot(s) -- wake any acquire() waiters


_PROVIDER_LIMITERS: dict[int, _AdaptiveLimiter] = {}


def _get_provider_limiter(provider_id: int) -> _AdaptiveLimiter:
    limiter = _PROVIDER_LIMITERS.get(provider_id)
    if limiter is None:
        limiter = _AdaptiveLimiter()
        _PROVIDER_LIMITERS[provider_id] = limiter
    return limiter


# Reused httpx.AsyncClient per provider_id -- opening a brand-new client (TCP
# connect + TLS handshake) for every single _call was real, avoidable
# per-request overhead against a real large catalog making thousands of
# get_vod_info/get_series_info calls in a bulk-enrich run. Pooled clients are
# long-lived (process-lifetime, until evicted below), reusing keep-alive
# connections across calls the same way a browser would.
_PROVIDER_CLIENTS: dict[int, httpx.AsyncClient] = {}
# httpx.AsyncClient.aclose() is a coroutine, so a client can't be closed from
# a sync context (e.g. a provider-deletion route handler) -- queued here and
# drained from the async call path (_call, right before issuing the next
# request) instead.
_CLIENTS_PENDING_CLOSE: list[httpx.AsyncClient] = []


async def _drain_closed_clients() -> None:
    while _CLIENTS_PENDING_CLOSE:
        await _CLIENTS_PENDING_CLOSE.pop().aclose()


async def evict_provider_client(provider_id: int) -> None:
    """Explicit cleanup for a single provider, called when that provider is
    deleted or its connection settings (base_url/username/password/
    custom_user_agent) change -- so a stale pooled client (old credentials/
    headers, or a provider that no longer exists) doesn't keep getting reused
    until an unrelated backoff trip happens to evict it (which might never
    happen for a deleted provider). Also drops the limiter/backoff in-memory
    state, since both are keyed by a provider_id that may now refer to
    nothing, or to a provider under a different identity."""
    client = _PROVIDER_CLIENTS.pop(provider_id, None)
    if client is not None:
        _CLIENTS_PENDING_CLOSE.append(client)
    _PROVIDER_LIMITERS.pop(provider_id, None)
    _PROVIDER_BACKOFF.pop(provider_id, None)
    await _drain_closed_clients()


async def close_all_provider_clients() -> None:
    """Called from main.py's lifespan shutdown so no pooled provider socket/
    TLS session outlives the process, instead of relying on OS process
    teardown to reclaim them."""
    for provider_id in list(_PROVIDER_CLIENTS):
        await evict_provider_client(provider_id)


def _get_provider_client(provider_id: int, headers: dict) -> httpx.AsyncClient:
    client = _PROVIDER_CLIENTS.get(provider_id)
    if client is None:
        # Pool sized to the adaptive limiter's CURRENT cap, not always
        # _PROVIDER_MAX_CONCURRENCY -- a provider that's already been halved
        # down by _AdaptiveLimiter.note_failure() should get a physical pool
        # that actually enforces that narrower ceiling too, otherwise the
        # pool would still allow more concurrent sockets than the logical
        # limiter is granting.
        cap = _PROVIDER_LIMITERS[provider_id].cap if provider_id in _PROVIDER_LIMITERS else _PROVIDER_MAX_CONCURRENCY
        client = httpx.AsyncClient(
            timeout=30.0,
            follow_redirects=True,
            headers=headers,
            limits=httpx.Limits(max_connections=cap, max_keepalive_connections=cap),
        )
        _PROVIDER_CLIENTS[provider_id] = client
    return client


class XCProviderClient:
    def __init__(self, provider: dict):
        self.provider = provider
        self.provider_id = provider.get("id")
        self.provider_name = provider.get("name") or str(self.provider_id)
        self.base_url = provider["base_url"].rstrip("/")
        self.username = provider["username"]
        self.password = provider["password"]
        custom_ua = provider.get("custom_user_agent")
        self.headers = {"User-Agent": custom_ua} if custom_ua else _UPSTREAM_HEADERS

    async def _call(self, action: str | None = None, **params) -> object:
        limiter = None
        if self.provider_id is not None:
            remaining = _provider_backoff_remaining(self.provider_id)
            if remaining > 0:
                raise ProviderBackoffError(
                    f"provider={self.provider_name} is backing off for another {remaining:.0f}s (looked rate-limited/blocked)"
                )
            limiter = _get_provider_limiter(self.provider_id)
            await limiter.acquire()
        query = {"username": self.username, "password": self.password}
        if action:
            query["action"] = action
        query.update(params)
        try:
            try:
                client = (
                    _get_provider_client(self.provider_id, self.headers) if self.provider_id is not None
                    else httpx.AsyncClient(timeout=30.0, follow_redirects=True, headers=self.headers)
                )
                r = await client.get(f"{self.base_url}/player_api.php", params=query)
                r.raise_for_status()
                # r.json() is a synchronous json.loads() under the hood --
                # for a large catalog's bulk get_vod_streams/get_series
                # response (tens of MB, hundreds of thousands of items)
                # that can block the event loop for real time, starving
                # every other in-flight coroutine (including a concurrent
                # sibling call on this same provider -- see
                # import_provider_catalog's movies/series asyncio.gather)
                # of the chance to keep reading their own response off
                # the socket, which can trip THEIR httpx timeout even
                # though nothing is actually wrong with their connection.
                # Confirmed live 2026-09-06: making movies+series import
                # concurrent for a ~240k-item provider (CRX) immediately
                # started failing with opaque timeouts that didn't happen
                # run sequentially -- moving the parse off the loop fixed it.
                result = await asyncio.to_thread(r.json)
            except _BACKOFF_EXCEPTION_TYPES:
                if self.provider_id is not None:
                    _record_provider_failure(self.provider_id, self.provider_name)
                    await limiter.note_failure()
                raise
            except httpx.HTTPStatusError as exc:
                if self.provider_id is not None and exc.response.status_code in _BACKOFF_STATUS_CODES:
                    _record_provider_failure(self.provider_id, self.provider_name)
                    await limiter.note_failure()
                raise
            else:
                if self.provider_id is not None:
                    _record_provider_success(self.provider_id)
                    await limiter.note_success()
                return result
        finally:
            if limiter is not None:
                await limiter.release()
            if _CLIENTS_PENDING_CLOSE:
                await _drain_closed_clients()

    async def auth(self) -> dict:
        return await self._call()

    async def get_vod_categories(self) -> list[dict]:
        return await self._call("get_vod_categories")

    async def get_vod_streams(self) -> list[dict]:
        return await self._call("get_vod_streams")

    async def get_vod_info(self, vod_id: str) -> dict:
        return await self._call("get_vod_info", vod_id=vod_id)

    async def get_series_categories(self) -> list[dict]:
        return await self._call("get_series_categories")

    async def get_series(self) -> list[dict]:
        return await self._call("get_series")

    async def get_series_info(self, series_id: str) -> dict:
        return await self._call("get_series_info", series_id=series_id)


def _loggable_import_result(result):
    """Import results carry per-item id lists for Sync History events; keep
    them out of the log line (thousands of ids on a big catalog)."""
    if not isinstance(result, dict):
        return result
    return {k: (len(v) if k.endswith("_ids") and isinstance(v, list) else v) for k, v in result.items()}


async def _import_movies_for_provider(
    client: "XCProviderClient", provider: dict, provider_id: int,
    category_names: dict[str, str], exclude_categories: list[str], exclude_uncategorized: bool,
    lang: dict, country: list[str], *, saved_exclude_categories: list[str] | None = None,
) -> tuple[dict, int, set[str]]:
    fetch_started = time.time()
    streams = await client.get_vod_streams()
    fetch_elapsed = time.time() - fetch_started
    movie_name_rules = await asyncio.to_thread(vod_db.get_active_rules_for_field, "movie", "name")
    movie_items = []
    skipped_excluded = 0
    saved_excluded = {name.strip() for name in (saved_exclude_categories or []) if name and name.strip()}
    for s in streams:
        category_name = category_names.get(str(s.get("category_id")))
        if ((category_name or "").strip() in saved_excluded) or (
            not (category_name or "").strip() and exclude_uncategorized
        ) or _matches_import_title_exclusion(s.get("name") or "", lang, country):
            skipped_excluded += 1
            continue
        name, year = parse_name_year(s.get("name") or "")
        name = vod_db.apply_rules_to_value(name, movie_name_rules)
        movie_items.append({
            "name": name,
            "year": year,
            "provider_stream_id": str(s["stream_id"]),
            "container_extension": s.get("container_extension") or "mp4",
            "provider_category_name": category_name,
            # The provider's own unstripped name, before parse_name_year and
            # Title & Metadata Rules clean it up -- "4K"/"UHD"-style quality
            # markers commonly live in exactly the prefix those rules are
            # meant to strip, and movies.name is shared across every source
            # of this movie (that's what makes them the same movie), so it
            # can never differentiate between two sources' quality on its
            # own. This is the real per-source signal a quality-based stream
            # priority feature would need (see vod_manager-ghi).
            "raw_name": s.get("name") or "",
            "auto_archive": _should_auto_archive(
                name, category_name, exclude_categories, exclude_uncategorized, lang, country,
                raw_name=s.get("name") or "",
            ),
            # Some providers' bulk get_vod_streams list already includes
            # this (confirmed live 2026-09-05: 3 of 5 real providers) --
            # capturing it lets enrich_movie's TMDB-first fallback kick in
            # from this movie's very first enrichment pass. No genre/cast/
            # plot in this endpoint though (unlike get_series), so nothing
            # else is worth capturing here.
            "tmdb_id": _clean_tmdb_id(s.get("tmdb")),
            # XC movie lists commonly include artwork as stream_icon. Keep
            # compatible panel-specific aliases as fallbacks so a card gets
            # its free catalog poster without a per-title detail request.
            "poster_url": (
                s.get("stream_icon") or s.get("cover") or
                s.get("cover_big") or s.get("movie_image") or None
            ),
            # Some XC panels' bulk movie list already includes a trailer URL
            # under one of these two field names -- captured for free here,
            # same reasoning as poster_url above. See apply_provider_trailers.
            "trailer": s.get("trailer") or s.get("youtube_trailer"),
        })
    db_started = time.time()
    movie_result = await asyncio.to_thread(vod_db.bulk_import_movies, provider_id, movie_items)
    if isinstance(movie_result, dict):
        movie_result["movies_skipped_excluded"] = skipped_excluded
    await asyncio.to_thread(vod_db.apply_provider_trailers, provider_id, "movie", movie_items)
    db_elapsed = time.time() - db_started
    logger.info(
        "[vod_importer] provider=%s movies: %s (fetch=%.2fs db_write=%.2fs items=%d)",
        provider["name"], _loggable_import_result(movie_result), fetch_elapsed, db_elapsed, len(streams),
    )
    # Raw snapshot of every stream_id this provider's catalog actually
    # advertised, kept separate from movie_items (which is filtered by local
    # language/category policy) -- reconcile_provider_catalog_sources needs
    # the unfiltered set so an excluded-by-policy item is never confused
    # with one the provider genuinely stopped advertising.
    return movie_result, len(streams), {str(s["stream_id"]) for s in streams}


async def _import_series_for_provider(
    client: "XCProviderClient", provider: dict, provider_id: int,
    series_category_names: dict[str, str], exclude_categories: list[str], exclude_uncategorized: bool,
    lang: dict, country: list[str], *, saved_exclude_categories: list[str] | None = None,
) -> tuple[dict, int, set[str]]:
    fetch_started = time.time()
    series_list = await client.get_series()
    fetch_elapsed = time.time() - fetch_started
    series_name_rules = await asyncio.to_thread(vod_db.get_active_rules_for_field, "series", "name")
    # Most real XC panels' bulk get_series list already carries the same
    # detail fields enrich_series would otherwise pay a separate
    # get_series_info call per series to fetch (confirmed live 2026-09-05
    # against 5 of 6 real providers: plot, cast, director, genre, cover,
    # rating, tmdb all present). Rules fetched once here, not per item --
    # same reasoning as series_name_rules above, just extended to every
    # field bulk_import_series can now capture for free.
    detail_rules = {
        field: await asyncio.to_thread(vod_db.get_active_rules_for_field, "series", field)
        for field in ("genre", "description", "cast_list", "director")
    }
    series_items = []
    skipped_excluded = 0
    saved_excluded = {name.strip() for name in (saved_exclude_categories or []) if name and name.strip()}
    for s in series_list:
        category_name = series_category_names.get(str(s.get("category_id")))
        if ((category_name or "").strip() in saved_excluded) or (
            not (category_name or "").strip() and exclude_uncategorized
        ) or _matches_import_title_exclusion(s.get("name") or "", lang, country):
            skipped_excluded += 1
            continue
        name, year = parse_name_year(s.get("name") or "")
        name = vod_db.apply_rules_to_value(name, series_name_rules)
        series_items.append({
            "name": name,
            "year": year or _coerce_year(s.get("year")),
            "provider_series_id": str(s["series_id"]),
            "provider_category_name": category_name,
            # See movie_items' identical raw_name field above -- the
            # provider's own unstripped name, before parse_name_year and
            # Title & Metadata Rules clean it up.
            "raw_name": s.get("name") or "",
            "auto_archive": _should_auto_archive(
                name, category_name, exclude_categories, exclude_uncategorized, lang, country,
                raw_name=s.get("name") or "",
            ),
            "_has_detail": True,
            "genre": vod_db.apply_rules_to_value(s.get("genre") or None, detail_rules["genre"]),
            "description": vod_db.apply_rules_to_value(s.get("plot") or None, detail_rules["description"]),
            "cast_list": vod_db.apply_rules_to_value(s.get("cast") or None, detail_rules["cast_list"]),
            "director": vod_db.apply_rules_to_value(s.get("director") or None, detail_rules["director"]),
            "poster_url": s.get("cover") or None,
            "rating": s.get("rating") or None,
            "release_date": s.get("releaseDate") or s.get("release_date") or None,
            # Some providers send this under "tmdb", not "tmdb_id" -- see
            # enrich_series's identical comment for why both need checking.
            "tmdb_id": _clean_tmdb_id(s.get("tmdb")) or _clean_tmdb_id(s.get("tmdb_id")),
            "provider_last_modified": s.get("last_modified") or None,
            # See movie_items' identical trailer field above.
            "trailer": s.get("trailer") or s.get("youtube_trailer"),
        })
    db_started = time.time()
    series_result = await asyncio.to_thread(vod_db.bulk_import_series, provider_id, series_items)
    if isinstance(series_result, dict):
        series_result["series_skipped_excluded"] = skipped_excluded
    await asyncio.to_thread(vod_db.apply_provider_trailers, provider_id, "series", series_items)
    db_elapsed = time.time() - db_started
    logger.info(
        "[vod_importer] provider=%s series: %s (fetch=%.2fs db_write=%.2fs items=%d)",
        provider["name"], _loggable_import_result(series_result), fetch_elapsed, db_elapsed, len(series_list),
    )
    return series_result, len(series_list), {str(s["series_id"]) for s in series_list}


# Imports and enrichment run server-side, so the sidebar needs shared
# runtime state instead of relying on the browser that happened to initiate
# a job -- same in-process/single-instance rationale as _ENRICH_PROGRESS
# above.
_IMPORT_PROGRESS: dict = {
    "running": False, "queued": False, "queue_position": None,
    "provider_id": None, "provider_name": None,
    "started_at": None, "finished_at": None, "error": None,
}
# SQLite has a single writer and catalog preparation itself is expensive --
# this makes periodic and manual XC imports wait their turn rather than
# competing for the writer and starving normal API reads (found live
# 2026-09-15/16: concurrent imports were the dominant source of the
# "database is locked" contention this session's write-lock audit fixed).
_XC_IMPORT_LOCK = asyncio.Lock()
_CPU_SAMPLE: tuple[float, float] | None = None


def get_import_progress() -> dict:
    return dict(_IMPORT_PROGRESS)


def mark_import_queued(provider_id: int, provider_name: str, queue_position: int) -> None:
    """Expose a queued manual import before its worker starts it (see
    vod_routes._manual_import_worker)."""
    _IMPORT_PROGRESS.update({
        "running": False, "queued": True, "queue_position": queue_position,
        "provider_id": provider_id, "provider_name": provider_name,
        "started_at": None, "finished_at": None, "error": None,
    })


def _catalog_sync_summary(result: dict | None) -> dict:
    """Keep Sync History useful without retaining provider payloads or URLs."""
    result = result or {}
    fields = (
        "catalog_changed", "movies_created", "movies_matched", "movies_archived",
        "movies_unarchived", "series_created", "series_matched", "episodes_imported",
        "total", "flagged_for_review", "errors",
    )
    return {field: result[field] for field in fields if field in result}


def _write_catalog_report(operation, *args, **kwargs):
    """Keep a report failure from replacing the import result or exception."""
    try:
        return operation(*args, **kwargs)
    except Exception:
        logger.exception("[vod_importer] Sync History report write failed")
        return None


def mark_import_running(provider_id: int, provider_name: str, provider_type: str = "unknown") -> int | None:
    """Expose a non-XC manual import while its provider adapter is running.

    XC imports update this state inside import_provider_catalog itself.
    Plex/Emby/Jellyfin/DVR imports use different adapters that don't touch
    _IMPORT_PROGRESS at all, so vod_routes._run_provider_catalog_import
    marks their queued -> running transition here instead of leaving the
    sidebar stuck on "queued" for the whole import."""
    _IMPORT_PROGRESS.update({
        "running": True, "queued": False, "queue_position": None,
        "provider_id": provider_id, "provider_name": provider_name,
        "started_at": time.time(), "finished_at": None, "error": None,
    })
    return _write_catalog_report(vod_db.create_catalog_sync_run, provider_id, provider_name, provider_type)


def mark_import_finished(
    provider_id: int, error: str | None = None, *, run_id: int | None = None, result: dict | None = None,
) -> None:
    """Finish a non-XC manual import without clobbering a newer job's state
    (e.g. the queue worker already moved on to the next provider by the
    time this one's cleanup runs)."""
    if _IMPORT_PROGRESS.get("provider_id") == provider_id:
        _IMPORT_PROGRESS.update({
            "running": False, "queued": False, "queue_position": None,
            "finished_at": time.time(), "error": error,
        })
    if run_id is not None:
        _write_catalog_report(vod_db.finish_catalog_sync_run, run_id, summary=_catalog_sync_summary(result), error=error)


async def run_tracked_import(provider_id: int, importer) -> dict:
    """Run a non-XC adapter with the same durable report as XC imports."""
    provider = await asyncio.to_thread(vod_db.get_provider, provider_id)
    provider_name = provider.get("name") if provider else f"provider {provider_id}"
    provider_type = provider.get("provider_type", "unknown") if provider else "unknown"
    run_id = await asyncio.to_thread(mark_import_running, provider_id, provider_name, provider_type)
    try:
        result = await importer(provider_id)
    except Exception as exc:
        await asyncio.to_thread(mark_import_finished, provider_id, type(exc).__name__, run_id=run_id)
        raise
    await asyncio.to_thread(mark_import_finished, provider_id, run_id=run_id, result=result)
    if run_id is not None:
        result["catalog_sync_run_id"] = run_id
    return result


def get_process_cpu_percent() -> float | None:
    """Best-effort CPU use for this container's Python process.

    Linux exposes process CPU time without an extra dependency. The first
    sample establishes a baseline; later status polls return a one-core
    percentage, which can exceed 100 when worker threads are busy."""
    global _CPU_SAMPLE
    try:
        fields = open("/proc/self/stat", encoding="utf-8").read().split()
        cpu_seconds = (int(fields[13]) + int(fields[14])) / os.sysconf("SC_CLK_TCK")
        now = time.monotonic()
        previous = _CPU_SAMPLE
        _CPU_SAMPLE = (now, cpu_seconds)
        if previous is None or now <= previous[0]:
            return None
        return round(100 * (cpu_seconds - previous[1]) / (now - previous[0]), 1)
    except (OSError, ValueError, IndexError):
        return None


async def import_provider_catalog(provider_id: int, *, schedule_enrichment: bool = True) -> dict:
    """Runs one XC catalog import and exposes its lifecycle to the UI (see
    get_import_progress) -- the actual work is _import_provider_catalog_impl,
    unchanged below; this wrapper only tracks start/finish/error state.

    _XC_IMPORT_LOCK serializes concurrent XC imports (periodic refresher +
    a manual queue drain can otherwise overlap) so they queue in-process
    instead of racing SQLite's single writer.

    schedule_enrichment=False (vod_routes' manual-import queue, and
    main.py's catalog refresher looping over several due providers) defers
    the post-import identity reconciliation pass until every provider in
    that batch has landed, instead of firing it once per provider and
    having each new pass compete with the next provider's import for the
    same writer."""
    provider = await asyncio.to_thread(vod_db.get_provider, provider_id)
    async with _XC_IMPORT_LOCK:
        run_id = await asyncio.to_thread(
            _write_catalog_report, vod_db.create_catalog_sync_run,
            provider_id,
            provider.get("name") if provider else f"provider {provider_id}",
            "xc",
        )
        _IMPORT_PROGRESS.update({
            "running": True, "queued": False, "queue_position": None,
            "provider_id": provider_id,
            "provider_name": provider.get("name") if provider else f"provider {provider_id}",
            "started_at": time.time(), "finished_at": None, "error": None,
        })
        try:
            result = await _import_provider_catalog_impl(provider_id)
        except Exception as exc:
            _IMPORT_PROGRESS.update({"running": False, "finished_at": time.time(), "error": type(exc).__name__})
            if run_id is not None:
                await asyncio.to_thread(_write_catalog_report, vod_db.finish_catalog_sync_run, run_id, error=type(exc).__name__)
            raise
        _IMPORT_PROGRESS.update({"running": False, "finished_at": time.time()})
        # The id lists exist only to build the Sync History event rows; keep
        # them out of the result handed back to callers/the API.
        changed_movie_ids = result.pop("changed_movie_ids", [])
        changed_series_ids = result.pop("changed_series_ids", [])
        created_movie_ids = result.pop("created_movie_ids", [])
        created_series_ids = result.pop("created_series_ids", [])
        if run_id is not None:
            await asyncio.to_thread(
                _write_catalog_report, vod_db.record_catalog_sync_events, run_id,
                movie_ids=changed_movie_ids, series_ids=changed_series_ids,
                created_movie_ids=created_movie_ids, created_series_ids=created_series_ids,
                summary=_catalog_sync_summary(result),
            )
            await asyncio.to_thread(_write_catalog_report, vod_db.finish_catalog_sync_run, run_id, summary=_catalog_sync_summary(result))
            result["catalog_sync_run_id"] = run_id
    if schedule_enrichment:
        schedule_known_series_identity_reconciliation()
    return result


_KNOWN_SERIES_IDENTITY_TASK: asyncio.Task | None = None


async def reconcile_known_series_identities(concurrency: int = 8) -> None:
    """Resolve provider-omitted TV years from already-known TMDB IDs.

    This runs separately from provider episode discovery, so it adds no
    per-series provider traffic and does not stamp episode metadata fresh.

    Per-item merge failures inside auto_merge_series_tmdb_collisions are
    already caught there (see auto_merge_series_by_tmdb_batch's docstring),
    but this whole coroutine only ever runs as a fire-and-forget
    asyncio.create_task (see schedule_known_series_identity_reconciliation)
    with nothing else in the app ever awaiting or inspecting it -- an
    exception that somehow still escapes (list_known_series_missing_year,
    apply_series_tmdb_identity_batch, or a bug in a future change) would
    otherwise vanish into Python's default "Task exception was never
    retrieved" handler, which only logs when the task object itself is
    later garbage-collected (i.e. whenever the next import happens to
    replace it) -- easy to miss entirely in production. Caught and logged
    loudly here instead, found live 2026-09-16 while diagnosing exactly
    this silence."""
    try:
        await _reconcile_known_series_identities_impl(concurrency)
    except Exception:
        logger.exception("[reconcile_known_series_identities] pass failed")


async def _reconcile_known_series_identities_impl(concurrency: int) -> None:
    pending = await asyncio.to_thread(vod_db.list_known_series_missing_year)
    by_tmdb_id: dict[str, list[int]] = {}
    for series in pending:
        by_tmdb_id.setdefault(str(series["tmdb_id"]), []).append(series["id"])
    queue: asyncio.Queue[str] = asyncio.Queue()
    for tmdb_id in by_tmdb_id:
        queue.put_nowait(tmdb_id)
    resolved: list[dict] = []

    async def worker() -> None:
        while True:
            try:
                tmdb_id = queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            try:
                detail = await tmdb_sync.get_tv_identity(tmdb_id)
            except tmdb_sync.TmdbNotFoundError:
                # See enrich_movie's identical handling -- a confirmed-bad
                # stored id, surfaced in the Incorrect TMDB ID review queue
                # for every series sharing it, not just silently skipped.
                # Per-item try/except (same reasoning as
                # _enrich_one_series_source's record_series_source_failure
                # guard): this write can still occasionally hit 'database is
                # locked' under sustained heavy load, and one id's failure
                # here shouldn't take down every other worker/id still being
                # processed by this same reconciliation pass.
                for series_id in by_tmdb_id[tmdb_id]:
                    try:
                        await asyncio.to_thread(vod_db.record_tmdb_lookup_failure, "series", series_id, tmdb_id)
                    except Exception:
                        logger.exception(
                            "[reconcile_known_series_identities] failed to record tmdb lookup failure "
                            "for series_id=%s tmdb_id=%s", series_id, tmdb_id,
                        )
                continue
            if not detail:
                continue
            name_rules = await asyncio.to_thread(vod_db.get_active_rules_for_field, "series", "name")
            fields = {
                "name": vod_db.apply_rules_to_value(detail["name"], name_rules),
                "year": detail["year"],
                "needs_year_review": 0,
            }
            if detail.get("content_rating"):
                fields["content_rating"] = detail["content_rating"]
            for series_id in by_tmdb_id[tmdb_id]:
                resolved.append({"series_id": series_id, "fields": fields})
                await asyncio.to_thread(vod_db.clear_tmdb_lookup_failure, "series", series_id)

    await asyncio.gather(*(worker() for _ in range(min(max(1, concurrency), len(by_tmdb_id) or 1))))
    await asyncio.to_thread(vod_db.apply_series_tmdb_identity_batch, resolved)
    await asyncio.to_thread(vod_db.auto_merge_series_tmdb_collisions)


def schedule_known_series_identity_reconciliation() -> bool:
    """Run one background provider-free identity pass after an import."""
    global _KNOWN_SERIES_IDENTITY_TASK
    if _KNOWN_SERIES_IDENTITY_TASK and not _KNOWN_SERIES_IDENTITY_TASK.done():
        return False
    _KNOWN_SERIES_IDENTITY_TASK = asyncio.create_task(reconcile_known_series_identities())
    return True


async def _import_provider_catalog_impl(provider_id: int) -> dict:
    provider = await asyncio.to_thread(vod_db.get_provider, provider_id)
    if not provider:
        raise ValueError(f"provider {provider_id} not found")

    client = XCProviderClient(provider)

    exclude_categories = provider.get("import_exclude_categories") or []
    # Only saved exclusions are omitted from import. archive_new_categories
    # extends the run-time archive list below, but its items must remain stored
    # (archived) until the user decides what to do with the new category.
    saved_exclude_categories = list(exclude_categories)
    exclude_uncategorized = bool(provider.get("import_exclude_uncategorized"))

    # Stripped for the same reason vod_routes.get_provider_available_categories
    # strips (GH#4 reopened): provider_exclude_categories is saved trimmed
    # (vod_db.set_provider_import_exclude_categories), so an untrimmed name
    # here would never match its own saved exclusion below -- a category
    # with stray whitespace in its provider-reported name could never
    # actually be excluded, no matter how many times it was re-selected.
    categories = await client.get_vod_categories()
    category_names = {str(c["category_id"]): (c.get("category_name") or "").strip() for c in categories}

    series_categories = await client.get_series_categories()
    series_category_names = {str(c["category_id"]): (c.get("category_name") or "").strip() for c in series_categories}

    # GH issue #5: archive a category the moment it's first seen on this
    # provider, same as Dispatcharr's own "auto-archive newly discovered VOD
    # provider categories" behavior, instead of it landing in the library
    # fully visible until an admin notices and hand-adds it to
    # import_exclude_categories. known_import_categories is always
    # refreshed below regardless of the setting, so turning this on later
    # never retroactively archives the whole existing category list.
    seen_category_names = {n for n in category_names.values() if n} | {n for n in series_category_names.values() if n}
    # Newly discovered categories are remembered in auto_archived_categories:
    # known_import_categories is updated below in this same run, so a run-only
    # archive let the category's content come back active on the next import.
    # Skipped on a provider's first import (nothing known yet), otherwise
    # every category would be archived. Turning the setting off stops
    # applying the list, so that content un-archives on the next import.
    known_categories = set(provider.get("known_import_categories") or [])
    if provider.get("archive_new_categories"):
        auto_archived = set(provider.get("auto_archived_categories") or [])
        new_categories = (seen_category_names - known_categories - auto_archived) if known_categories else set()
        if new_categories:
            auto_archived |= new_categories
            await asyncio.to_thread(vod_db.set_provider_auto_archived_categories, provider_id, sorted(auto_archived))
            logger.info("[vod_importer] provider=%s auto-archiving %d newly discovered categor(y/ies): %s",
                        provider["name"], len(new_categories), ", ".join(sorted(new_categories)))
        exclude_categories = list(exclude_categories) + sorted(auto_archived - set(exclude_categories))
    await asyncio.to_thread(
        vod_db.set_provider_known_import_categories, provider_id,
        sorted(seen_category_names | set(provider.get("known_import_categories") or [])),
    )

    # Tried running these two concurrently via asyncio.gather (2026-09-06,
    # CRX live test): it fetches both bulk lists in parallel fine, but
    # bulk_import_movies/series each run in their own asyncio.to_thread
    # worker thread and both hammer the same vod_db._WRITE_LOCK -- a plain
    # threading.RLock with no fairness guarantee. Confirmed live: series'
    # thread kept winning the lock and starved movies out completely for
    # 25+ minutes straight on a real ~240k-item catalog, worse than just
    # running them sequentially (which never contends with itself at all).
    # Reverted to sequential; the real fix would be giving movies and
    # series their own separate locks (they touch entirely different
    # tables) rather than trying to make one shared lock fair -- not worth
    # the added complexity unless this import path is ever shown to be a
    # real bottleneck for someone.
    # Fetched once per provider-import call, not once per catalog item -- see
    # _should_auto_archive's docstring for why (a disk read + JSON parse
    # repeated ~274,600 times in a real large-catalog import cycle).
    lang = config.get_import_language_exclusion()
    country = config.get_import_country_exclusion()

    movie_result, streams_total, seen_movie_stream_ids = await _import_movies_for_provider(
        client, provider, provider_id, category_names, exclude_categories, exclude_uncategorized, lang, country,
        saved_exclude_categories=saved_exclude_categories,
    )
    series_result, series_total, seen_series_ids = await _import_series_for_provider(
        client, provider, provider_id, series_category_names, exclude_categories, exclude_uncategorized, lang, country,
        saved_exclude_categories=saved_exclude_categories,
    )

    await asyncio.to_thread(vod_db.set_provider_import_totals, provider_id, streams_total, series_total)

    # Both list calls above completed successfully, so these are
    # authoritative full-catalog snapshots -- safe to remove only this
    # provider's source rows that are no longer advertised (canonical
    # movies/series survive whenever another provider still has a source).
    # Done before post-import enrichment so a stale source can't be picked
    # as fallback work. If either call above had raised, we'd never reach
    # here at all -- a provider outage (failed fetch) can't masquerade as
    # "every title got removed".
    reconcile_result = await asyncio.to_thread(
        vod_db.reconcile_provider_catalog_sources,
        provider_id,
        seen_movie_stream_ids=seen_movie_stream_ids,
        seen_series_ids=seen_series_ids,
    )
    if any(reconcile_result.values()):
        logger.info(
            "[vod_importer] provider=%s reconciled %d stale movie source(s), %d stale series source(s), %d stale episode source(s)",
            provider["name"],
            reconcile_result["movie_sources_removed"],
            reconcile_result["series_sources_removed"],
            reconcile_result["episode_sources_removed"],
        )

    # A successful catalog pass is a safe opportunity to remove any legacy
    # rows with neither a provider source nor a playable episode source
    # (ported from knmplace's fork) -- catches whatever slips through the
    # choke points above (a bug elsewhere, a manual DB edit, an upgrade from
    # before series_sources existed) instead of leaving it to sit until
    # someone runs the Orphan Checker by hand.
    orphan_result = await asyncio.to_thread(vod_db.purge_orphans)
    if orphan_result["series_deleted"] or orphan_result["movies_deleted"] or orphan_result["episodes_deleted"]:
        logger.info(
            "[vod_importer] provider=%s purged %d source-less series, %d movie(s), %d episode(s)",
            provider["name"], orphan_result["series_deleted"], orphan_result["movies_deleted"], orphan_result["episodes_deleted"],
        )

    if provider.get("auto_create_categories"):
        try:
            created = await asyncio.to_thread(
                _auto_create_categories_from_provider,
                set(category_names.values()), "movie", exclude_categories,
            ) + await asyncio.to_thread(
                _auto_create_categories_from_provider,
                set(series_category_names.values()), "series", exclude_categories,
            )
            if created:
                logger.info("[vod_importer] provider=%s auto-created %d categor(y/ies) from its own category list", provider["name"], created)
        except Exception as exc:
            logger.warning("[vod_importer] provider=%s auto-create-categories failed: %s", provider["name"], exc)

    # Catch-up companion to the auto-merge language gate (see
    # vod_db.archive_disabled_language_content's docstring) -- runs on every
    # import so a legacy disabled-language backlog (or content that only just
    # lost its only enabled-language source, e.g. after narrowing Enabled
    # Playback Languages) gets flagged for review without a separate manual
    # step. Not scoped to this provider_id -- it evaluates every movie/series
    # row's source languages regardless of which provider(s) they came from.
    archive_result = await asyncio.to_thread(vod_db.archive_disabled_language_content)
    if archive_result["movies_archived"] or archive_result["series_archived"]:
        logger.info(
            "[vod_importer] archived %d movie(s)/%d series with no source in an enabled language",
            archive_result["movies_archived"], archive_result["series_archived"],
        )

    # Companion cleanup to _should_auto_archive: deletes rows that are
    # currently auto-archived (review_excluded=1, review_excluded_manual=0)
    # but ALSO still match a currently-active provider category/language
    # exclusion rule -- e.g. a category a provider used to expose got added
    # to that provider's import-exclude-categories list after the content
    # was already imported+archived under the old rule set. Not scoped to
    # this provider_id -- evaluates every archived row against every
    # currently-configured provider's exclusion rules, same as
    # archive_disabled_language_content above. Ported from knmplace's fork;
    # see vod_db.purge_excluded_archived_content's docstring for why this
    # still applies even though we haven't ported his bigger "skip at
    # import" behavior change.
    provider_exclusions = {
        p["id"]: (p.get("import_exclude_categories") or [], bool(p.get("import_exclude_uncategorized")))
        for p in vod_db.list_providers()
        if p.get("import_exclude_categories") or p.get("import_exclude_uncategorized")
    }
    if provider_exclusions:
        purge_lang = {
            "enabled_languages": config.get_enabled_languages(),
            "exclude_non_latin": config.get_import_language_exclusion()["exclude_non_latin"],
        }
        purge_result = await asyncio.to_thread(
            vod_db.purge_excluded_archived_content, provider_exclusions, purge_lang,
        )
        if purge_result["movies_deleted"] or purge_result["series_deleted"]:
            logger.info(
                "[vod_importer] purged %d movie(s)/%d series matching an active import-exclusion rule",
                purge_result["movies_deleted"], purge_result["series_deleted"],
            )

    return {
        "provider": provider["name"],
        "movie_categories": len(categories),
        "series_categories": len(series_categories),
        **movie_result,
        **series_result,
    }


def _auto_create_categories_from_provider(category_names: set[str | None], content_type: str, exclude_categories: list[str]) -> int:
    """User request (Discord, KNM [BEES]/sjsteve, 2026-07-29): "the option at
    the provider connection to enable recreating the categories on import."
    Opt-in per provider (providers.auto_create_categories, default off).

    One VOD Manager smart category per distinct provider category name seen
    this import, matched via the provider_category rule field (see
    vod_db._SMART_CATEGORY_FIELDS) rather than scoped to just this one
    provider -- if two providers both have a category literally named
    "Comedy", they share the one VOD Manager "Comedy" category rather than
    creating "Comedy" and "Comedy (2)". upsert_category is itself an upsert
    keyed on (name, content_type), so re-running this on every import is a
    correct no-op for a category that already exists -- this only ever
    creates what's missing, never duplicates or overwrites an admin's own
    edits to an already-existing category with the same name.

    Evaluated immediately (not left for the next scheduled sweep) so the
    category shows real content right after the import that created it,
    same "auto-run on create" principle as vod_routes.upsert_category."""
    import json
    created = 0
    for name in category_names:
        name = (name or "").strip()
        if not name or name in exclude_categories:
            continue
        # Real bug caught live 2026-07-29, before this ever ran against real
        # data: upsert_category is a plain upsert that OVERWRITES rule_json
        # unconditionally on an existing row -- calling it here for a
        # category name that already exists (e.g. a user's own hand-built
        # "Music" category matched on genre) would have silently clobbered
        # their rule with this provider_category one. Skip entirely for an
        # existing category instead -- this only ever creates what's
        # missing, exactly as the module docstring always claimed but the
        # code didn't actually do until this fix.
        if vod_db.get_category_by_name(name, content_type):
            continue
        # Real race condition caught live 2026-07-29: the get_category_by_name
        # check above and upsert_category's own INSERT aren't atomic --
        # nothing here is unusual about that in isolation, except this
        # feature makes the SAME category name being auto-created from TWO
        # PROVIDERS AT ONCE a routine occurrence (e.g. the periodic catalog
        # refresher importing several providers back to back, more than one
        # with a "Comedy" category, or just two providers happening to
        # finish their own import right on top of each other) -- ordinary
        # sqlite3.IntegrityError on categories.name's UNIQUE constraint when
        # that happens, not exceptional. Catching it here and falling
        # through to re-fetch + evaluate (rather than letting it propagate
        # and abort every category still left in this loop) is what makes
        # this correct under real concurrent imports, not just a single one.
        try:
            category_id = vod_db.upsert_category(
                name, content_type, is_smart=True,
                rule_json=json.dumps({"match": "all", "conditions": [{"field": "provider_category", "op": "equals", "value": name}]}),
            )
            created += 1
        except sqlite3.IntegrityError:
            existing = vod_db.get_category_by_name(name, content_type)
            if not existing:
                # Lost the race in a way that isn't "someone else just made
                # it" (e.g. a genuinely different constraint) -- skip this
                # one name rather than crash the rest of the batch.
                logger.warning("[vod_importer] auto-create-categories: could not create or find %r (%s)", name, content_type)
                continue
            category_id = existing["id"]
        except sqlite3.OperationalError as exc:
            # Same reasoning as bulk_import_movies's own lock-retry handling
            # -- real concurrent-import contention observed live 2026-07-29
            # (heavy "database is locked" activity during simultaneous
            # imports). One category failing to create this pass isn't fatal
            # to the rest of the batch or the import itself; it'll pick up
            # on the next import/sweep.
            logger.warning("[vod_importer] auto-create-categories: %r (%s) hit %s, will retry next pass", name, content_type, exc)
            continue
        try:
            vod_db.evaluate_smart_category(category_id)
        except Exception as exc:
            logger.warning("[vod_importer] auto-created category=%s evaluate failed: %s", category_id, exc)
    return created


def _apply_field_rules(content_type: str, fields: dict) -> dict:
    """Applies each field's active metadata_rules (regex find/replace) to the
    freshly-fetched enrichment value before it's persisted."""
    result = {}
    for field, value in fields.items():
        rules = vod_db.get_active_rules_for_field(content_type, field)
        result[field] = vod_db.apply_rules_to_value(value, rules)
    return result


# ── dedicated threads for bulk enrichment ────────────────────────────────────
# A bulk run puts up to 16 enrich chains in flight, and on a big catalog most titles take a fast path (already fresh,
# inactive provider, ...) made only of short database calls. Through the event loop's shared thread pool those calls
# kept every worker busy and every other request (the API's own to_thread calls) waited behind them: a downloads
# status poll took 32 s to over a minute (vod_manager-051). Calls made while a bulk run is working on a title go to
# this small private pool instead; everything else, an on-demand enrich included, is unchanged.
_ENRICH_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="bulk-enrich")
_in_bulk_enrich: contextvars.ContextVar[bool] = contextvars.ContextVar("in_bulk_enrich", default=False)


async def _to_thread(fn, /, *args, **kwargs):
    """asyncio.to_thread, except inside a bulk enrich run, where it uses _ENRICH_POOL."""
    if not _in_bulk_enrich.get():
        return await asyncio.to_thread(fn, *args, **kwargs)
    return await asyncio.get_running_loop().run_in_executor(_ENRICH_POOL, functools.partial(fn, *args, **kwargs))


async def _write_movie_enrichment(
    write_queue: "asyncio.Queue | None", movie_id: int, fields: dict,
    source_id: int | None = None, bitrate: int | None = None,
) -> None:
    """Persists one movie's enrichment fields (+ optional per-source bitrate).
    With no write_queue (on-demand single-item enrich, the common low-
    concurrency case), writes immediately via the old direct calls. With a
    write_queue (bulk_enrich_all), enqueues onto the one run-wide global
    writer task instead (see _run_global_writer) so this movie's write never
    independently contends for vod_db._WRITE_LOCK against every other
    concurrently-enriching movie/series -- the batching that fixes
    "database is locked" under bulk_enrich_all's concurrency=8."""
    if write_queue is None:
        await _to_thread(vod_db.set_movie_enrichment, movie_id, **fields)
        if source_id is not None and bitrate is not None:
            await _to_thread(vod_db.set_movie_source_bitrate, source_id, bitrate)
        return
    done = asyncio.Event()
    await write_queue.put({
        "kind": "movie",
        "items": [{"movie_id": movie_id, "fields": fields, "source_id": source_id, "bitrate": bitrate}],
        "done": done,
    })
    await done.wait()


async def enrich_movie(movie_id: int, *, force: bool = False, write_queue: "asyncio.Queue | None" = None) -> bool:
    """Fetch get_vod_info for this movie's best source and persist detail
    fields. Returns False without a network call if already fresh (unless
    force=True) — the on-demand-and-cache pattern from the module docstring.

    write_queue: see _write_movie_enrichment's docstring -- passed through by
    bulk_enrich_all, left None for on-demand single-item enrich."""
    if not force and not await _to_thread(vod_db.movie_needs_enrichment, movie_id):
        return False

    sources = await _to_thread(vod_db.list_movie_sources, movie_id)
    if not sources:
        return False
    source = sources[0]  # active providers sort first
    if not source.get("provider_is_active", 1):
        return False  # only deactivated providers carry it: don't call their API (7rc)
    provider = await _to_thread(vod_db.get_provider, source["provider_id"])
    if not provider:
        return False

    if provider.get("provider_type") == "plex":
        # Plex's library listing already hands back full detail at import
        # time (see plex_importer.py) — nothing more to lazily fetch here,
        # just refresh the TTL stamp so the scheduler leaves it alone.
        await _to_thread(vod_db.set_movie_enrichment, movie_id)
        return True

    if provider.get("provider_type") in ("emby", "jellyfin"):
        # Emby/Jellyfin's library listing already hands back everything
        # except People (see emby_vod_client.list_movies's docstring for why
        # that field is excluded from the bulk import) -- so this is the one
        # thing left to lazily backfill here, one item at a time instead of
        # for the whole library up front.
        async with emby_vod_client.EmbyVodClient(provider) as client:
            item = await client.get_movie_people(source["provider_stream_id"])
        fields = emby_vod_client.extract_common_fields(item)
        await _to_thread(
            vod_db.set_movie_enrichment, movie_id,
            **_apply_field_rules("movie", {
                "director": fields["director"],
                "cast_list": fields["cast_list"],
            }),
        )
        return True

    # If this movie already carries a confirmed tmdb_id (set by a previous
    # provider enrichment, or backfilled via Duplicate Finder's merge flow),
    # prefer TMDB directly over the provider -- same detail fields, but
    # against TMDB's own rate limit instead of this provider account's,
    # which is what bulk_enrich_all's backoff/adaptive-concurrency machinery
    # exists to protect. Only bitrate is skipped this way, since that's
    # per-SOURCE and only the provider's get_vod_info call can supply it.
    movie_row = await _to_thread(vod_db.get_movie, movie_id)
    existing_tmdb_id = movie_row.get("tmdb_id") if movie_row else None
    if existing_tmdb_id:
        try:
            tmdb_detail = await tmdb_sync.get_movie_full_details(existing_tmdb_id)
        except tmdb_sync.TmdbNotFoundError:
            # A confirmed-bad stored id (TMDB itself says it no longer
            # exists) -- distinct from "lookup failed" below (no key, bad
            # network, TMDB down), which is silently retryable. Surfaced in
            # the Incorrect TMDB ID review queue instead of just falling
            # through to the provider forever.
            #
            # Best-effort like _enrich_one_series_source's identical
            # record_series_source_failure guard: this bookkeeping write is
            # already _WRITE_LOCK-protected but can still occasionally hit
            # 'database is locked' under sustained heavy load, and that
            # secondary failure shouldn't crash the whole enrich call over a
            # missed queue entry -- the confirmed-bad id is still handled
            # correctly below (tmdb_detail=None), just not logged to the
            # review queue this one time.
            try:
                await _to_thread(vod_db.record_tmdb_lookup_failure, "movie", movie_id, existing_tmdb_id)
            except Exception:
                logger.exception(
                    "[enrich_movie] failed to record tmdb lookup failure for movie_id=%s tmdb_id=%s",
                    movie_id, existing_tmdb_id,
                )
            tmdb_detail = None
        else:
            if tmdb_detail:
                await _to_thread(vod_db.clear_tmdb_lookup_failure, "movie", movie_id)
        if tmdb_detail:
            name_fields = {}
            if tmdb_detail.get("name"):
                name_rules = await _to_thread(vod_db.get_active_rules_for_field, "movie", "name")
                name_fields["name"] = vod_db.apply_rules_to_value(tmdb_detail["name"], name_rules)
            await _write_movie_enrichment(write_queue, movie_id, {
                **name_fields,
                **_apply_field_rules("movie", {
                    "genre": tmdb_detail.get("genre"),
                    "description": tmdb_detail.get("description"),
                    "cast_list": tmdb_detail.get("cast_list"),
                    "director": tmdb_detail.get("director"),
                    "country": tmdb_detail.get("country"),
                }),
                "tmdb_id": existing_tmdb_id,
                "poster_url": tmdb_detail.get("poster_url"),
                "duration_secs": tmdb_detail.get("duration_secs"),
                "rating": tmdb_detail.get("rating"),
                "release_date": tmdb_detail.get("release_date"),
                "content_rating": tmdb_detail.get("content_rating"),
            })
            await _to_thread(vod_db.auto_merge_movie_by_tmdb, movie_id)
            return True
        # TMDB lookup failed (no API key configured, bad id, TMDB down) --
        # fall through to the provider so this movie still gets enriched.

    if provider.get("provider_type") == "library":
        # A folder of files has no get_vod_info to ask -- reaching here means
        # this movie has no tmdb_id (unmatched/ambiguous) or the TMDB lookup
        # above failed. Stamp the TTL so it is retried later rather than every
        # scheduler pass, and never fall through to the XC client below (a
        # library's base_url is a filesystem path, not a server).
        await _to_thread(vod_db.set_movie_enrichment, movie_id)
        return True

    client = XCProviderClient(provider)

    info = _as_dict(await client.get_vod_info(source["provider_stream_id"]))
    detail = _as_dict(info.get("info"))

    # Overwriting name with the provider's own clean title (e.g. "L.A.
    # Confidential (1997)" instead of the raw imported filename "123.L.A.
    # Confidential.1997") is only safe as of 2026-07-29's bulk_import_movies
    # rewrite: re-imports now match primarily by movie_sources.
    # (provider_id, provider_stream_id), not by re-deriving identity from
    # (name, year) every pass -- so changing name here no longer risks the
    # next scheduled refresh failing to find this row and creating a
    # duplicate. Applies the same user-configured title cleanup rules
    # (Title & Metadata Rules) that a fresh import already runs the name
    # through, so e.g. a "4K:" prefix-strip rule still applies here too.
    name_fields = {}
    if detail.get("name"):
        name_rules = await _to_thread(vod_db.get_active_rules_for_field, "movie", "name")
        name_fields["name"] = vod_db.apply_rules_to_value(detail["name"], name_rules)

    # bitrate is per-SOURCE (see vod_db.set_movie_source_bitrate's docstring),
    # not per-movie -- this get_vod_info call was made against this specific
    # source, so it's the only one this bitrate value is actually true for.
    bitrate = _coerce_int(detail.get("bitrate"))
    await _write_movie_enrichment(
        write_queue, movie_id,
        {
            **name_fields,
            **_apply_field_rules("movie", {
                "genre": detail.get("genre") or None,
                "description": detail.get("plot") or detail.get("description") or None,
                "cast_list": detail.get("cast") or detail.get("actors") or None,
                "director": detail.get("director") or None,
                "country": detail.get("country") or None,
            }),
            "tmdb_id": _clean_tmdb_id(detail.get("tmdb_id")),
            "poster_url": detail.get("cover_big") or detail.get("movie_image") or None,
            "duration_secs": detail.get("duration_secs") or None,
            # rating/release_date not run through _apply_field_rules -- those
            # regex find/replace rules exist for cleaning up freeform text
            # (titles, descriptions), not for a numeric rating or an ISO date.
            "rating": detail.get("rating") or None,
            "release_date": detail.get("releasedate") or None,
        },
        source_id=source["id"], bitrate=bitrate,
    )
    await _to_thread(vod_db.auto_merge_movie_by_tmdb, movie_id)
    return True


async def enrich_series(series_id: int, *, force: bool = False, write_queue: "asyncio.Queue | None" = None) -> dict:
    """Fetch get_series_info -- this is the only source of episodes (most
    real XC panels' bulk get_series list already carries full series detail,
    see bulk_import_series, but never episodes), so this call is
    load-bearing even for a series whose detail fields are already fresh
    from the last bulk import. series_needs_enrichment gates the overall
    "is it worth touching this series at all" decision on the primary
    provider's own last_modified where available, not a blind TTL -- see its
    docstring -- so this mostly only actually runs for a series that's
    genuinely new or has reported a change.

    True multi-provider failover: a series can now be recorded against
    several providers at once via series_sources (see bulk_import_series),
    mirroring how movie_sources already lets one movie carry several
    playable sources. This loops over every one of them -- not just the
    legacy import_provider_id "primary" -- calling get_series_info on each
    and writing episode_sources rows per provider per episode via the
    unchanged add_episode_source (its ON CONFLICT upsert already handles
    the same episode being reported by multiple providers correctly). Each
    source is skipped once its own episodes_last_enriched_at is fresh
    (series_source_needs_enrichment) unless force is set. A source whose
    get_series_info call fails gets consecutive_failures/last_failed_at
    bumped instead of being retried every single pass forever, but never
    blocks the other sources for this series from being tried.

    Returns {"fetched": bool, "reason": str | None} rather than a bare bool
    -- every False outcome used to look identical (nothing happened, no
    error), which meant a real problem (the provider this series was
    imported from got deleted since) was indistinguishable from "already up
    to date, nothing to do" from the caller's side. fetched=True here means
    "at least one source was actually attempted", not "every source
    succeeded" -- individual per-source failures are tracked on their own
    series_sources rows, not surfaced through this return value.

    Every vod_db call in here (and in enrich_movie above) is offloaded via
    asyncio.to_thread — these are plain synchronous sqlite3 calls, and
    calling them directly on the event loop thread means any lock
    contention (very real: bulk_enrich_all runs 8 of these concurrently
    against the same db file) freezes the ENTIRE process, including
    unrelated concurrent work like a video stream relay. That's what was
    causing playback to stall mid-stream even though the network path to
    the source was fine."""
    if not force and not await _to_thread(vod_db.series_needs_enrichment, series_id):
        return {"fetched": False, "reason": "already up to date"}

    series = await _to_thread(vod_db.get_series, series_id)
    if not series:
        return {"fetched": False, "reason": "series not found"}

    sources = await _to_thread(vod_db.list_series_sources, series_id)
    if not sources:
        return {"fetched": False, "reason": "no source provider recorded for this series"}
    sources = [s for s in sources if s.get("provider_is_active", 1)]
    if not sources:
        return {"fetched": False, "reason": "every provider carrying this series is inactive"}

    # Detail metadata (genre/description/tmdb_id/etc) is only ever written
    # from the FIRST source below that's actually XC and actually fetched --
    # every provider is describing the same series, so there's no benefit to
    # (and real risk of flip-flopping fields from) applying it more than
    # once per call. Plex sources never reach this point needing detail
    # (see the Plex branch inside the loop), so this only ever fires for the
    # first successfully-fetched XC source.
    any_fetched = False
    all_unchanged = True
    last_reason = "already up to date"

    for source in sources:
        # The series-level gate above already passed (or this is a forced run),
        # so this series is due: every source is refetched, not only
        # never-fetched ones.
        outcome = await _enrich_one_series_source(
            series_id, series, source, force=force, series_due=True, write_queue=write_queue,
        )
        if outcome["fetched"]:
            any_fetched = True
            all_unchanged = all_unchanged and outcome.get("unchanged", True)
        else:
            last_reason = outcome["reason"]

    if not any_fetched:
        return {"fetched": False, "reason": last_reason}

    await _to_thread(vod_db.set_series_enrich_stable, series_id, all_unchanged)
    return {"fetched": True, "reason": None}


async def _enrich_one_series_source(
    series_id: int, series: dict, source: dict, *, force: bool = False, series_due: bool = False,
    write_queue: "asyncio.Queue | None" = None, episodes_only: bool = False,
    raise_on_backoff: bool = False,
) -> dict:
    """Fetches and persists exactly ONE series_sources row's episodes/detail.
    Extracted from enrich_series's loop body so each provider's source is
    tried/failed independently. Returns {"fetched": bool, "reason": str | None}.

    write_queue: see _write_movie_enrichment's docstring -- same reasoning,
    applied to this source's whole episode batch (one queued write instead of
    one add_episode + add_episode_source + set_episode_source_bitrate call
    PER EPISODE, each independently lock-contending under bulk_enrich_all)."""
    if not force and not await _to_thread(vod_db.series_source_needs_enrichment, source, series_due):
        return {"fetched": False, "reason": "already up to date"}

    provider = await _to_thread(vod_db.get_provider, source["provider_id"])
    if not provider:
        return {"fetched": False, "reason": "a provider this series was imported from no longer exists"}

    if provider.get("provider_type") == "plex":
        # Same reasoning as enrich_movie: Plex already gave us full detail
        # and every episode at import time (plex_importer.py) — episodes
        # aren't lazily discovered here the way XC's are.
        await _to_thread(
            vod_db.set_series_source_enrichment, series_id, source["provider_id"], source["provider_series_id"],
        )
        return {"fetched": True, "reason": None}

    if provider.get("provider_type") == "library":
        # Episodes came from the files themselves at import time; what's left
        # is TMDB's series detail and real episode titles (a folder has no
        # get_series_info to call -- and its base_url is a path, so the XC
        # client below must never be reached). Best-effort: a TMDB miss just
        # leaves placeholders and is retried on the next TTL pass.
        tmdb_id = series.get("tmdb_id")
        if tmdb_id:
            try:
                detail = await tmdb_sync.get_series_full_details(str(tmdb_id))
                if detail:
                    await _to_thread(vod_db.set_series_enrichment, series_id, **_apply_field_rules("series", {
                        k: detail.get(k) for k in ("genre", "description", "cast_list")
                    }), poster_url=detail.get("poster_url"), rating=detail.get("rating"),
                        release_date=detail.get("release_date"))
                eps = await tmdb_sync.get_series_episode_list_cached(str(tmdb_id))
                names = {(e["season_number"], e["episode_number"]): e["name"] for e in eps if e.get("name")}
                if names:
                    await _to_thread(vod_db.fill_placeholder_episode_names, series_id, names)
                # KNM: 2026-11-12 -- air dates from the list just fetched (no extra TMDB call).
                dates = {(e["season_number"], e["episode_number"]): e.get("air_date") for e in eps if e.get("air_date")}
                if dates:
                    await _to_thread(vod_db.fill_episode_air_dates, series_id, dates)
                stills = {(e["season_number"], e["episode_number"]): e.get("still_path") for e in eps if e.get("still_path")}
                if stills:
                    await _to_thread(vod_db.fill_episode_stills, series_id, stills)
            except Exception:
                logger.warning("[_enrich_one_series_source] TMDB enrichment failed for library series_id=%s", series_id, exc_info=True)
        await _to_thread(
            vod_db.set_series_source_enrichment, series_id, source["provider_id"], source["provider_series_id"],
        )
        return {"fetched": True, "reason": None}

    client = XCProviderClient(provider)
    try:
        info = _as_dict(await client.get_series_info(str(source["provider_series_id"])))
    except ProviderBackoffError as exc:
        if raise_on_backoff:
            raise
        try:
            await _to_thread(
                vod_db.record_series_source_failure, series_id, source["provider_id"], source["provider_series_id"],
            )
        except Exception:
            logger.exception("[_enrich_one_series_source] failed to record backoff for series_id=%s", series_id)
        return {"fetched": False, "reason": str(exc), "backoff": True}
    except Exception:
        # Found live 2026-09-16: record_series_source_failure is already
        # _WRITE_LOCK-protected, but under sustained heavy concurrent write
        # load it can still occasionally hit 'database is locked' itself
        # (the same residual risk documented on _WRITE_LOCK's own
        # definition) -- that secondary failure, raised while already
        # handling the provider's own failure, wasn't caught, so it crashed
        # the whole /enrich/ request with an opaque 500 instead of the
        # caller ever seeing the real (and much more informative) provider
        # error. Best-effort: log and move on if the bookkeeping write
        # itself fails, rather than let it mask the original failure.
        try:
            await _to_thread(
                vod_db.record_series_source_failure, series_id, source["provider_id"], source["provider_series_id"],
            )
        except Exception:
            logger.exception(
                "[_enrich_one_series_source] failed to record failure for series_id=%s provider_id=%s",
                series_id, source["provider_id"],
            )
        return {"fetched": False, "reason": f"get_series_info failed for provider {provider.get('name') or provider['id']}"}

    detail = {} if episodes_only else _as_dict(info.get("info"))

    if detail:
        # See enrich_movie's identical comment -- safe as of 2026-07-29's
        # bulk_import_series rewrite, which now matches primarily by
        # (import_provider_id, import_provider_series_id), not by re-deriving
        # identity from (name, year) every pass.
        name_fields = {}
        if detail.get("name"):
            name_rules = await _to_thread(vod_db.get_active_rules_for_field, "series", "name")
            name_fields["name"] = vod_db.apply_rules_to_value(detail["name"], name_rules)

        # This provider sends the series' TMDB id under "tmdb", not "tmdb_id"
        # (unlike its own movie endpoint, which does use "tmdb_id") -- check
        # both since key naming isn't consistent even within one provider,
        # let alone across others.
        series_tmdb_id = _clean_tmdb_id(detail.get("tmdb")) or _clean_tmdb_id(detail.get("tmdb_id"))

        # Best-effort content-rating-only TMDB call -- deliberately narrow (not
        # a full series-detail fetch, see tmdb_sync.get_tv_content_rating's
        # docstring) since is_adult only ever flags literal porn, never general
        # violence/maturity, leaving no real way for a "kids" smart category to
        # keep out R/TV-MA-rated content without this.
        content_rating = None
        if series_tmdb_id:
            content_rating = await tmdb_sync.get_tv_content_rating(str(series_tmdb_id))

        series_fields = {
            **name_fields,
            **_apply_field_rules("series", {
                "genre": detail.get("genre") or None,
                "description": detail.get("plot") or None,
                "cast_list": detail.get("cast") or None,
                "director": detail.get("director") or None,
                "country": detail.get("country") or None,
            }),
            "tmdb_id": series_tmdb_id,
            "poster_url": detail.get("cover") or None,
            "rating": detail.get("rating") or None,
            "release_date": detail.get("releasedate") or None,
            "content_rating": content_rating,
            # Snapshot of what bulk_import_series last saw for this series --
            # series_needs_enrichment compares the two on the next pass to know
            # whether this (expensive, per-series) call is worth making again.
            "episodes_synced_last_modified": series.get("provider_last_modified"),
        }
        await _to_thread(vod_db.set_series_enrichment, series_id, **series_fields)
        if series_tmdb_id:
            await _to_thread(vod_db.auto_merge_series_by_tmdb, series_id)
    elif not episodes_only:
        # Some panels send episodes without an info block. Still record that
        # episodes were synced as of this last_modified (and stamp the TTL),
        # otherwise the series-level gate would report it due on every pass.
        await _to_thread(
            vod_db.set_series_enrichment, series_id,
            episodes_synced_last_modified=series.get("provider_last_modified"),
        )

    # get_series_info's "episodes" field is documented as {season_key: [ep, ...]}
    # (standard XC shape), but at least one real provider returns a plain
    # list of per-season lists instead — [[ep,...], [ep,...]].
    # Each episode also carries its own "season" field regardless of shape, so
    # trust that over the dict key / list index, falling back to the latter
    # only if a provider omits it.
    episodes_raw = info.get("episodes") or {}
    season_groups = episodes_raw.items() if isinstance(episodes_raw, dict) else enumerate(episodes_raw)

    episode_items = []
    for season_key, episodes in season_groups:
        for ep in episodes:
            season_number = ep.get("season", season_key)
            episode_items.append({
                "season_number": int(season_number),
                "episode_number": int(ep.get("episode_num", 0)),
                "name": ep.get("title") or f"Episode {ep.get('episode_num', '?')}",
                "description": (ep.get("info") or {}).get("plot") or None,
                "duration_secs": (ep.get("info") or {}).get("duration_secs") or None,
                "provider_stream_id": str(ep["id"]),
                "container_extension": ep.get("container_extension") or "mp4",
                "raw_name": ep.get("title") or None,
                # XC only reports category at the series level, not per-
                # episode -- bulk_import_series stamped it onto this
                # source's series_sources row for exactly this moment,
                # since episodes weren't known yet back at that earlier,
                # cheap bulk-list stage. Real bug found live 2026-07-29:
                # this was never threaded through at all, so provider_
                # category-based series matching (evaluate_smart_category,
                # auto-create-categories) had no data to work with for any
                # provider, ever.
                "provider_category_name": source.get("provider_category_name"),
                "bitrate": _coerce_int((ep.get("info") or {}).get("bitrate")),
                # KNM: 2026-11-12 -- air date the provider already sends in this same
                # response (no extra call); fill-only, see vod_db._add_episode_row.
                "air_date": _provider_episode_air_date(ep),
            })

    # "Unchanged" for the TTL backoff: the provider lists exactly the episodes we
    # already hold for it (an ended show with a complete -- or permanently
    # incomplete -- list settles here and is rechecked less and less often).
    existing_keys = await _to_thread(vod_db.list_episode_keys, series_id, provider["id"])
    unchanged = {(e["season_number"], e["episode_number"]) for e in episode_items} == existing_keys

    if episode_items:
        # See _write_movie_enrichment's docstring -- same batching reasoning,
        # collapsing what used to be up to 3 separately-locked calls PER
        # EPISODE (add_episode, add_episode_source, set_episode_source_bitrate)
        # into one queued write for this whole source's episode list.
        # A save that could not get the database must not stamp the source as
        # fetched. Not a provider failure, so none is recorded.
        try:
            if write_queue is None:
                await _to_thread(vod_db.enrich_series_episodes_batch, series_id, provider["id"], episode_items)
            else:
                done = asyncio.Event()
                item = {
                    "kind": "series", "series_id": series_id, "provider_id": provider["id"],
                    "episodes": episode_items, "done": done,
                }
                await write_queue.put(item)
                await done.wait()
                if item.get("error"):
                    raise item["error"]
        except sqlite3.OperationalError as exc:
            logger.warning(
                "[_enrich_one_series_source] episodes not saved for series_id=%s provider_id=%s, will fetch again: %s",
                series_id, provider["id"], exc,
            )
            return {"fetched": False, "reason": "database busy, episodes not saved"}

    await fill_series_air_dates(series_id)
    await _to_thread(
        vod_db.set_series_source_enrichment, series_id, source["provider_id"], source["provider_series_id"],
    )
    return {"fetched": True, "reason": None, "unchanged": unchanged}


# KNM: 2026-11-12 -- episode air dates and missing release dates. Order: data already
# stored locally (movies/series.release_date, the local TMDB library) first, then TMDB
# (never a provider), else the date stays NULL. Nothing here ever overwrites a stored date,
# and a failure here never fails the enrichment that called it.
def _provider_episode_air_date(ep: dict) -> str | None:
    info = ep.get("info") if isinstance(ep.get("info"), dict) else {}
    for raw in (info.get("air_date"), info.get("releasedate"), info.get("release_date"), ep.get("air_date")):
        date = vod_db.normalize_air_date(raw)
        if date:
            return date
    return None


async def fill_series_air_dates(series_id: int) -> None:
    """Fills a series' missing episode air dates and still images (GH #82) and its
    missing release date. Local TMDB library first (never calls TMDB); TMDB only for
    what is still missing, at most one show detail + its season lookups, which are
    themselves read-through the local library."""
    try:
        series = await _to_thread(vod_db.get_series, series_id)
        tmdb_id = str((series or {}).get("tmdb_id") or "").strip()
        if not tmdb_id.isdigit():
            return
        need_release = not str(series.get("release_date") or "").strip()
        need_dates = await _to_thread(vod_db.count_episodes_missing_air_date, series_id) > 0
        need_stills = await _to_thread(vod_db.count_episodes_missing_still, series_id) > 0
        if not (need_release or need_dates or need_stills):
            return

        async def _apply(eps: list[dict]) -> None:
            dates = {(e["season_number"], e["episode_number"]): e.get("air_date") for e in eps if e.get("air_date")}
            if dates:
                await _to_thread(vod_db.fill_episode_air_dates, series_id, dates)
            stills = {(e["season_number"], e["episode_number"]): e.get("still_path") for e in eps if e.get("still_path")}
            if stills:
                await _to_thread(vod_db.fill_episode_stills, series_id, stills)

        if need_dates or need_stills:
            await _apply(await tmdb_sync.get_series_episode_list_local(tmdb_id))
            need_dates = await _to_thread(vod_db.count_episodes_missing_air_date, series_id) > 0
            need_stills = await _to_thread(vod_db.count_episodes_missing_still, series_id) > 0
        if need_release:
            first_air = await tmdb_sync.get_series_first_air_date_local(tmdb_id)
            if first_air and await _to_thread(vod_db.fill_missing_release_date, "series", series_id, first_air):
                need_release = False
        if need_release:
            detail = await tmdb_sync.get_series_full_details(tmdb_id)
            if detail:
                await _to_thread(vod_db.fill_missing_release_date, "series", series_id, detail.get("release_date"))
        if need_dates or need_stills:
            await _apply(await tmdb_sync.get_series_episode_list(tmdb_id, need_stills=need_stills))
    except Exception as exc:
        logger.warning("[fill_series_air_dates] series_id=%s skipped: %s", series_id, exc)


async def fill_movie_release_date(movie_id: int) -> None:
    """Fills a movie's missing release date from its stored TMDB id: local TMDB
    library first, TMDB (read-through, stored) only if absent there. No TMDB id
    or no date on TMDB leaves it NULL."""
    try:
        movie = await _to_thread(vod_db.get_movie, movie_id)
        tmdb_id = str((movie or {}).get("tmdb_id") or "").strip()
        if not tmdb_id.isdigit() or str(movie.get("release_date") or "").strip():
            return
        payload = await tmdb_sync.fetch_title_payload("movie", tmdb_id)
        await _to_thread(vod_db.fill_missing_release_date, "movie", movie_id, (payload or {}).get("release_date"))
    except Exception as exc:
        logger.warning("[fill_movie_release_date] movie_id=%s skipped: %s", movie_id, exc)


async def enrich_series_source_only(
    series_id: int, provider_id: int, *, source_id: int | None = None,
    episodes_only: bool = True, raise_on_backoff: bool = False,
) -> dict:
    """Enrich one provider's series source without visiting its fallbacks."""
    series = await _to_thread(vod_db.get_series, series_id)
    if not series:
        return {"fetched": False, "reason": "series not found"}
    sources = await _to_thread(vod_db.list_series_sources, series_id)
    source = next((item for item in sources
                   if item["provider_id"] == provider_id and (source_id is None or item["id"] == source_id)), None)
    if not source:
        return {"fetched": False, "reason": "no provider source recorded"}
    return await _enrich_one_series_source(
        series_id, series, source, episodes_only=episodes_only,
        raise_on_backoff=raise_on_backoff,
    )


# ── Bulk enrichment ──────────────────────────────────────────────────────────
# On-demand-and-cache (above) only ever touches one item per click. Bulk mode
# walks the whole pool with bounded concurrency so it doesn't hammer a real
# provider's API — progress is tracked in-process (single-instance app, no
# need for anything heavier) and polled from the UI rather than blocking a
# single request for what can be a multi-minute run across a large pool.

_ENRICH_PROGRESS: dict = {
    "running": False,
    "movies_total": 0, "movies_done": 0, "movies_errors": 0, "movies_backoff_skipped": 0,
    "series_total": 0, "series_done": 0, "series_errors": 0, "series_backoff_skipped": 0,
    "started_at": None, "finished_at": None,
}
_EPISODE_TRICKLE_RUNNING = False


def get_enrich_progress() -> dict:
    progress = dict(_ENRICH_PROGRESS)
    # Surfaces which provider(s), if any, enrichment is currently backing off
    # from and for how much longer -- otherwise a stalled-looking done-count
    # (see _record_provider_failure's docstring) has no visible explanation
    # in the UI beyond "it's slow".
    progress["providers_backing_off"] = [
        {"provider_id": pid, "seconds_remaining": round(remaining, 1)}
        for pid, remaining in ((pid, _provider_backoff_remaining(pid)) for pid in list(_PROVIDER_BACKOFF))
        if remaining > 0
    ]
    # Only surfaces a provider actually narrowed below the default -- most
    # runs never show anything here, same as providers_backing_off above.
    progress["providers_throttled"] = [
        {"provider_id": pid, "concurrency": limiter.cap, "max_concurrency": _PROVIDER_MAX_CONCURRENCY}
        for pid, limiter in list(_PROVIDER_LIMITERS.items())
        if limiter.cap < _PROVIDER_MAX_CONCURRENCY
    ]
    return progress


_PROGRESS_PREFIX = {"movie": "movies", "series": "series"}  # "series" pluralizes to itself, not "seriess"


async def _run_global_writer(queue: "asyncio.Queue") -> None:
    """The ONLY coroutine that ever calls vod_db.apply_movie_enrichment_batch
    or vod_db.enrich_series_episodes_batch during a bulk_enrich_all run.
    Every concurrently-enriching movie/series put()s its batch payload onto
    this one run-wide queue instead of writing directly, so no two
    batch-commit calls to SQLite are ever in flight at the same time,
    regardless of how many movies/series are enriching concurrently -- this
    is what fixes "database is locked" under bulk_enrich_all's concurrency=8
    (previously up to 16 threads, each doing several independently-locked
    small writes per item, all hammering vod_db._WRITE_LOCK at once).

    Drains `queue` until it receives the shutdown sentinel (None). Each item
    is a dict with "kind" ("movie" or "series") plus that kind's payload and
    a "done" asyncio.Event the producer is awaiting -- set after the write
    commits so the producing call knows its data is durably written before
    it returns."""
    _in_bulk_enrich.set(True)  # this task is bulk work: its writes use the private pool too
    while True:
        item = await queue.get()
        if item is None:
            return
        # One failed write must not stop the writer and leave every producer
        # waiting; hand the error back to the one that queued it.
        try:
            if item["kind"] == "movie":
                await _to_thread(vod_db.apply_movie_enrichment_batch, item["items"])
            else:
                await _to_thread(
                    vod_db.enrich_series_episodes_batch, item["series_id"], item["provider_id"], item["episodes"],
                )
        except Exception as exc:
            logger.exception("[vod_importer] %s batch write failed", item["kind"])
            item["error"] = exc
        finally:
            item["done"].set()


async def _enrich_one(
    kind: str, sem: asyncio.Semaphore, item_id: int, force: bool, write_queue: "asyncio.Queue | None" = None,
) -> None:
    prefix = _PROGRESS_PREFIX[kind]
    async with sem:
        _in_bulk_enrich.set(True)
        try:
            if kind == "movie":
                await enrich_movie(item_id, force=force, write_queue=write_queue)
            else:
                await enrich_series(item_id, force=force, write_queue=write_queue)
        except ProviderBackoffError:
            # Not a real failure -- deliberately skipped, no request sent,
            # because that item's provider is already known to be
            # rate-limited/blocked right now (see _record_provider_failure).
            # Doesn't touch last_enriched_at, so this item stays eligible
            # and gets picked up again on the next bulk-enrich run (or later
            # in this same run, once the provider's backoff expires).
            _ENRICH_PROGRESS[f"{prefix}_backoff_skipped"] += 1
        except Exception as exc:
            # httpx.HTTPStatusError/ConnectError's own str() embeds the full
            # request URL -- real, working provider credentials included --
            # so this must go through the same redaction xc_server already
            # uses for stream URLs, or a paid-subscription login lands in
            # plaintext in container logs on every single failed lookup
            # (real user log 2026-09-05: hundreds of these per bulk-enrich
            # run, one per 404/429). tmdb_sync._redact is this same fix for
            # TMDB's own api_key query param.
            logger.warning("[vod_importer] bulk enrich %s=%s failed: %s", kind, item_id, _redact_upstream_url(str(exc)))
            _ENRICH_PROGRESS[f"{prefix}_errors"] += 1
        finally:
            _ENRICH_PROGRESS[f"{prefix}_done"] += 1


async def replace_broken_poster(kind: str, item_id: int) -> str | None:
    """A card whose stored poster fails to load (dead provider image host, bare
    TMDB base URL) swaps to its TMDB poster, which is saved. None when there is
    no TMDB id, TMDB has no poster, or the failing poster already is TMDB's."""
    item = await _to_thread(vod_db.get_movie if kind == "movie" else vod_db.get_series, item_id)
    tmdb_id = (item or {}).get("tmdb_id")
    if not tmdb_id:
        return None
    fetch = tmdb_sync.get_movie_full_details if kind == "movie" else tmdb_sync.get_series_full_details
    try:
        detail = await fetch(str(tmdb_id))
    except tmdb_sync.TmdbNotFoundError:
        return None
    poster = (detail or {}).get("poster_url")
    if not poster or poster == item.get("poster_url"):
        return None
    await _to_thread(vod_db.bulk_set_poster_url, kind, [item_id], poster)
    return poster


async def _only_due(movie_ids: list[int], series_ids: list[int]) -> tuple[list[int], list[int]]:
    """Drops the titles that are still fresh, in one pass on one thread each. Asking per title through the shared
    thread pool starved every other request on a big catalog (vod_manager-051); enrich_movie / enrich_series still
    re-check the few that remain."""
    return tuple(await asyncio.gather(
        asyncio.to_thread(vod_db.filter_ids_needing_enrichment, "movie", movie_ids),
        asyncio.to_thread(vod_db.filter_ids_needing_enrichment, "series", series_ids),
    ))


async def bulk_enrich_all(concurrency: int = 8, force: bool = False) -> None:
    """Enriches every movie and series in the pool, movies and series running
    CONCURRENTLY -- each kind gets its own `concurrency`-sized semaphore, so
    a large movie catalog can never starve series out of running entirely.

    Used to run movies-to-completion, then series, as two sequential
    gather() batches. Real bug found live 2026-08-20: a large movie catalog
    (230k+ movies) took long enough -- especially with a flaky provider
    throwing periodic 502s/connection failures along the way -- that the
    process restarted before the movie batch ever finished, so the series
    batch never even started. Every series enrich_series() call is also
    where a series' episodes come from (see that function's docstring), so
    this wasn't just delayed metadata -- it meant zero episodes for the
    entire TV library, indefinitely, until a single enrich run survived
    long enough to get all the way through movies first."""
    if _ENRICH_PROGRESS["running"]:
        return
    _ENRICH_PROGRESS["running"] = True  # held from here: the id listing / freshness pass below takes real time
    try:
        movie_ids  = await asyncio.to_thread(vod_db.list_all_movie_ids)
        series_ids = await asyncio.to_thread(vod_db.list_all_series_ids)
        movies_total, series_total = len(movie_ids), len(series_ids)
        if not force:
            movie_ids, series_ids = await _only_due(movie_ids, series_ids)
    except BaseException:
        _ENRICH_PROGRESS["running"] = False
        raise
    _ENRICH_PROGRESS.update({
        "movies_total": movies_total, "movies_done": movies_total - len(movie_ids), "movies_errors": 0, "movies_backoff_skipped": 0,
        "series_total": series_total, "series_done": series_total - len(series_ids), "series_errors": 0, "series_backoff_skipped": 0,
        "started_at": time.time(), "finished_at": None,
    })
    logger.info("[vod_importer] bulk enrich starting: %d movies, %d series, concurrency=%d",
                len(movie_ids), len(series_ids), concurrency)

    # Separate semaphores -- movies and series shouldn't compete with each
    # other for the same `concurrency` slots (that would just reproduce the
    # starvation this is fixing, only softer), each kind gets its own
    # provider-request budget.
    movie_sem = asyncio.Semaphore(concurrency)
    series_sem = asyncio.Semaphore(concurrency)

    # One run-wide queue + one background writer task (see
    # _run_global_writer's docstring) -- every movie/series batch write for
    # the WHOLE run funnels through here instead of each item independently
    # reaching its own commit point, which is what was producing "database is
    # locked" under this function's concurrency. Bounded so a writer that
    # falls behind applies backpressure to producers rather than letting
    # unbounded in-memory payloads pile up.
    write_queue: "asyncio.Queue" = asyncio.Queue(maxsize=32)
    writer_task = asyncio.create_task(_run_global_writer(write_queue))
    try:
        # return_exceptions=True: _enrich_one already catches everything it can
        # anticipate, but a single unanticipated exception must not abort the
        # rest of the batch (gather() without this re-raises immediately on
        # the first failure, leaving every other in-flight task orphaned).
        await asyncio.gather(
            *(_enrich_one("movie", movie_sem, mid, force, write_queue) for mid in movie_ids),
            *(_enrich_one("series", series_sem, sid, force, write_queue) for sid in series_ids),
            return_exceptions=True,
        )
        # Shut the writer down and wait for it to exit before returning, so
        # every queued write is durably committed by the time bulk_enrich_all
        # itself reports done (matches the old direct-write behavior's
        # guarantee: every enrich call had already committed before it
        # returned).
        await write_queue.put(None)
        await writer_task
        await asyncio.to_thread(vod_db.auto_merge_series_tmdb_collisions, set(series_ids))
    finally:
        if not writer_task.done():
            writer_task.cancel()
        _ENRICH_PROGRESS["running"] = False
        _ENRICH_PROGRESS["finished_at"] = time.time()
        elapsed = _ENRICH_PROGRESS["finished_at"] - _ENRICH_PROGRESS["started_at"]
        logger.info(
            "[vod_importer] bulk enrich done in %.1fs: movies %d/%d (%d errors, %d backoff-skipped), "
            "series %d/%d (%d errors, %d backoff-skipped)",
            elapsed,
            _ENRICH_PROGRESS["movies_done"], _ENRICH_PROGRESS["movies_total"], _ENRICH_PROGRESS["movies_errors"],
            _ENRICH_PROGRESS["movies_backoff_skipped"],
            _ENRICH_PROGRESS["series_done"], _ENRICH_PROGRESS["series_total"], _ENRICH_PROGRESS["series_errors"],
            _ENRICH_PROGRESS["series_backoff_skipped"],
        )


_trickle_sleep = asyncio.sleep
_TRICKLE_MAX_CONSECUTIVE_FAILURES = 3

# Live progress of the paced episode-discovery trickle, shown on Curation &
# Maintenance > Episode discovery and in the header status banner. Progress
# and cancel design by @knmplace.
_EPISODE_DISCOVERY_PROGRESS: dict = {
    "running": False,
    "series_sources_total": 0, "series_sources_done": 0,
    "series_errors": 0, "series_backoff_skipped": 0,
    "started_at": None, "finished_at": None, "cancelled": False,
}
_EPISODE_DISCOVERY_CANCEL_REQUESTED = False


def get_episode_discovery_progress() -> dict:
    return dict(_EPISODE_DISCOVERY_PROGRESS)


def cancel_episode_discovery() -> bool:
    """Ask a running tick to stop after the source it is fetching right now."""
    global _EPISODE_DISCOVERY_CANCEL_REQUESTED
    if not _EPISODE_DISCOVERY_PROGRESS["running"]:
        return False
    _EPISODE_DISCOVERY_CANCEL_REQUESTED = True
    logger.info("[episode_trickle] cancellation requested")
    return True


async def run_episode_trickle_tick(
    batch_size: int | None = None, spacing_seconds: float | None = None,
) -> list[dict]:
    """Fetch a bounded, sequential batch of pending episode lists per provider."""
    global _EPISODE_TRICKLE_RUNNING, _EPISODE_DISCOVERY_CANCEL_REQUESTED
    settings = config.get_refresh_settings()
    batch = int(batch_size if batch_size is not None else settings["episode_trickle_batch"])
    spacing = float(spacing_seconds if spacing_seconds is not None else settings["episode_trickle_spacing_seconds"])
    if batch <= 0 or _ENRICH_PROGRESS["running"] or _EPISODE_TRICKLE_RUNNING:
        return []
    if _XC_IMPORT_LOCK.locked():
        logger.info("[episode_trickle] catalog import running; skipping this tick")
        return []

    _EPISODE_TRICKLE_RUNNING = True
    _EPISODE_DISCOVERY_CANCEL_REQUESTED = False
    results: list[dict] = []
    _EPISODE_DISCOVERY_PROGRESS.update({
        "running": True, "series_sources_total": 0, "series_sources_done": 0,
        "series_errors": 0, "series_backoff_skipped": 0,
        "started_at": time.time(), "finished_at": None, "cancelled": False,
    })
    try:
        providers = await _to_thread(vod_db.list_providers)
        for provider in providers:
            if _EPISODE_DISCOVERY_CANCEL_REQUESTED:
                break
            provider_id = int(provider["id"])
            if (provider.get("provider_type") != "xc" or not provider.get("is_active", True)
                    or _provider_backoff_remaining(provider_id) > 0):
                continue
            pending = await _to_thread(vod_db.list_pending_series_sources, provider_id, batch)
            _EPISODE_DISCOVERY_PROGRESS["series_sources_total"] += len(pending)
            failures = 0
            for index, source in enumerate(pending):
                if _EPISODE_DISCOVERY_CANCEL_REQUESTED:
                    break
                if _ENRICH_PROGRESS["running"] or _XC_IMPORT_LOCK.locked():
                    break
                if _provider_backoff_remaining(provider_id) > 0:
                    break
                try:
                    result = await enrich_series_source_only(
                        source["series_id"], provider_id, source_id=source["id"],
                        episodes_only=True, raise_on_backoff=True,
                    )
                except ProviderBackoffError as exc:
                    results.append({"provider_id": provider_id, "series_id": source["series_id"],
                                    "fetched": False, "reason": str(exc), "backoff": True})
                    _EPISODE_DISCOVERY_PROGRESS["series_backoff_skipped"] += 1
                    break
                except Exception as exc:
                    logger.warning("[episode_trickle] series_id=%s provider_id=%s failed: %s",
                                   source["series_id"], provider_id, _redact_upstream_url(str(exc)))
                    result = {"fetched": False, "reason": "episode list fetch failed"}
                results.append({"provider_id": provider_id, "series_id": source["series_id"], **result})
                _EPISODE_DISCOVERY_PROGRESS["series_sources_done"] += 1
                if not result.get("fetched"):
                    _EPISODE_DISCOVERY_PROGRESS["series_errors"] += 1
                failures = failures + 1 if not result.get("fetched") else 0
                if failures >= _TRICKLE_MAX_CONSECUTIVE_FAILURES:
                    logger.info("[episode_trickle] pausing provider_id=%s after %d consecutive failures",
                                provider_id, failures)
                    break
                if spacing > 0 and index + 1 < len(pending):
                    await _trickle_sleep(spacing)
        return results
    finally:
        _EPISODE_TRICKLE_RUNNING = False
        _EPISODE_DISCOVERY_PROGRESS["running"] = False
        _EPISODE_DISCOVERY_PROGRESS["finished_at"] = time.time()
        _EPISODE_DISCOVERY_PROGRESS["cancelled"] = _EPISODE_DISCOVERY_CANCEL_REQUESTED


async def resweep_smart_categories(movie_ids: set[int] | None = None, series_ids: set[int] | None = None) -> None:
    """Re-evaluate every smart category with a rule configured (see
    vod_db.list_smart_category_ids_with_rules) so newly imported content
    actually shows up in them without a manual "evaluate" click -- broadened
    2026-07-29 from catch-all-only per user direction ("categories in
    general need some sort of sweep... on whatever the normal provider list
    update is"): rule-based evaluation is free (no external API call) and
    purely additive, so there's no real downside to keeping every rule
    fresh by default rather than requiring an explicit opt-in schedule for
    each one. (AI-assisted evaluation stays opt-in-only, see
    main.py._smart_category_scheduler -- that one has real recurring cost.)

    Shared by the periodic catalog refresher (main.py, fires right after a
    provider's own due catalog refresh -- "whatever the normal provider list
    update is"), the manual "Import catalog" button (vod_routes.py), the
    independent fixed-interval sweep (main.py._uncategorized_sweep_loop),
    and apply_exclusions_job.py -- calling it from all of them means none of
    those paths has to wait on another one to be reflected.

    Also retroactively purges any already-review_excluded item still sitting
    in a category (vod_db.purge_excluded_from_categories) -- covers an
    install that ran import-time exclusion before that bug was fixed, so
    already-wrongly-placed rows actually get cleaned up here rather than
    needing a separate one-off action.

    movie_ids/series_ids: optional scoping to just-changed rows for a
    cheaper delta resweep instead of the full evaluate_smart_category scan
    -- both None (the default; every current caller passes nothing, same
    as before this parameter existed) means "full sweep, every current
    caller's existing behavior unchanged." A caller that knows exactly what
    changed (e.g. a future provider-delta import path) can pass one or
    both to scope the sweep down; evaluate_smart_category treats a not-None
    ids collection as the candidate pool for that content type instead of
    the whole table. The purge-already-excluded pass only makes sense as a
    full-pool sweep, so it's skipped for a scoped call."""
    is_full_sweep = movie_ids is None and series_ids is None
    if is_full_sweep:
        try:
            purge_result = await asyncio.to_thread(vod_db.purge_excluded_from_categories)
            if purge_result["movies_removed"] or purge_result["series_removed"]:
                logger.info("[vod_importer] purged already-excluded items from categories: %s", purge_result)
        except Exception as exc:
            logger.warning("[vod_importer] purge_excluded_from_categories failed: %s", exc)

    for category_id in await asyncio.to_thread(vod_db.list_smart_category_ids_with_rules):
        try:
            if is_full_sweep:
                ids = None
            else:
                category = await asyncio.to_thread(vod_db.get_category, category_id)
                ids = movie_ids if category and category["content_type"] == "movie" else series_ids
            result = await asyncio.to_thread(vod_db.evaluate_smart_category, category_id, ids)
            logger.info("[vod_importer] smart category=%s: %s", category_id, result)
        except Exception as exc:
            logger.warning("[vod_importer] smart category=%s failed: %s", category_id, exc)
