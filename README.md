# VOD & DVR Manager

Curates movies and TV shows from multiple real sources — Xtream-Codes (XC)
IPTV providers, Plex, Emby/Jellyfin, and your own media files (a local
folder, SMB, SFTP, S3-compatible storage, Google Drive, Dropbox, or Box) —
into one deduplicated pool, then re-exposes that pool as its own
XC-compatible catalog server so one or more Dispatcharr instances can pull
it like any other provider.

Same real content is often available from several sources at once (a movie
on both an XC reseller and your own Plex library, or the same title from two
different resellers). VOD & DVR Manager treats those as multiple *sources* for one
pool entry rather than duplicate entries, and automatically fails over
between them if one goes down or hits its connection limit — series
included, pulling episodes from every provider that matches, not just
whichever matched first. A source's own trailer, when it has one, passes
through to the re-exposed XC feed as-is, and shows as a small ▶ badge on the
poster in the web app (click it to watch). Each episode also carries its air date and TMDB
picture, which the re-exposed XC feed passes on to Dispatcharr and other apps (a one-time
background job fills them in for an existing catalog).

**New here?** See [USERGUIDE.md](USERGUIDE.md) for a full walkthrough with
screenshots — installation, connecting Dispatcharr (single or multiple
instances), security hardening, and every curation tool. This README is a
concise technical reference for people already up and running.

## Requirements

- Docker + Docker Compose
- `ffmpeg` (already included in the Docker image — nothing to install
  separately)
- At least one real VOD source: an XC-type IPTV provider, a Plex server, or
  an Emby/Jellyfin server
- One or more Dispatcharr instances to pull the resulting catalog into
- A free [TMDB](https://www.themoviedb.org/settings/api) API key (v3 auth)
  — used for enrichment (once a movie/series has a known TMDB id, its detail
  refreshes straight from TMDB instead of your provider, easing load on any
  provider that rate-limits aggressively), the year-review/missing-artwork
  disambiguation flows, and category List Sync; not required for basic operation
- Optional: a free [MDBList](https://mdblist.com) API key — a second public
  list source for category List Sync, alongside TMDB Lists and charts
- Optional: an API key from Anthropic, OpenAI, and/or Google (Gemini) for
  the AI-assisted features (any one is enough; more than one lets you
  switch providers without re-entering a key)

## Quick start

```bash
docker compose up -d
```

This pulls the published `ghcr.io/jstevenscl/vod-manager:latest` image (see
`docker-compose.yml`). Building from source instead — e.g. for local
development against this repo — works too:

```bash
docker build -t vod-manager:local .
```

The app listens on port `8282`. First run asks you to set an admin
username/password (VOD & DVR Manager's own login, separate from Dispatcharr's) —
see [USERGUIDE.md](USERGUIDE.md#4-first-run-setup) for why you should set
one rather than skip it.

From there: add your real providers (Curation & Maintenance → Providers)
and import their catalogs, then connect Dispatcharr (below). Full
walkthrough with screenshots in [USERGUIDE.md](USERGUIDE.md).

## Library sources — your own media files

Besides XC/Plex/Emby/Jellyfin, a provider can also be your own files,
read directly instead of pulled from an IPTV panel: a **local folder** or
mounted path (including NFS, via a Docker volume or host mount — there's
no separate "NFS" backend since the underlying tool this feature is built
on, [rclone](https://rclone.org), has no NFS client), an **SMB/CIFS
share**, an **SFTP server**, **S3-compatible storage** (AWS, MinIO, Wasabi,
B2, and similar), or **Google Drive / Dropbox / Box**. Each file's name is
parsed for a title/year/season/episode and matched against TMDB
conservatively — anything uncertain lands in the existing Missing
Artwork/Needs Review queues instead of guessing, and your files are never
deleted or modified by anything in VOD & DVR Manager. The three cloud
providers use an OAuth token you generate yourself with `rclone authorize`
on your own machine — VOD & DVR Manager never sees your real login for any of
them. MediaFire isn't supported (not an rclone backend); Box uses the same
mechanism as Drive/Dropbox but is less thoroughly tested. Full setup for
each backend in
[USERGUIDE.md](USERGUIDE.md#library-sources--local-folders-smb-sftp-and-cloud-storage).

## Emby and Jellyfin: .strm export

Emby and Jellyfin can't use the Xtream (XC) API for movies and shows, but they
can scan a folder. **Configuration → Emby / Jellyfin Library (.strm export)**
writes your curated library as small `.strm` files (one stream URL each, in
`Movies/Title (Year) [tmdbid-N]/` and `Shows/Show (Year) [tmdbid-N]/Season NN/`
folders) into a folder you mount into the media server. Playback still goes
through VOD & DVR Manager, so source failover keeps working. It follows the same
visibility rules as the XC catalog, can be limited to a dedicated XC user's
categories, skips titles without a confirmed TMDB id by default, and can re-run
on a schedule. Preview first, export when ready.

![The Emby / Jellyfin Library (.strm export) card](docs/screenshots/strm-export.png)

See the [User Guide](USERGUIDE.md#emby-and-jellyfin-the-strm-export) for the
shared-folder compose setup.

## Downloading files into your library

Prefer real files over streams? **Download Configuration → Downloads** (off by default)
saves movies and episodes into a folder (or separate Movies and TV shows folders) named for Emby, Jellyfin and Plex. Pick the
source when a title has several, or let failover choose; optionally re-encode to a
smaller H.264/H.265 file (1080p, 720p or phone-sized 480p) while saving (on the CPU, or an Intel / AMD / NVIDIA GPU; the original is kept when a re-encode wouldn't save at least 10%), and choose which audio
languages and subtitles to keep (even without re-encoding). Downloads respect each
provider's connection limit (a download waits for a free connection and pauses itself,
then resumes, when a viewer needs it), can be paced per provider
(speed cap, downloads at once, pause between, an allowed time window), back off by
themselves when a provider says "slow down", show live speed, reconnect a crawling transfer on a fresh connection,
resume after an interruption, let you remove a single queue row or just the failed ones, and verify
each file with ffprobe. Unfinished files live in a separate processing folder and move into the
library only when complete, so nothing partial is ever picked up. See the
[User Guide](USERGUIDE.md#downloading-files-into-a-library-folder).

![The Downloads card](docs/screenshots/downloads-card.png)

Not sure which of a title's sources is the good one? **Check quality** next to a source reads a few MB of that file and
shows its real resolution, codec and file size (`1080p · H264 · 4.2 GB`), saved so it is only fetched once. On a series,
**Check quality** runs as a slow background job, one episode at a time with long pauses, and stops at the first sign the
provider is unhappy, so it never strains a provider. See the
[User Guide](USERGUIDE.md#downloading-files-into-a-library-folder).

If you run **Radarr** or **Sonarr**, a finished download can be handed to them to import (optional, under
**Download Configuration → Library handoff**), so they own the library and its naming; the queue shows each file as it
goes from *Waiting for encoder* to *Importing* to *In library*. If Radarr or Sonarr can't tell which title a file is from its name, the file is imported onto the movie or episode the app already added. An optional **In Library** badge shows which movies,
shows and episodes your own Plex, Jellyfin or Emby already has, and asks before you download them again. See the
[User Guide](USERGUIDE.md#handing-finished-downloads-to-radarr-or-sonarr).

## Connecting Dispatcharr instances

VOD & DVR Manager distinguishes two separate relationships with Dispatcharr:

- **Connected Instances** — *who's allowed to pull from VOD & DVR Manager.* Each
  Dispatcharr instance gets its own auto-generated, high-entropy
  username/password pair. Use VOD & DVR Manager's own URL as the `server_url` on
  an XC-type M3U account in that Dispatcharr instance, with the generated
  credentials.
- **Dispatcharr Connections** — *who VOD & DVR Manager itself reaches out to.*
  Used to push each provider's connection limit into Dispatcharr's own
  admission control, and to check real-time live-TV viewer counts for
  shared-connection-limit coordination (see below).

A single Dispatcharr instance is usually both at once (it pulls from VOD
Manager *and* VOD & DVR Manager pushes profile data back to it), but they don't
have to match — you can have Dispatcharr instances that only pull, and
connections VOD & DVR Manager only reaches out to for coordination.

**Adding a new instance** (Configuration → Dispatcharr Connections →
"Connect a new instance"): give it that instance's own admin API token and VOD
Manager's own URL as reachable *from that instance* — this isn't always the
same URL you're viewing VOD & DVR Manager at yourself (a co-located instance
might use a Docker-internal hostname; a remote one needs your real public
URL). VOD & DVR Manager then automatically creates the client credentials and the
Dispatcharr-side M3U account for you (with a 50-concurrent-stream account-
level cap — generous on purpose, since the real per-provider limits are
enforced separately; see below). The only thing left is on Dispatcharr's
own side: enable VOD on the new account and pick which groups/categories to
turn on — normal setup for any source, regardless of how the account got
created.

On Dispatcharr v0.29.0+, every movie's 18+ status also syncs automatically
as part of the normal VOD refresh, so Dispatcharr's own per-profile "Hide
Mature Content" setting works against VOD & DVR Manager's catalog with no
extra setup. Movies only for now — Dispatcharr has no equivalent flag for
series yet.

## Per-instance category access control

Dispatcharr has no per-user/per-profile VOD split of its own — once content
is pulled in through a Connected Instance's M3U account, every Dispatcharr
user on that instance sees the identical catalog. For real per-audience
control (e.g. a kids-only client, or handing a limited catalog directly to
an end-user IPTV app like TiviMate or IPTV Smarters instead of routing it
through Dispatcharr at all), restrict a specific Connected Instance's
credential to a set of categories under Configuration → Connected Instances
→ *Category access*. Left as "— all —" (the default), a client sees the whole
pool, matching every existing credential's behavior today. Restricting it
is enforced everywhere that credential is used — catalog listing, info
lookups, and the actual stream — not just hidden from the browse UI, so a
restricted client can't reach disallowed content even with a direct/copied
stream URL. The picker has **Select all** / **Select none**, so hiding just a few
categories is "select all, untick those".

![The category access picker with Select all and Select none](docs/screenshots/category-access-select-all.png)

## In-app test player

Movies, series episodes, and Needs Review items all have a Play button that
opens a lightweight in-app player — meant for verifying imports (matched the
right title, source actually plays, etc.), not real end-user viewing (real
viewers watch through Dispatcharr with an external player, which never goes
through this player at all). Direct playback works for anything a stock
`<video>` element can decode natively; two fallbacks cover the rest, both
re-encoding the source with ffmpeg on the fly rather than just relaying it:

- **Transcoded** — fast to start, but forward-only (no mid-stream
  scrubbing). "Jump to" buttons restart the stream partway in instead.
- **HLS (seekable)** — real seek support via a proper HLS playlist +
  segments, at the cost of a slower start (ffmpeg has to produce a first
  segment before anything plays) and using somewhat more CPU/disk while
  active. Backward seek works across everything encoded so far; seeking
  past the live edge is naturally blocked until ffmpeg catches up, the same
  limitation any in-progress live/event HLS stream has.

Both fallbacks (and every other player-facing route) are torn down when a
session ends — closing the player, an idle timeout with no further
requests, or a Kill from Activity below all release the encoder process and
any on-disk segments.

## AI-assisted categories, Needs Review, and Missing Artwork

An API key from **any** of Anthropic, OpenAI, or Google Gemini (Configuration
→ API Keys — configure as many as you have access to, then pick which one
is active) unlocks three assists, none of which ever apply anything
automatically — every one is a suggestion you still review and confirm. If a
request fails, the message shows the provider's own reason (retired model,
quota, rejected key). Gemini defaults to the `gemini-flash-latest` alias, since
Google retires specific model versions quickly. A free-tier Gemini key allows only
about 20 requests a day per model, so pick **Flash-Lite** (counted separately) or
enable billing if you use it heavily:

- **Suggest a category with AI** (Categories) — describe a category in
  plain English and the AI proposes a structured filter rule using the
  same fields/ops the manual rule builder uses (name, genre, year,
  country/language, director, is_adult). Good for anything expressible as
  field conditions; review the proposed rule before creating it.
- **AI Evaluate** (✨ button on any category) — for criteria the rule
  fields genuinely can't express (mood, plot, audience fit), the AI judges
  actual titles against a plain-English description instead of matching
  fields. Real per-request API cost, so this always runs over a *bounded*
  candidate set (optionally narrowed first by a rule pre-filter) rather
  than the whole pool — the result always reports how many candidates were
  actually considered vs. left out by the cap, never a silent truncation.
- **Ask AI** (Needs Review, Missing Artwork) — when an item has no year, or
  no confident poster match, and multiple TMDB candidates are ambiguous,
  the AI picks the most likely correct match with its reasoning and a
  confidence level, as an extra hint alongside the normal TMDB suggestion
  list. You still click a candidate yourself to actually resolve it.
- **Bulk resolve with AI** (Needs Review, Missing Artwork, Duplicate Finder)
  — the same three judgments as above, run as a background job over a
  batch you select instead of one item at a time. Only ever applies a
  fix when the AI reports *high* confidence — anything medium/low/no-match
  is left untouched with its reasoning shown, never guessed into the pool.
  Duplicate Finder's version only calls the AI when a group has no shared
  TMDB id at all; a group that already agrees on one merges immediately, no
  AI call needed, and a group with a genuine *conflicting* TMDB id is never
  merged regardless of what the AI says.

See [USERGUIDE.md](USERGUIDE.md#11-curation-tools) for the full set of
curation tools (Missing Artwork, Language Filter, Duplicate Finder, Needs
Review, Orphan Checker) with screenshots.

## DVR recordings

DVR isn't a separate provider you add — it's a capability you turn on for a
Dispatcharr connection you already have, so a connection's finished
recordings flow into the same pool as everything else. Beyond ingestion, it
covers EPG-driven Recording Rules (VOD & DVR Manager's own replacement for
Dispatcharr's own Series Rules, which have a channel-matching bug), backfill
(reuse existing pooled content instead of re-recording), per-person disk
quotas/stream limits/retention, a Missing Episodes view, Metrics, and a
separate self-service Portal so end users can schedule and manage their own
recordings without touching the admin UI at all. Each person's Portal
account records into their own explicitly-assigned DVR category — there's
no silent shared default, by design (see
[USERGUIDE.md](USERGUIDE.md#7-dvr-recordings) for why). An opt-in **delete
from Dispatcharr once safely copied** setting keeps Dispatcharr's own
storage from filling up forever with content VOD & DVR Manager has already
absorbed — off by default, and only ever deletes after a byte-verified
independent copy exists. Full setup
(including the local-path-vs-download-mode decision, which is easy to get
wrong) and screenshots in [USERGUIDE.md](USERGUIDE.md#7-dvr-recordings).

## Shared connection-limit coordination

If a real provider also has its own native live-TV account somewhere in
Dispatcharr (common — the same IPTV subscription usually serves both live
channels and VOD), live TV and VOD & DVR Manager's own usage draw from the same
real connection pool without either side knowing about the other by
default. Configure it under Providers → *Shared Limit / Live Accounts*:

- **Shared Limit** — the provider's real total connection cap (from your
  subscription).
- **Live accounts** — link the provider to its native live-TV account on
  each Dispatcharr connection that has one, optionally scoped to one
  specific M3U profile on that account rather than the whole thing. A
  provider can have a different live-TV account on more than one
  Dispatcharr instance; all of them count toward the same real limit.

VOD & DVR Manager checks the current combined usage (its own active streams +
every linked live account's viewer count) before opening a new stream
against that provider, and fails over to the next available source instead
of exceeding the real limit.

**Multiple providers on the same real login** are also automatically pooled
together, the same way Dispatcharr's own connection tracking does it:
credentials are compared (username + password, decrypted for the
comparison) across your active providers, and any that share the exact same
real login count against one shared limit rather than each getting their
own — since they *are* the same underlying subscription regardless of how
many separate provider rows you've set up for it.

## Multi-account providers (sub-accounts)

Some subscriptions aren't one login — they're several separate logins sold
as a bundle (e.g. a "5x1" package: five independent single-connection
accounts). Dispatcharr represents this with M3U *profiles* under one
source; VOD & DVR Manager now has the same concept natively: a provider can
hold multiple **sub-accounts**, each with its own real username, password,
and connection limit.

Configure it under Providers → *Sub-accounts* (expand a provider row):

- Add each real login as a sub-account, with its own `max_streams` (0 =
  unlimited).
- VOD & DVR Manager tries active sub-accounts in order and picks the first
  one with a free slot when opening a stream — matching Dispatcharr's own
  default-then-next-profile failover exactly, not a summed/aggregate limit.
- Sub-accounts can be individually deactivated (e.g. a login temporarily
  suspended) without touching the rest of the provider.
- Providers without any sub-accounts configured behave exactly as before —
  this is purely additive.

**Already split into separate provider rows?** If you previously worked
around this by manually creating one VOD & DVR Manager provider per login
(the only option before sub-accounts existed), use **Merge Providers**
(Providers page → *Merge Providers*) to consolidate them: pick a primary
provider and one or more others to fold in as its sub-accounts. Content is
never deleted — every source re-points to the primary provider, and any
Dispatcharr live-account links move over too. If a merge finds the same
piece of content already present on both providers (a genuine collision,
not just a duplicate), that item is left on the old row and reported back
so you can resolve it by hand; the old row is only removed once it's fully
empty.

## Security and deployment

- **Set an admin login and don't skip it.** Until a login is configured,
  every API route is unauthenticated — a startup log warning and an in-UI
  confirmation are both there specifically to make this hard to overlook.
- **Don't expose this to the public internet without TLS in front of it.**
  The app itself doesn't terminate TLS — put a reverse proxy or VPN/tunnel
  (Cloudflare Tunnel, WireGuard, etc.) in front if it needs to be reachable
  from outside your own network. This matters more than usual here: the XC
  protocol itself has no concept of session auth beyond a username/password
  in the URL, checked on every request — that's a real, if unavoidable,
  weak point once anything is internet-facing.
- **Login passwords are hashed with PBKDF2-HMAC-SHA256** (260,000
  iterations), not a fast general-purpose hash — resistant to offline
  brute-forcing if the config file ever leaked.
- **Provider passwords, Dispatcharr tokens, and XC client secrets are
  encrypted at rest** in the database, not stored in plaintext. The
  encryption key lives in `config.json` so it travels with that file's own
  backup/restore/reset flow; existing plaintext values from before this was
  added upgrade automatically on next startup.
- **Both the admin login and the XC (streaming) login have brute-force
  lockout** — repeated failed attempts from one address get temporarily
  locked out (XC lockout is configurable under Configuration → Security;
  changes apply within ~30s). This slows down automated brute-forcing but
  doesn't replace putting this behind a VPN/tunnel if it's ever going to be
  reachable beyond a trusted network. Lockout state is in-memory and resets
  on every container restart — a restart-and-retry attacker is a much
  smaller threat than an internet-facing app with no lockout at all.
- **Streaming credentials are never written to logs.** The XC protocol
  embeds them in the URL itself (its own convention, not ours) — both the
  app's own logging and the container's access log redact them before
  anything is written to stdout. API keys that travel in a request URL
  (TMDB, MDBList, Gemini, Emby/Jellyfin) are redacted from the logs the same way.
- **Every connected instance gets its own credential**, not a shared one —
  Configuration → Connected Instances. Revoke or regenerate one without
  affecting the others if a specific instance's credential is ever
  compromised.
- **Optional per-instance IP allowlist** — if a specific connected
  instance's source IP is known and stable, you can lock its credential to
  that IP as an extra layer. Leave it blank for instances behind
  CGNAT/rotating IPs (locking those would just break them, not add real
  security, since the address isn't a reliable identity signal for them
  anyway).

## Refresh schedule

Configuration → Refresh Schedule controls how often background work runs:

- **Catalog refresh** — how often each provider *type* (XC, Plex, Emby,
  Jellyfin) gets automatically re-imported, each on its own interval.
  Plex/Emby libraries can take much longer to scan than a cheap XC catalog
  pull, so they're not forced onto the same cadence. Defaults to 6 hours for
  every type.
- **Enrichment TTL** — how long detail-level metadata (posters, cast, genre)
  is cached before a movie/series is eligible to be refetched. Defaults to
  24 hours. A movie whose refetch keeps coming back unchanged is rechecked less
  and less often (the wait doubles each time, up to 16x the TTL); any change
  resets it. Series are re-fetched when their provider reports a change, and
  providers that don't report changes follow the same backoff; background
  passes start about one TTL apart, with at least a 15-minute rest.
- **List Sync** — how often categories with a linked public list source
  (TMDB List, MDBList or a TMDB chart) auto-resync. Off (manual "Sync now" only) by
  default — enabling it adds new recurring API traffic to whichever
  source(s) each category uses. Any one category can also have its own
  schedule (hourly to weekly) in Manage Categories.
- **Periodic smart-category reconciliation** — a checkbox, on by default. Every
  15 minutes a safety-net pass re-evaluates every smart category across the whole
  library, catching changes that didn't arrive through an import or sync. The
  15-minute interval is fixed. Turning the box off stops only this pass; smart
  categories are still evaluated when an import, provider sync, curation change or
  saved rule change touches them.

## Backup and restore

Configuration → Backup & Restore lets you download, restore, or reset each
piece of VOD & DVR Manager's state independently (config, sessions, the catalog
database) — e.g. reset a corrupted database without touching saved
credentials, or roll back just the config. Database downloads use SQLite's
`VACUUM INTO` for a consistent snapshot even while the app is actively
writing to it.

Configuration → Diagnostics downloads the app's own log history with
credentials, hostnames, and IP addresses scrubbed — safe to share when
reporting a bug or asking for help.

## Curation tools

Curation & Maintenance and the Movies/TV Shows toolbars host a set of
catalog-quality tools — **Missing Artwork** (bulk poster fixing, with a
language-aware filter and sibling-safe bulk archiving; a dedicated **Artwork
Review** page applies exact title-and-year TMDB matches automatically and
leaves anything uncertain for you; posters that fail to load are replaced from
TMDB automatically), **Language Filter**
(the same language filtering over your whole library, not just
poster-missing items), **Enabled Playback Languages** (a live,
instantly-reversible playback/export filter by source language — separate
from the import-time Language Exclusion above; nothing archived or deleted,
just hidden from playback while unchecked; content a provider tags
[MULTI-LANG]/[MULTI-SUB] is its own always-visible "MULTI" language; a
language tag at the start or end of a provider category name is read, and
episode lists aren't fetched for languages you've unchecked; a **Primary Language**
setting picks the default language for detection and correction), a
**Language Mismatch Report** (checks a few sources at a time by reading the
embedded audio language tags, rotates across providers, backs off from any
provider that is full or throttling, and changes nothing until you approve each
decision; monitoring is off by default; a file with several languages where only
one is wanted is proposed automatically, and a chosen language can be applied to
many selected rows at once; unknown-language rows can be confirmed
or archived in bulk, and an optional, off-by-default **auto-clean** can hide
feeds whose audio and TMDB both say they are an unwanted language, with a log
and one-click revert), **Duplicate Finder** (matches on
punctuation variants, adjacent-year mislabeling, and TMDB id, with one-click
bulk merges for both fully-corroborated TMDB-confirmed matches and a second,
separate tier where only one candidate carries a self-consistent TMDB id; an
opt-in, off-by-default checkbox also groups a quality-tagged title like "4K:
Movie" with its plain "Movie" as a candidate, for consolidating with Stream
Priority's quality mode below — matches sharing a confirmed TMDB id merge
automatically the moment enrichment confirms it, before ever reaching this
queue — and an archived item stays archived even when a different
provider's own import later matches it by name; only re-importing from the
exact same source it was archived from can bring it back), **Needs Review**
and the broader sidebar **Metadata Review** (resolve year-ambiguous imports
and titles a provider left without any TMDB identity at all, with or without a
year; its local-first TMDB search also powers an inline **Find TMDB match**
picker in Duplicate Finder; an **Existing matches** view compares an incoming
title with same-named catalog titles so you can merge, keep separate or archive
in bulk, and **User Merge** applies a TMDB result only when exactly one candidate
is found) alongside its
sibling **Incorrect TMDB IDs** (a stored id TMDB itself now confirms is
gone), **Suspect TMDB IDs** (placeholder ids like 999999 that a provider
stamped on many unrelated titles — never auto-merged, and clearable in one
click), and **Orphan Checker** (finds dead rows a provider deletion can
leave behind — a series whose only source provider no longer exists, or
movies/episodes with zero sources at all).
Every movie/series can also be manually renamed or have its year corrected
from its own detail view, for whatever a provider's own catalog data got
wrong with no other way to fix it — including setting its TMDB id directly
when you already know the correct match, and (for a series) editing an
individual episode's name/number, or filling one series' episode names from TMDB
(**Use TMDB episode titles**, with a preview first). **Apply TMDB Titles** (Movies/TV Shows
toolbar) does this in bulk for every already-confirmed TMDB match at once,
instead of one item at a time. **Episode list preloading** (on by default; Configuration → Refresh Schedule)
quietly fetches episode lists for Xtream Codes providers in the background, up
to 100 shows per provider every 15 minutes, one request every 3 seconds; set
*Shows per batch* to 0 to turn it off; **Curation & Maintenance → Episode discovery** shows
its progress with a Cancel button, and **Sync History** lists every catalog import with what it
added or changed (both by @knmplace). **Client Title Format** (Curation &
Maintenance) is a separate, ongoing setting to have VOD clients see a
"(Year)" suffix on every title, independent of the pool's own stored data.

**Finding and bulk-fixing titles.** The **No TMDB ID** button on the Movies and
TV Shows pages lists every title that still has no TMDB match, including
year-bearing ones (Metadata Review lists those too), with a note on whether
automatic matching is running. Open a title and click **Find TMDB match** to search
TMDB and pick the right entry in one click. **Select all
filtered** selects everything matching the current filters across all pages, so
**TMDB episode titles** (preview first, then Apply) can run over a whole library
or a filtered slice, and the result names the series that had no TMDB match.

![No TMDB ID filter, Select all filtered and Remove from category](docs/screenshots/no-tmdb-filter-and-remove.png)

![Bulk TMDB episode titles preview naming the series with no TMDB match](docs/screenshots/bulk-episode-titles.png)

**Automatic TMDB Episode Titles** (Curation & Maintenance) keeps episode names
filled in as a provider adds episodes: hourly, it replaces blank or placeholder
names from TMDB for the series you've already applied titles to (or every
series with a TMDB id, or off), using the local TMDB library first so a normal pass costs
no TMDB requests. A real provider name, or one you set or locked, is never changed.

![Automatic TMDB Episode Titles settings](docs/screenshots/auto-episode-titles.png)

**Genre Categories** (Curation & Maintenance) replaces provider categories like
"EN - ACTION & WAR" with plain genres in one click: pick genres from your
library and it creates a smart category for each (rule: *genre contains …*, so a
title in several genres appears in each).

![Genre Categories picker](docs/screenshots/genre-categories.png)

**Smart categories** take several values in one rule (type `Action, Comedy` and choose
*any of* or *all of*; **Add condition** mixes fields), and an existing rule can be edited with
the pencil icon in Manage Categories (optionally removing titles that no longer match). See the
[User Guide](USERGUIDE.md#managing-categories).

![Adding a smart category with several values](docs/screenshots/categories-multi-value.png)

**Removing titles from a category** without archiving them: with a category
chosen in the dropdown, use the per-row **Remove from category** button, **Remove
selected from category**, or **Remove all filtered from category**. The title
stays in the pool, and the removal sticks — a smart rule, list sync or AI
evaluation won't put it back (use **Allow them again** to undo).

**Flag as wrong content** (the flag icon on any movie, series, episode, or
individual source) reports "this isn't actually what its label says" —
Curation & Maintenance's **Flagged Content** queue lists everything flagged
across the whole catalog in one place. Resolving there just clears the
flag; fix the actual mismatch (rename, re-match TMDB, move/remove the wrong
source) from the item itself first.

**Category List Sync** (Manage Categories → the list icon on any category)
auto-populates a category from one or more public lists — a TMDB List,
an MDBList list, or one of TMDB's built-in charts (Top Rated, Popular, …),
mixed freely on the same category — matching each
list entry against your pool by TMDB id first, falling back to a forgiving
title+year match. Two sync modes: **Add only** (default) never removes
anything already placed, for a curated category you're still hand-tuning;
**Mirror** also removes anything no longer on any linked list, keeping the
category an exact reflection of its source(s) (e.g. a "Top 100" list that
cycles over time) — skipped for that pass if any linked source's fetch
fails, so a transient error never looks like "everything's gone." Lists of
any length are fetched in full. A category only re-syncs on its own once you set
Configuration → Refresh Schedule → **List Sync (hrs)**, the one setting that schedules every
list-linked category at once (blank = off, the default;
otherwise use **Sync now**), and titles that drop off a list or chart are only
removed in **Mirror** mode.

![TMDB Chart as a List Sync source](docs/screenshots/category-list-sync-tmdb-chart.png)

**Auto-create categories** (per provider, Providers → *Auto-create
categories*) creates a Smart Category for every distinct category name a
provider reports on import, matched via that item's own provider-category
tag — so your VOD & DVR Manager categories mirror the provider's own grouping
without hand-building a rule for each one. Two providers that both have a
category literally named "Comedy" share one VOD & DVR Manager "Comedy" category
rather than creating a duplicate. Never overwrites a category you've already
built by hand with the same name — it only ever fills in what's missing.

![Auto-create categories checkbox on a provider](docs/screenshots/provider-auto-create-categories.png)

**Archive new categories** (per provider, next to *Auto-create categories*)
auto-archives any category a provider reports for the first time, catching
it before it lands in your library instead of after — off by default, and
never retroactively archives a category the provider was already reporting
before you turned it on. Archived content stays archived on later imports
until you turn the setting off.

**Exclude Categories** (per provider) previews any change before it is saved:
you see which categories are being added or allowed again and how many stored
sources and cards would be affected, then confirm saving, and finally confirm a
separate cleanup. Saved categories are skipped at import so they don't come back.

![Exclude Categories preview](docs/screenshots/exclude-categories-modal.png)

**Stream priority** (Curation & Maintenance → *Stream Priority*) controls
which of a pool item's multiple real sources gets used first when more than
one provider has the same content: by provider priority (today's default),
by detected quality (4K/1080p/HD, sniffed from the source's own name/
category), or either one as primary with the other as tiebreaker.

![Stream Priority selector](docs/screenshots/stream-priority.png)

Full details and screenshots for each in
[USERGUIDE.md](USERGUIDE.md#11-curation-tools).

## Credits

[![TMDB](frontend/public/tmdb-logo.svg)](https://www.themoviedb.org)

This product uses TMDB and the TMDB APIs but is not endorsed, certified, or otherwise approved by TMDB.
You supply your own TMDB API key and are responsible for following
[TMDB's API terms of use](https://www.themoviedb.org/api-terms-of-use) -- notably that information obtained from
TMDB may not be cached for longer than 6 months.

The optional local TMDB library is off by default (turn it on from the TMDB Library page). When enabled, it keeps details for current
catalog titles and the most popular TMDB titles, refreshes them after 150 days, and automatically removes
170-day-old records. Its cleanup screen always provides a preview
before deleting anything. With it on, titles a provider sent without a TMDB ID are
matched by name and year in the background (never guessing: uncertain ones go to
Metadata Review), so the same title from different providers merges into one card.
