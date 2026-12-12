# VOD & DVR Manager — User Guide

A complete walkthrough: install it, connect your real sources, wire it into
Dispatcharr (one instance or several), lock it down, and use the curation
tools day to day. For a quick technical reference instead of a guided
walkthrough, see [README.md](README.md).

> Screenshots in this guide have provider names, IP addresses, hostnames,
> and account identifiers replaced with placeholders (`Provider A`,
> `203.0.113.10`, `provider-a.example.com`, etc.) — your own screen will show
> your real provider names and data in their place.

## Table of contents

1. [What VOD & DVR Manager does](#1-what-vod-manager-does)
2. [Prerequisites](#2-prerequisites)
3. [Installation](#3-installation)
4. [First-run setup](#4-first-run-setup)
5. [Adding your first provider](#5-adding-your-first-provider)
   - [Library sources — local folders, SMB, SFTP, and cloud storage](#library-sources--local-folders-smb-sftp-and-cloud-storage)
6. [Connecting Dispatcharr](#6-connecting-dispatcharr)
7. [DVR recordings](#7-dvr-recordings)
8. [Security hardening](#8-security-hardening)
9. [Browsing and managing your catalog](#9-browsing-and-managing-your-catalog)
10. [AI-assisted features](#10-ai-assisted-features)
11. [Curation tools](#11-curation-tools)
12. [TMDB integration](#12-tmdb-integration)
13. [Backup and restore](#13-backup-and-restore)
14. [Troubleshooting](#14-troubleshooting)

---

## 1. What VOD & DVR Manager does

VOD & DVR Manager pulls movies and TV shows from whatever real sources you have —
one or more Xtream-Codes (XC) IPTV providers, a Plex server, an Emby or
Jellyfin server — and merges them into a single deduplicated catalog (the
*pool*). It then re-exposes that pool as its own XC-compatible server, so
Dispatcharr (or any other XC client) can pull it in exactly like it would
pull in a real provider.

```mermaid
flowchart LR
    subgraph Sources["Your real sources"]
        XC1["XC provider #1"]
        XC2["XC provider #2"]
        PLEX["Plex server"]
        EMBY["Emby / Jellyfin"]
    end

    subgraph VM["VOD & DVR Manager"]
        POOL["Import → Pool<br/>(dedupe, curate)"]
        XCS["Own XC server"]
    end

    subgraph Consumers["Consumers"]
        D1["Dispatcharr<br/>(instance 1)"]
        D2["Dispatcharr<br/>(instance 2)"]
    end

    XC1 --> POOL
    XC2 --> POOL
    PLEX --> POOL
    EMBY --> POOL
    POOL --> XCS
    XCS --> D1
    XCS --> D2
```

Why this matters in practice:

- **Same movie, multiple sources.** If the same title is available from two
  different IPTV resellers (or from a reseller *and* your own Plex), VOD
  Manager treats those as multiple *sources* of one pool entry, not two
  separate catalog items — and automatically fails over between them if one
  goes down or hits its connection limit.
- **Series get the same treatment.** A series matched by more than one
  provider pulls episodes from every matching provider, not just whichever
  one matched first — so a season missing from one reseller's catalog can
  still play from another that has it, the same automatic failover movies
  already got.
- **Trailers pass through, too.** When a source provider's own catalog
  listing includes a trailer, VOD & DVR Manager keeps it and re-exposes it
  through its own XC feed, so Dispatcharr and other clients that read that
  field can show it — nothing to configure, and nothing is fetched from
  anywhere else on VOD & DVR Manager's side. In the web app, a title that has
  a trailer shows a small ▶ badge on its poster; click it to watch the trailer
  in a pop-up (see *Movies tab* below).
- **Recommended deployment**: on the same host/stack as Dispatcharr, since
  the two talk to each other constantly. It's fully capable of running on
  its own separate host too — nothing about it requires colocation, it's
  just one network hop closer if it's local.

---

## 2. Prerequisites

- Docker + Docker Compose
- `ffmpeg` — already bundled in the image, nothing to install separately
- At least one real VOD source: an XC-type IPTV provider, a Plex server, or
  an Emby/Jellyfin server
- One or more [Dispatcharr](https://github.com/Dispatcharr/Dispatcharr)
  instances to pull the resulting catalog into
- Optional but recommended: a free
  [TMDB API key](https://www.themoviedb.org/settings/api) (v3 auth) — used
  for enrichment, duplicate/year disambiguation, and the missing-artwork
  queue. The app works without one; those specific features just won't.
- Optional: an API key from Anthropic, OpenAI, and/or Google (Gemini) if you
  want the AI-assisted features (§10)

---

## 3. Installation

Create a `docker-compose.yml`:

```yaml
services:
  vod-manager:
    image: ghcr.io/jstevenscl/vod-manager:latest
    container_name: vod-manager
    restart: unless-stopped
    ports:
      - "8282:8282"
    volumes:
      - vod_manager_data:/app/data

volumes:
  vod_manager_data:
```

Start it:

```bash
docker compose up -d
```

Building from source instead of pulling the published image — e.g. for
local development against this repo — works too:

```bash
docker build -t vod-manager:local .
```

The app listens on port `8282`. All persistent state (config, credentials,
the catalog database) lives in the `vod_manager_data` volume — safe across
image rebuilds and container recreation.

**Optional environment variables** (for initial/recovery admin login —
normally you'll just set a login through the UI on first run instead):

| Variable | Purpose |
|---|---|
| `VODMANAGER_ADMIN_USER` / `VODMANAGER_ADMIN_PASSWORD` | Overrides the stored login entirely while set — useful to regain access if you're ever locked out, or to provision a login via your deployment tooling instead of the UI. |
| `DATA_DIR` | Where persistent state is stored (default `/app/data`, matches the volume mount above — only change this if you're customizing the container layout). |

---

## 4. First-run setup

On first visit, VOD & DVR Manager asks you to set an admin username and password.

![Login / account settings screen](docs/screenshots/login-settings.png)

**Set a real login here.** There's also a "Skip for now — run without a
login" option for purely LAN/VPN-only deployments that don't need it, but
skipping means **every single feature is reachable with zero
authentication** by anyone who can reach the port — your provider
credentials, AI/TMDB API keys, and a full database backup download included.
The app will show you an explicit warning and ask you to confirm before
letting you skip, precisely because this is easy to click past without
thinking about it. If there's any chance this port is ever reachable from
outside a network you fully trust, set a login now — you can always change
it later from the gear icon → *Account settings*.

Password requirements: 6+ characters minimum. Passwords are hashed with
PBKDF2-HMAC-SHA256 (260,000 iterations) before being stored — never in
plain text, and not with a fast general-purpose hash either.

---

## 5. Adding your first provider

Go to the **Curation & Maintenance** tab → *Providers*. Pick a type
(Xtream-Codes, Plex, Emby, or Jellyfin), fill in its connection details, and
click **Add**.

![Providers table](docs/screenshots/providers.png)

The **Movies** and **Series** columns show *imported / the provider's own
reported total* as of its last import (Xtream-Codes providers only). Series
count as soon as they are imported; their episodes are fetched afterwards by
enrichment, so the **Episodes** column can lag behind while a new provider
is still being enriched. Every catalog import is also recorded with its start
and finish time, outcome and summary; `GET /api/vod/sync-history/` lists the
recent runs (a run still marked running when the app restarts is closed out as
failed, "interrupted by restart").

**Deleting a provider** also removes the Dispatcharr M3U profile that VOD & DVR Manager created for it on the
VOD-relay account, so test providers don't leave profiles piling up in Dispatcharr. Only that profile is removed,
never the profiles of your real IPTV accounts, and the delete still works if Dispatcharr can't be reached.

**Add as inactive.** The add-provider form has an **Add as inactive** checkbox,
on by default. An *active* provider is imported automatically on the scheduled
catalog refresh, which for a brand-new provider means straight away — before
you've had a chance to set up **Exclude Categories**, and a full unfiltered
import of a large provider can bog the app down. Add it inactive, set up its
exclusions (the **Exclude Categories** picker still works on an inactive
provider), then click the power icon to activate it or run **Import** yourself.
Untick the box if you want the old behaviour. The Dispatcharr **Discover
Providers** dialog has the same **Add new providers as inactive** option (also
on by default); it only affects providers that import creates, never ones you
have already imported.

Each provider row also has:

- **Priority** — lower numbers are preferred when the same title is
  available from more than one source; VOD & DVR Manager tries them in order and
  fails over automatically.
- **Max streams** — a hard cap on concurrent connections VOD & DVR Manager itself
  will open against this provider (`0` = unlimited).
- **Shared Limit / Live Accounts** — if this same real subscription also
  feeds a *live TV* account somewhere in Dispatcharr, link them here so VOD
  usage and live-TV usage draw from one accurately-tracked pool instead of
  silently exceeding your real connection limit. See your provider's actual
  plan for its real concurrent-stream cap. If your subscription is split
  into several Dispatcharr profiles, see *Multiple profiles on one
  subscription* below before setting this up.
- **User-Agent override** — some providers (a real example: one popular XC
  reseller) silently drop any request that doesn't look like it's coming
  from a browser. Leave this blank unless a specific provider needs it;
  VOD & DVR Manager already sends a normal desktop-browser User-Agent by default.

Once a provider is added, click **Import catalog** to pull its listing in
for the first time. This is a metadata-only pass (name/year/category/stream
ID) — poster art, cast, and descriptions are fetched lazily per-item after
that (see *Rich Metadata* at the top of the same tab for a manual bulk-fetch
button, or just let the background refresh schedule handle it — §6 in
[README.md](README.md#refresh-schedule)). The click queues the import and
returns immediately — a confirmation names the queue position, and you can
keep using the rest of the app right away instead of the page locking up
for the whole catalog pull. Live progress (and any other provider still
ahead of it) shows in the sidebar **Status** widget (§9 below); clicking
**Import catalog** again on a provider already queued or importing just
confirms it's already in progress instead of double-queueing it.

**Plex/Emby/Jellyfin: only Movies and TV Shows libraries are imported.** A
library's own **Content type** setting (in Plex/Emby/Jellyfin's own library
manager) is what tells VOD & DVR Manager whether it's a movie library, a TV
show library, or something else — a library added as "Mixed content" or
"Home Videos" reports neither, so none of its items can be imported. If a
library you expected to see content from doesn't show up after importing,
check that library's Content type is explicitly set to Movies or TV Shows;
the import result now calls out any library it couldn't classify by name so
this is visible instead of silently importing nothing.

**Plex: sources Plex no longer has are cleaned up.** After a successful Plex
import, the provider's sources are compared with everything Plex reports.
Movies and shows that are gone (a deleted library, or a file whose Plex part
key changed) have their old sources removed, along with a removed show's
episode sources; a title another provider still supplies stays, and sources
from libraries Plex still has but you excluded are left alone. If Plex
reports nothing at all (for example while it is restarting or rescanning),
the cleanup is skipped for that import.

**Jellyfin: some installs don't alias the `/emby/*` compatibility paths.**
VOD & DVR Manager talks to Emby and Jellyfin through the same client, since
they share almost the entire API surface — including `/emby/*` path aliases
Jellyfin kept for legacy Emby-client compatibility. Not every Jellyfin
install has those aliases available, though; if adding a Jellyfin provider
fails on the library-detection step, VOD & DVR Manager now automatically
retries against Jellyfin's native (unprefixed) paths and remembers that
choice for the rest of the request. It also sends the API key as a query
parameter, the `X-Emby-Token` header, and Jellyfin's native
`Authorization: MediaBrowser Token="…"` header, since different servers
accept different ones — Jellyfin 12.1, for example, rejects the first two
and only accepts the native header. The library listing needs an
administrator-level API key; if the server answers 401/403 the log now says
the key was rejected or lacks admin rights.
Providers of type **Jellyfin** use Jellyfin's own unprefixed API paths
(`/Videos/…`, `/Items/…`) for streams, posters and playback reporting —
the `/emby/*` aliases are gone on Jellyfin 12.1 — while **Emby** providers keep
the `/emby` prefix. If a Jellyfin provider still can't
import after this, it's worth checking whether anything sits in front of
your Jellyfin server (a reverse proxy, an auth gateway) that might be
altering the request before it reaches Jellyfin itself.

### Library sources — local folders, SMB, SFTP, and cloud storage

Besides XC/Plex/Emby/Jellyfin, a provider can also be a **Folder** — your own
media files, read directly instead of pulled from an IPTV panel. Pick
**Folder / SMB / SFTP / Cloud** as the provider type, then pick which of
seven backends it actually is:

- **Local folder / mounted path** — a directory already reachable inside the
  VOD & DVR Manager container (a bind mount, or a Docker named volume — an NFS
  share works this way too, mounted via a Docker volume with the `nfs`
  driver, or a plain OS-level NFS mount bind-mounted in). Same "what path
  goes in the field" rule as DVR's path field above: it's the path *as seen
  from inside the container*, not on your host.
- **SMB / CIFS share** and **SFTP server** — reached directly, no host mount
  needed. Give it the host, and for SMB the share name; a username/password
  and an optional path-within-the-share round it out.
- **S3-compatible** (AWS, MinIO, Wasabi, Backblaze B2, and similar) — an
  access key/secret key pair, a bucket, and for anything other than AWS
  itself, that provider's own endpoint URL.
- **Google Drive**, **Dropbox**, **Box** — see *Connecting a cloud account*
  below.

![Library provider form showing the backend selector](docs/screenshots/library-provider-form.jpg)

Whichever backend, **Import catalog** works the same as any other
provider: it walks the folder/share/bucket, parses each file's name for a
title, year, and season/episode, and matches it against TMDB. A rescan
picks up new and removed files; your media itself is **never deleted or
modified** by anything in VOD & DVR Manager, regardless of what happens on the
catalog side.

**Matching is intentionally conservative.** A file's name has to match a
TMDB title (and year, if one's in the name) exactly before it's
auto-matched — anything less certain, or genuinely ambiguous (two different
real titles sharing a name), lands in **Missing Artwork** or **Needs
Review** (§11) like any provider-side unmatched item, for you to pick from
or correct by hand. Once fixed there, that decision survives future
rescans — it won't get silently re-matched to something else, or re-run
through TMDB again. For certainty with zero ambiguity, name/tag files the
way Plex and Jellyfin already do: a trailing `{tmdb-12345}` (or
`[tmdbid=12345]`) in the folder or file name skips matching entirely and
uses that id directly.

**NFS has no equivalent of its own here** — there's no "NFS" option in the
backend list, because the tool this feature is built on (rclone) has no NFS
client at all. An NFS share is still fully supported, just through the
**Local folder** backend above: mount it as a Docker named volume (`driver:
local`, `opt: type=nfs`) or an OS-level NFS mount, bind-mount that into the
container, and point Local folder at wherever it lands inside the
container.

#### Connecting a cloud account

Google Drive, Dropbox, and Box all use the same OAuth-token approach, and
VOD & DVR Manager never sees your actual login for any of them — you run a
one-time command yourself, on your own machine, that opens your real
browser to that provider's own real login page:

```
rclone authorize "drive"      # Google Drive
rclone authorize "dropbox"    # Dropbox
rclone authorize "box"        # Box
```

(Install rclone from [rclone.org/downloads](https://rclone.org/downloads/),
or run it via Docker: `docker run --rm -p 53682:53682 rclone/rclone
authorize "dropbox"`.) Log in and approve access in the browser window that
opens; the command then prints a JSON token. Paste that whole blob into the
**token** field on the provider form, along with an optional path if you
only want a specific folder within that account. Nothing else is needed —
VOD & DVR Manager stores the token encrypted at rest, the same way it already
stores every other provider credential.

**Google Drive specifically:** rclone's own default app registration is
being retired during 2026 (`rclone authorize "drive"` prints a warning
about this). If Drive access stops working, the fix is registering your
own small OAuth client in Google Cloud Console and supplying its client ID
in the provider form's optional **client ID** field — see
[rclone.org/drive/#making-your-own-client-id](https://rclone.org/drive/#making-your-own-client-id).

**Box** uses the identical mechanism as Drive/Dropbox but hasn't been
verified against a real Box account as of this release — it should work,
but if you hit anything odd, that's the one to report first.

**MediaFire is not supported.** It isn't one of the storage backends rclone
(the tool this feature is built on) implements, so there's no way to add it
as a provider through this mechanism.

### Excluding content on import

If a provider's catalog includes languages or categories you don't want in
your library at all — especially relevant for a provider with a very large
catalog, where manually cleaning up after the fact isn't practical — VOD
Manager can auto-archive matching titles the moment they're imported (or
re-imported), instead of only being able to filter them out after the fact.
Archived, never deleted: still fully browsable/playable/categorizable if you
ever change your mind, just out of the way by default.

**Language** (Curation & Maintenance → *Import Language Exclusion*) is
global — the same rule applies to every provider, since the languages you
don't want almost never depend on which provider a title came from. A
searchable checklist, not a typed list: it shows every language-style prefix
code actually seen across your pool right now (`AR`, `FR`, `EN`, and so on),
each with a friendly name where one's known and a live count of how many
titles currently carry it, so you're picking from what's really there instead
of guessing codes. Search, **Select visible** / **Deselect visible**, and
shift-click to select a range all work the same way as the provider category
picker below. Codes are recognized whether a provider tags titles with a pipe
(`AR| Movie Title`), a colon (`AR: Movie Title`), or a dash (`FR - Movie
Title`) — colon/dash-style matching only ever applies to a known language
code, never any two-to-six-letter prefix, so it won't misfire on a real title
like *Kill Bill: Volume 1*, *CSI: Miami*, or *Spider-Man*.
There's also a toggle to exclude any title with non-Latin-script characters in
its name.

![Import Language Exclusion settings](docs/screenshots/import-language-exclusion.png)

**Country** (Curation & Maintenance → *Import Country Exclusion*) is the
same idea as Language above, just keyed on a title's trailing `(XX)`
country-of-origin tag instead of a leading language prefix — a separate
provider convention (`Married at First Sight (NZ)` vs. `EN| Married at
First Sight`), so it's its own picker rather than folded into the language
one. Most useful for an internationally-franchised show that imports
several genuinely different country editions under one base title: check
the editions you don't want and only those get auto-archived, everything
else stays untouched. Same searchable-checklist pattern as Language, with
live counts pulled from what's actually in your pool right now.

**Category** (the **Exclude Categories** button on each provider row) is
per-provider, since available categories genuinely differ from one provider
to the next — the picker shows exactly what that provider itself calls its
categories, fetched live, not a guessed or fixed list. Same search/select-
visible/shift-click pattern as the language picker. A standalone
**Uncategorized** checkbox above the category list catches the case some
providers hit where an item is reported with no category at all — since
that has no name to match against, it can't be caught by picking specific
categories and needs its own switch.

![Exclude Categories picker for a provider, showing the change preview](docs/screenshots/exclude-categories-modal.png)

Changes go through a **preview first**: tick or untick categories and click
**Preview changes**. Nothing is saved or deleted at that point — the dialog
lists the categories being newly excluded or allowed again and how many
stored sources, episode sources and cards the change would affect. Then
**Confirm & save exclusions** saves the list (a separate confirmation), and
only after it is saved does **Apply cleanup** appear, which removes what the
preview showed. Saving alone never deletes stored content.

On Xtream-Codes providers, categories in the saved list are **skipped
during import** — their movies and series are not created at all, so they
don't come back after a cleanup. Cleanup removes that provider's sources in
the excluded categories; a movie or show that another provider also carries
stays, one left with no source is deleted, and anything you curated by hand is
never touched. The preview and the cleanup always report the same counts.
Cleanup is XC-only: for Plex/Emby/Jellyfin the exclusion still applies to future
imports, but existing content is not removed.

The Language and Country rules above work the same way on Xtream-Codes
providers: a matching title is **skipped during import** and counted with the
excluded titles, instead of being created archived and removed again on every
import. On Plex/Emby/Jellyfin, matching titles are still auto-archived.

If a provider's own category list has drifted since you last set exclusions
(a category renamed or removed on their end), the picker calls those out
separately — "N saved exclusions no longer reported by this provider" — with
a one-click **Remove stale** action, instead of silently folding them into
the selected count where they'd make the numbers look wrong.

**Archive new categories** (checkbox next to each provider, alongside
*Auto-create categories*) goes a step further: instead of a category you
have to notice and exclude by hand, any category a provider reports for the
first time gets auto-archived the moment it's discovered, same as
Dispatcharr's own "auto-archive new VOD categories" behavior. Off by
default, and turning it on never retroactively archives categories the
provider was already reporting before you enabled it — only ones that show
up for the first time on a later import (a provider's very first import
archives nothing, since every category would count as new). Content in an
auto-archived category **stays archived on every later import** until you
turn the setting off, which un-archives it on the next import; you can also
un-archive individual items by hand.

Turning either of these on only affects **future** imports by default. If
you already have a large catalog and want the new rules applied
retroactively, click **Apply rules to existing catalog now** — this
re-imports every active provider to pick up the current rules across
everything already in your pool, which for a very large catalog can take a
while (the same cost as a normal full catalog import). Progress shows live
("Provider 2 of 5 — syncing Mega-OTT…"), and the final summary reports real
per-provider counts: how many titles were newly archived by the rules you
just set, not just how many providers finished.

**Language** exclusion applies to Plex/Emby/Jellyfin imports too, not just
Xtream-Codes (XC) providers. **Category** exclusion now does too: for a
Plex/Emby/Jellyfin provider, the picker lists that provider's own library
sections (Plex) or virtual folders (Emby/Jellyfin) instead of an XC-style
category list — e.g. exclude a "Music Videos" or "Home Videos" library the
same way you'd exclude an XC category. **Archive new categories** and
**Auto-create categories** remain XC-only for now — those need their own
design pass for what "newly discovered" means for a library-based source.

### Enabled Playback Languages

A second, *separate* language control (Curation & Maintenance → **Enabled
Playback Languages**), easy to confuse with Import Language Exclusion above
but built for a different job: that one is a one-way, import-time archive
rule; this one is a **live playback/export filter**, instantly reversible,
that never archives or touches any row in your pool. A checkbox list of
every source language detected across your catalog (English, French,
Arabic, and so on), each with its own live title count. Unchecking a
language immediately hides any movie or episode whose *only* source is that
language from playback and the exported Dispatcharr catalog — nothing is
deleted, and re-checking it brings that content back instantly. A
movie/series with at least one source in a still-enabled language stays
fully visible either way, even if it also has sources in languages you've
unchecked. Content a provider tags **[MULTI-LANG]** (category) or **[MULTI-SUB]**
(title) is multi-track, so it is classed as its own **MULTI** language and is
never hidden by this filter, whatever languages you leave enabled. A language
tag in a provider's category name is read whether it leads (`[KR] Series`) or
trails (`Series Korean [KR]`); non-language tags such as `[4K]` or `[HD]` are
ignored. Episode lists are also not fetched for sources in a language you have
unchecked (saving provider calls); re-checking the language queues them again.
Existing catalogs pick this up from [Language Backfill](#language-backfill-and-language-split)
(Curation & Maintenance), which re-tags already-imported sources.

Use Import Language Exclusion when you never want a language cluttering
your pool at all; use Enabled Playback Languages when you just want to
narrow what's currently exported/playable without deciding anything
permanent about content you might want back later.

**Primary Language** — right below it, a dropdown and **Save primary
language** button pick one language as the default for language detection and
correction (it starts as English). It must be one of your enabled playback
languages; unchecking the language you had chosen moves the choice to the
first language still enabled. Right now it is the language the
[Unknown Language Review](#language-mismatch-report) pre-selects.

![Curation & Maintenance with its sections collapsed, and the Primary Language setting open](docs/screenshots/primary-language-config.png)

### Multiple profiles on one subscription

Some XC resellers split a subscription into several Dispatcharr "profiles"
so more than one connection can be open at once. This trips people up, so
here is the **one rule that decides everything else** — or skip the manual
counting below entirely and let VOD & DVR Manager read your real setup straight
from Dispatcharr; see *Discovering providers automatically* in §6:

> **Add exactly one provider row per distinct login (username+password
> pair) — never one row per Dispatcharr profile, and never one row per
> concurrent connection.** How many connections that one login is good for
> is a *setting* on its single provider row (Shared Limit + Live Accounts),
> not a reason to create more rows.

This is because VOD & DVR Manager's connection-limit pooling mirrors Dispatcharr's
own connection-fingerprint pooling exactly: it only pools two provider rows
together when their username **and** password match **exactly**. Rows with
different credentials are never pooled with each other, no matter how they're
labeled or grouped in Dispatcharr.

**Step 1 — count your distinct logins, not your profiles or connections.**
Ask your provider (or check what you were actually given): how many
different username/password pairs do you have? That number is exactly how
many provider rows you need. Ignore how many Dispatcharr profiles or total
concurrent connections you have — those numbers are irrelevant to this step.

**Step 2 — for each distinct login, set up its one provider row correctly:**

1. Add **one** provider row using that login's username/password.
2. Set **Max streams** and **Shared Limit** to that login's real connection
   cap (how many connections *this one login* — not your whole
   subscription — is allowed to have open at once; see your provider's
   plan).
3. Under **Live Accounts**, link this row to *every* Dispatcharr profile
   that was created using this same login. If this login only has one
   Dispatcharr profile, link that one; if it was split into several profiles
   for connection-management purposes, link all of them to this same single
   row.
4. Click **Import catalog** on this row.

**Step 3 — repeat Step 2 for every other distinct login**, but skip the
**Import catalog** click if that login serves the identical catalog as one
you already imported (the common case for multiple logins from the same
reseller). Importing the same catalog more than once creates real duplicate
rows in your pool — see *Duplicate Finder*, §11.

**Worked examples:**

| Situation | Distinct logins | Provider rows needed | Import catalog on |
|---|---|---|---|
| One login, split into 5 Dispatcharr profiles for 5 connections ("5x1") | 1 | **1**, Shared Limit = 5, linked to all 5 profiles | that 1 row |
| 5 logins, each with its own username/password, 1 connection each | 5 | **5**, each Max streams = 1, nothing linked between them | just 1 of the 5 |
| 5 logins, each *also* split into 5 Dispatcharr profiles ("5x5" = 25 connections total) | 5 | **5** (not 25 — one per login), each Shared Limit = 5, each linked to its own 5 profiles | just 1 of the 5 |

The number of Dispatcharr profiles or the total connection count never
determines the number of provider rows by itself — only the number of
distinct logins does.

### Native sub-accounts — one provider row per subscription, not per login

Everything above still works and is the safest description of the
underlying model, but if your logins all serve the **same catalog** (the
common case — multiple logins from the same reseller), you no longer need
a separate provider row for each one. A single provider can hold multiple
**sub-accounts**, each with its own real username, password, and
connection limit — the same idea as Dispatcharr's own M3U profiles, built
natively into VOD & DVR Manager.

Expand a provider row on the Providers page and use the **Sub-accounts**
panel:

1. Add each distinct login as a sub-account under the one provider, with
   its own **Max streams** (0 = unlimited).
2. Only import the catalog once, on the parent provider — sub-accounts
   share its content pool, they don't get their own.
3. VOD & DVR Manager tries active sub-accounts in order and uses the first
   one with a free slot when opening a stream, then fails over to the
   next — matching Dispatcharr's own default-then-next-profile behavior.
   Deactivate a sub-account (e.g. a login that's temporarily suspended)
   without touching the rest of the provider.

This replaces the "5 logins → 5 provider rows" pattern in the worked
examples above with "5 logins → 1 provider row, 5 sub-accounts" — fewer
rows to manage, one place to import/curate the catalog, same connection
accounting underneath.

**Already set up the old way?** Use **Merge Providers** (Providers page →
*Merge Providers* button) to fold your existing separate provider rows
into one. Pick a primary provider and the other rows to merge in as its
sub-accounts — content is never deleted, every source re-points to the
primary, and Dispatcharr live-account links move over automatically. If
the same piece of content genuinely exists on both providers (a real
collision, not a duplicate), it's left on the old row and reported back so
you can resolve it by hand; the old row is only removed once fully empty.

---

## 6. Connecting Dispatcharr

VOD & DVR Manager distinguishes two separate relationships with Dispatcharr, both
configured under **Configuration**:

- **Connected Instances** — *who's allowed to pull from VOD & DVR Manager.*
- **Dispatcharr Connections** — *who VOD & DVR Manager itself reaches out to*, to
  push connection-limit data and check live-TV viewer counts for the
  shared-limit coordination mentioned above.

A single Dispatcharr instance is usually both at once. They don't have to
match — you can have an instance that only pulls, and a connection VOD
Manager only reaches out to for coordination.

![Connected Instances and Dispatcharr Connections](docs/screenshots/configuration-dispatcharr.png)

**A fresh install starts with two categories already in place**: "All
Movies" and "All TV Shows", smart categories that automatically include
everything in your pool and stay current as new content is imported — no
manual step needed. This exists because Dispatcharr's VOD refresh aborts
entirely (rather than syncing an empty catalog) if it gets back zero
categories, so a brand-new instance always has something to sync against
from the start. The first time you see the app, you'll be asked once
whether 18+ content should be included in those two categories — it's
excluded by default until you answer. You can still build your own
categories (Manage Categories) on top of, or instead of, these two.

Separately from category placement, every movie's 18+ status (from the
Language Filter's category-name detection, or a manual toggle on the movie
itself) is also passed straight through to Dispatcharr on every VOD sync,
via the same field Dispatcharr (v0.29.0+) uses for its own per-profile
"Hide Mature Content" setting. This means a Dispatcharr profile with mature
content hidden won't see a flagged movie regardless of which category it's
placed in on the VOD & DVR Manager side — the two controls are independent,
and this one requires no setup here, it's automatic. Note this currently
covers **movies only**: Dispatcharr itself has no equivalent flag for
series yet.

### Before you start: remove existing provider VOD from Dispatcharr

If any of your providers are already connected directly in Dispatcharr with
VOD enabled, turn that off first. Otherwise you end up with the same movies
and series pulled in twice — once straight from the provider, once again
through VOD & DVR Manager's own pool — competing for the same groups.

Do this **one provider at a time**, not all at once — running it across
every provider simultaneously can cause database issues.

For each provider:

1. Open that provider's settings in Dispatcharr and go to **Groups → VOD -
   Movies**, click **Deselect Visible**, then switch to the **VOD - Series**
   tab and click **Deselect Visible** there too. Click **Save**, then
   refresh the provider and wait for it to finish refreshing its VOD before
   continuing.
2. Go back into that provider's settings and turn off **Enable VOD
   Scanning**.
3. Move on to the next provider and repeat steps 1–2. Don't start the next
   one until the current provider's refresh has fully finished.

Once every provider is done, open the **VODs** modal in Dispatcharr and
confirm both Movies and Series are empty. Only then are you ready to attach
VOD & DVR Manager as the new source.

### Connecting a single instance (the easy way)

Under *Dispatcharr Connections → Connect a new instance*, give it:

- A label of your choosing
- That Dispatcharr instance's own URL and an **admin API token** from it
- VOD & DVR Manager's own URL, **as reachable from that Dispatcharr instance** —
  this is not always the same URL you're viewing VOD & DVR Manager at yourself. A
  co-located instance (same Docker network/host) might use an internal
  hostname; a remote one needs your real public/VPN-reachable URL.

Click **Connect**. VOD & DVR Manager automatically:

1. Creates its own high-entropy client credentials
2. Creates the Dispatcharr-side XC M3U account for you, capped at 50
   concurrent streams at the account level (generous on purpose — your real
   per-provider limits are enforced separately, per source, not here), with
   its refresh interval set to 4 hours — Dispatcharr's own default for a
   new M3U account is 0 (disabled), which would otherwise mean it never
   auto-refreshes on its own

The only thing left is on Dispatcharr's own side: open the new M3U account,
enable VOD, and pick which groups/categories to turn on — the same setup
any other source needs.

### Connecting multiple instances

Repeat the same "Connect a new instance" flow for each additional
Dispatcharr instance — a household/production instance and a
testing/staging one, for example, or fully separate deployments for
different audiences. Each gets its own independent credential pair under
*Connected Instances*, so revoking or regenerating one never touches the
others.

**Per-instance category access control**: Dispatcharr has no per-user VOD
split of its own — everyone on a given Dispatcharr instance sees whatever
that instance's M3U account can see. To give one instance (or one end-user
IPTV app pointed straight at VOD & DVR Manager, bypassing Dispatcharr entirely) a
*restricted* catalog — a kids-only view, for example — set that instance's
*Category access* under *Connected Instances* to a specific set of
categories instead of leaving it at "— all —". (The picker has **Select all**
and **Select none**, so to hide just a few categories, click Select all and
untick those.) This is enforced everywhere
that credential is used (catalog listing, detail lookups, and the actual
stream), not just hidden from a browse UI — a restricted client can't reach
disallowed content even with a raw copied stream URL.

![The category access picker with Select all and Select none](docs/screenshots/category-access-select-all.png)

### Discovering providers automatically

Once a **Dispatcharr Connection** exists (above), you don't have to type in
provider credentials by hand at all — click **Discover** on that
connection's row instead. This reads every real XC login Dispatcharr
already has configured on it — one entry per Dispatcharr "profile", since a
single Dispatcharr account can represent several separate real logins that
way (see *Multiple profiles on one subscription*, §5) — and shows you
exactly what it found: real base URL, username, and max streams, straight
from Dispatcharr, nothing to retype.

![Discover Providers modal, usernames masked](docs/screenshots/discover-providers.png)

Check the ones you want and click **Import selected**, or **Select all
valid logins** to grab everything in one click. A profile whose credential
rewrite pattern couldn't be cleanly parsed is listed but greyed out with an
explanation rather than guessed at — configure that one manually instead.
This is deliberately a review-and-import step, not a silent background
sync: nothing gets added as a provider until you choose it here.

**Re-check credentials** re-runs the same read against Dispatcharr and
updates any provider whose real password has since rotated on Dispatcharr's
side, without touching anything else you've set on that provider (priority,
category exclusions, shared limit, etc.). Already-imported profiles show as
"already imported" rather than being offered again.

### Emby and Jellyfin: the .strm export

Emby and Jellyfin can't use the Xtream (XC) API for movies and shows — that
is what Dispatcharr, TiviMate and similar players speak. They build libraries
from **folders**, and the standard way to put streamed content in a folder is a
`.strm` file: a one-line text file holding a stream URL. **Configuration →
Emby / Jellyfin Library (.strm export)** writes your curated library as a tree
of those files into a folder you mount into the media server. Each file points
back at VOD & DVR Manager's own `/movie/…` and `/series/…` stream URLs, so
playback still goes through VOD & DVR Manager and keeps its source failover.

![The Emby / Jellyfin Library (.strm export) card](docs/screenshots/strm-export.png)

**Setting it up**

1. **Share a folder between the two containers.** Mount the same volume into
   VOD & DVR Manager (read-write) and into Emby/Jellyfin (read-only is enough).
   For example, in your compose file:

   ```yaml
   services:
     vod-manager:
       volumes:
         - vod_manager_data:/app/data
         - strm_library:/strm          # export writes here
     jellyfin:                          # or emby
       volumes:
         - strm_library:/strm-library:ro   # the media server reads here
   volumes:
     strm_library:
   ```
2. **Create a dedicated XC user** under *Connected Instances* (e.g. "Jellyfin").
   Its username and password are written into every `.strm` file, so don't use
   one you hand out elsewhere. Give it a **Category access** list to export only
   some categories. If you set an **IP allowlist** on it, include the media
   server's address or playback is refused.
3. In the export card set the **Output folder** (the path *inside the VOD & DVR
   Manager container*, e.g. `/strm`), the **base URL** the media server uses to
   reach VOD & DVR Manager (e.g. `http://vod-manager:8282` on a shared Docker
   network, or `http://192.168.1.10:8282`; not `localhost` unless they share a
   host network), and pick the XC user. Click **Save settings**.
4. Click **Preview** to see the counts without writing anything, then
   **Export now**.
5. In Emby/Jellyfin add two libraries: **Movies** pointing at `<mount>/Movies`
   and **TV Shows** pointing at `<mount>/Shows`. If a library looks empty right
   after you create it, run **Scan Library** once more — the first scan can run
   before the files have finished appearing.

**What gets exported.** The same items an XC client would see: placed in an
active category, with a playable source in one of your enabled languages, not
blocked by Stream Recovery, and inside the chosen XC user's category access.
A movie in several categories is written once.

```
Movies/Title (Year) [tmdbid-123]/Title (Year).strm
Shows/Show (Year) [tmdbid-456]/Season 01/Show - S01E01.strm
```

The TMDB id in the folder name lets Emby/Jellyfin match the right title without
guessing from the name. Items **without a confirmed TMDB id are skipped** by
default because media servers match them poorly; turn on **Include items with no
TMDB id** to put them under `Movies/Unmatched` and `Shows/Unmatched` instead.
(Titles and episode names Emby/Jellyfin shows are its own — it downloads them
from TMDB itself, so a new item can show its file name until that download runs.)

**Keeping it current.** Set **Auto-export every N hrs** to re-run it on a
schedule (0 = only when you click Export now). A re-run only writes files that
changed, so media-server rescans stay cheap. With **Remove files for items that
left the library** on, `.strm` files for items you've since removed or archived
are deleted, along with folders left empty. Only `.strm` files under `Movies`
and `Shows` that this export manages are ever removed — anything else in the
folder is left alone.

**Safety.** The exporter refuses an output folder that already contains other
files and wasn't created by it (it leaves a small `.vod-manager-strm-export`
marker file), so pointing it at the wrong folder can't touch your other media.
Only one export runs at a time. Tested against Jellyfin 12.1.0; Emby uses the
same folder naming convention.

---

### Downloading files into a library folder

The .strm export links to your providers' streams. If you would rather keep real
files, **Download Configuration → Downloads** saves movies and episodes to a folder, named
the way Emby, Jellyfin and Plex expect (`Movies/Title (Year) [tmdbid-N]/Title (Year).mp4`,
`Shows/Show (Year) [tmdbid-N]/Season 01/Show - S01E01.mp4`). The `[tmdbid-N]` tag
helps your media server match the right title; untick **TMDB id in folder names**
to get plain `Title (Year)` and `Show (Year)` folders instead. File names never
include it.

**It is off by default.** Saving a provider's files is a different act from linking
to them, so nothing downloads until you turn it on, pick a folder inside the
container (mount it from the host, for example `- /mnt/media/vod-downloads:/downloads`,
then use `/downloads`) and confirm that you have the right to keep copies. Keep it a
different folder from the .strm export so titles do not show up twice.

**Separate folders for movies and TV shows.** By default files go in `Movies/` and
`Shows/` inside the download folder. If your media server mounts them separately,
set a **Movies folder** and a **TV shows folder** under *Separate folders (optional)*
(for example `/downloads/movies` and `/downloads/tv`, each a mount of its own). Movies then
go straight into the movies folder (`Title (Year)/Title (Year).mp4`) and episodes
into the TV folder (`Show (Year)/Season 01/…`), and when you set both the shared download
folder is optional. The two folders must differ from each other and from the .strm
export, and the app checks each one is writable when you save. Free space is tracked
per folder.

![The Downloads card: settings, pacing defaults and the queue](docs/screenshots/downloads-card.png)

Once on, a **Download** button appears:

- on a movie (next to *Sources*) and on a series (next to *Episodes*, with a season
  picker, and a provider preference for series that more than one provider carries),
- as a small icon on each episode, and on each individual *source*, which downloads
  exactly that provider's copy (pick the version you want when a title has several),
- in the selection bar on the Movies and TV Shows pages (**Download selected**).

![A movie's Download control, a per-source download icon and Download selected](docs/screenshots/download-buttons.png)

Downloads wait in a queue, show live progress under **Download Configuration → Downloads**, and
can be cancelled or retried. When a provider does not say how big a file is while it sends it,
the queue uses the size from a **Check quality** you ran on that source for the percentage; with
neither, it shows *size unknown* and the amount downloaded so far instead of a misleading 0%. A title already in the folder is never downloaded twice,
and a download that was interrupted (restart, dropped connection) resumes where it left
off. If a provider answers with a temporary server error (HTTP 5xx), the download waits a little
and tries that source again, resuming, before it fails over or gives up.

**Checking resolution and file size before you download.** Providers often carry the same
title in several qualities, and the list doesn't say which is which. Next to each *source*
(on a movie and on each episode) there is a **Check quality** button. Press it and the app
reads the start of that one file from the provider (a few MB, not the whole thing) and shows
what it really is, for example `1080p · H264 · 4.2 GB`. The result is saved on the source, so
it is only ever fetched once; the small icon next to it re-checks. Where a provider keeps the
information at the end of an MP4, the app also reads the end of the file. If a file still
can't be read you see its size and *resolution unreadable*, and it can be tried again later.

For a whole series or one season, use **Check quality** next to *Episodes*. That starts a
slow background job: one episode at a time, a random 30 to 60 second pause between episodes
on the same provider, and only the provider's top-priority source for each episode. Progress
shows next to the button, and **Cancel** stops it. A season of 24 episodes takes a while on
purpose. A job covers up to 30 episodes (run it again for the rest) and skips episodes that
are already checked.

![Check quality results on a series' episodes, and the background Check quality control](docs/screenshots/check-quality.png)

**Providers are protected.** A check is a real connection to your provider, so it follows the
same rules downloads and playback do:

- it never starts while a download or a viewer is using the provider's connection, or when the
  provider is at its connection limit (the button says to try again shortly);
- only one check runs on a provider at a time, with a pause between checks, and no more than
  eight on one provider in ten minutes;
- if a provider answers "slow down" (HTTP 403, 429, 458 or 509, or a "maximum connections"
  page) the provider goes on the same cooldown downloads use, and a background job **pauses and
  stays paused** until you press **Resume**. It never retries on its own;
- three episodes in a row that can't be read also pause a job.

The background job lives in memory: a restart stops it, but everything already measured stays.

**Re-encoding.** Provider files are often much larger than you want in a library. Pick
a preset instead of *Original file* to shrink a file while saving it: H.264 or H.265,
capped at 1080p or 720p. The provider connection is only used while the original is fetched; the encode
then runs from the local copy, so it never ties up your provider (it does use CPU,
which is why *At once* defaults to 1).

**Re-encoding on a GPU (optional).** A software re-encode is CPU-heavy: on a modest server a
long film can take hours. Under *Download Configuration → Downloads → Re-encoding* you can pick a hardware
**Encoder** instead of *Software (CPU)*: *VAAPI* (Intel or AMD on Linux), *Intel Quick Sync (QSV)* or
*NVIDIA NVENC*. *Automatic* uses a GPU when the container has one. A container only sees a GPU if you
share it, so add to the `vod-manager` service in your `docker-compose.override.yml`:

```yaml
# Intel / AMD (VAAPI, QSV)
    devices:
      - /dev/dri:/dev/dri
    group_add:
      - "video"
      - "render"          # or the numeric group id from: getent group render

# NVIDIA (needs the NVIDIA Container Toolkit on the host)
    runtime: nvidia
    environment:
      - NVIDIA_VISIBLE_DEVICES=all
      - NVIDIA_DRIVER_CAPABILITIES=compute,video,utility
```

Recreate the container, choose the encoder and press **Test encoder**: it runs a one-second encode on the
GPU and tells you at once if the device or driver is missing. If a GPU encode fails during a real
download, that download falls back to the CPU instead of failing (the *Status* note says so). The
image includes the Intel media driver; AMD GPUs and some older Intel generations may not work out of the
box. The GPU only encodes; the CPU still decodes and scales, which is faster than GPU decoding on most small
boxes. **Quick Sync (QSV)** needs an 11th-gen or newer Intel CPU; on older ones (Gemini Lake, Skylake and so on)
choose **VAAPI** instead. The **Test encoder** result shows the speed, so you can see before downloading whether
the GPU is actually faster than the CPU. Hardware encodes are quicker but a little larger than software at the same quality setting.
Without a GPU, **CPU threads** (software encoder) limits (roughly) how many cores one re-encode uses so the
rest of the server stays responsive. Re-encoding runs at low priority either way.

**VAAPI with nothing to scale.** When the file is already no taller than the preset (for example a 720p
recording with a 720p or 1080p preset), VAAPI keeps the whole job on the GPU, decoding and encoding with no
copy through the CPU, so the CPU stays almost idle. A taller file still uses the CPU to scale, as above. If the
GPU can't decode that file, the download quietly falls back to the normal VAAPI path and then to the CPU.

**Keep the original unless it shrinks.** VAAPI on some GPUs can only encode at a fixed quality, which can
make an already-compact file *bigger*. After a re-encode, if the new file is not at least **10%** smaller than the
downloaded original (change it under *Re-encoding*; 0 turns it off), the original is kept instead and saved with
its own extension. It does not apply when other-language tracks were removed, because the original still has them.

**Leaving the encoding to Tdarr (or similar).** If you already run a transcoder, keep the preset on
*Original file* (and the language list blank): files are saved untouched into the library layout above, and
the processing folder keeps unfinished files out of sight until they are complete and checked. Point the
transcoder at the library folders, or at a copy of the finished files.

**Your provider's connection limit is respected, and viewers always win.** A download
takes a connection exactly like playback does, and never takes one a viewer is using: it
waits (*"in use by playback"*). If somebody starts watching while a download is running
and the provider has no other free connection, the download pauses by itself, keeps what
it has already saved, and resumes automatically once the connection is free again. A
provider with no limit set is treated as having one connection, so set the provider's
**max streams** if it allows more.

**Getting a file onto your phone or tablet.** A finished download has a *Save* icon in
the queue: tap it from the browser on that device and the file downloads there (the link
is private to that one file and expires after 15 minutes). The **H.264 480p (phone-sized)**
preset makes a small file for exactly this. You can also point a media server's
library at the folder instead.

**Choosing languages.** Many provider files carry several audio tracks (and sometimes
subtitles) in one file. Under *Download Configuration → Downloads → Languages*:

- **Keep audio** takes a list such as `eng` or `eng, jpn` (codes or names). Blank keeps every
  track as it is. Only the listed audio languages stay in the saved file. A track with no language
  tag is always kept, because it can't be ruled out, and if nothing at all matches every audio track is
  kept, so a file is never left silent.
- **Keep subtitles** keeps the subtitle tracks too, in the same languages when you set a list; off
  drops them whenever a file is re-encoded or trimmed.
- **It also works without re-encoding.** With a language list set, an *Original file* download has its
  other audio tracks removed by copying the streams (no quality loss, quick) and is saved as `.mkv`.
  With the list blank, an original is saved exactly as the provider sent it, and a file that already has
  only the languages you asked for is saved untouched.
- **Per download.** The Download control on a movie or series has an *audio* box next to the preset
  for "this one in Spanish" (`all` keeps every track for that download; blank follows the setting).
- If a subtitle track can't be carried over, the download is retried once without subtitles instead
  of failing. Where a title exists as separate copies per language, you can also pick the copy you
  want with the per-source download icon.

**Being polite to providers.** Providers differ, so pacing is a default that each
provider can override (**Providers → Downloads**; blank means "use the default"):

| Setting | What it does |
|---|---|
| Speed cap (Mbit/s) | Limits how fast one download pulls. Off by default; some providers flag accounts that pull at full speed, others do not mind. |
| At once per provider | How many downloads may run on one provider together (needs a matching max streams). |
| Pause between (seconds) | A rest between two downloads from the same provider. |
| Only between (hours) | Optionally only *start* downloads in a quiet window, such as 1-7. |
| Reconnect when slow | Drops a download that has crawled for about 30 seconds and resumes it on a fresh connection (on by default; see below). |

**Seeing how a download is going, and slow providers.** While a download runs, the note under its name in
the queue shows the live speed and a short **server** id, for example *Downloading · 3.7 MB/s · server 50830*.
Most providers answer the request by sending the download to one of their own content servers, and that server
is what you are really downloading from. The id is a short code for it (the address itself is not shown): the
same id means the same server, so you can see whether slow downloads share one. Provider speeds can also swing
ten times from one connection to the next, even for the same title and server.
With **Reconnect when slow** ticked (the default, in the pacing row), a large download that has crawled for about
half a minute (under roughly 1 MB/s, or under a fifth of the best speed that file has reached) is dropped and carried on
from the same byte on a fresh connection, up to four times per file; the note then says *reconnected 1×*. It is never
done when you set a **Speed cap** (the cap is the slowness), when the provider does not support resuming, or
for the last 200 MB of a file. It uses the same single provider connection throughout. If downloads still crawl,
try **Pause between** (some providers slow an account that makes many requests in a row), a lower **At once per
provider**, another source for the same title (each source has its own download icon), or a different time of day.

If a provider answers "slow down" (HTTP 429, 458, 509 or 403) the download waits and
retries with a growing delay on its own, and gives up after several refusals so it
does not keep knocking. Each finished file is also checked with ffprobe, so a provider
error page saved as a video is rejected rather than left in your library.

**Nothing unfinished ever reaches your library.** Every download and encode happens in
a **processing folder**, and a file is moved into the movies / TV shows folder only when it
is complete and has passed the ffprobe check (an encoded file is checked too). So a media
server, Sonarr or Tdarr watching the library can never pick up a partial or corrupt file.
Set the **Processing folder** under *Download Configuration → Downloads* (ideally a fast local
disk; if it is on the same disk as the library the final move is an instant rename, across
disks the file is copied under a hidden temporary name first). Left blank, a hidden
`.processing` folder inside each library folder is used. A re-encode needs room in the
processing folder for the original plus the new file at the same time. A failed download's
partial stays there so *Try again* can resume it; **Clear finished** removes the leftovers.

**Free space.** *Keep free (GB)* stops a download, and prevents new ones, before the
folder fills up. Nothing in the download folder is ever deleted except the app's own
half-finished files.

**Tidying the queue.** Every finished, failed or cancelled row has a **trash** icon that removes just that row.
**Clear finished** removes all finished rows, and **Clear failed** removes only the failed and cancelled ones,
so your completed downloads stay in the list. Removing a row never deletes the downloaded file.

![The queue with a remove icon on each row and a Clear failed button](docs/screenshots/download-queue-remove.png)

A failed or cancelled download can always be removed, even if the Radarr / Sonarr handoff had already been queued
for it; that import state is kept, so **Try again** still hands the file over after a successful retry. A finished
download that is still waiting on Radarr or Sonarr is kept by **Clear finished** and **Clear failed**; its trash
icon asks for confirmation first, because removing it means the app stops watching for that import.

### Handing finished downloads to Radarr or Sonarr

If you already run **Radarr** or **Sonarr** (often with an encoder such as Tdarr between the download and
the library), you can let them own the library. VOD & DVR Manager keeps downloading (and, if you ask, encoding)
exactly as above, then hands the finished file to Radarr or Sonarr to import, so the file lands in their library
with their naming and your media server is told. It is optional and does nothing until a Radarr or Sonarr URL and
API key are saved under **Download Configuration → Library handoff (Radarr / Sonarr)**.

![The Library handoff card, with Radarr and Sonarr connected](docs/screenshots/library-handoff.png)

1. **Connect.** Enter the URL and API key of Radarr and/or Sonarr and press **Test**. A working connection
   fills the **Root folder** and **Profile** lists from the app itself; pick the ones new titles should use and
   press **Save handoff**. The key is stored encrypted and is never shown again (the box says *saved*; leave it
   blank to keep it, type `-` to remove it).
2. **When you queue a download**, a movie or show the app doesn't have yet is **added** to Radarr or Sonarr with
   your root folder and profile. Nothing is ever *searched for*: new movies are added **unmonitored** and new shows
   watch **future episodes** only (both can be changed with *New shows* / *New movies*). A title with no TMDB or
   TVDB match can't be added automatically and shows **Add to Radarr / Sonarr manually** in the queue.
3. **After the download**, the app waits for the file in the **Finished folders** (blank = the download folder; set
   your encoder's output folder if an encoder such as Tdarr sits in between). Once the file has stopped growing it
   asks Radarr or Sonarr to import it. The import **moves** the file, so it leaves the finished folder and appears in
   the Radarr / Sonarr library.
   Radarr and Sonarr normally recognise the title from the folder and file names. If they can't (for example
   their record has a different year or spelling, the movie has no year so its folder is just `Title [tmdbid-N]`, or an encoder renamed the file), the app imports the file straight
   onto the movie or episode it already added, so it doesn't fail with "Unknown Movie" / "Unknown Series".
4. **Confirm.** The app checks that Radarr or Sonarr now has the file. If it refuses, the reason it gives is kept
   and shown.

![A finished download whose file Radarr / Sonarr imported, marked In library](docs/screenshots/download-import-status.png)

Each queue row gets a chip next to its status: **Waiting for encoder** → **Importing into Radarr / Sonarr** →
**In library**, or **Import failed** / **Import timed out** (hover it for the reason) with a **Retry import**
button. **Clear finished** and **Clear failed** keep rows whose import is still pending, so a file is never forgotten (the row's own trash icon can remove one after a confirmation).

**Finished folders as Radarr / Sonarr see them.** If Radarr or Sonarr run in their own containers they may see
the finished folder under a different path than this app does. Enter the path *as they see it* in the second
row (blank = same as above). This is **not** your library or root folder: pointing it at the root folder makes
Radarr or Sonarr scan an empty folder, so the app refuses to save that. Hover the small info icons beside both
rows for examples.

**Files that never show up.** A file that is not in the finished folder after a while raises a **notice** (by
default after 4, 8 and 16 hours) and is marked *Import timed out* after 24 hours; all of these hours can be changed
on the card. Notices live in the **bell** at the top of the page, stay until you acknowledge them, and each
download is checked on its own, so one stuck file never blocks the others.

### Knowing what your media server already has (In Library)

It is easy to download something you already own. **Download Configuration → In Library (your Plex / Jellyfin / Emby)**
lets VOD & DVR Manager read the libraries on your own media server and mark matching titles everywhere they are
shown. It is optional, and nothing changes until you add a server.

![The In Library card with a Jellyfin server and its Movies library ticked](docs/screenshots/in-library-card.png)

- **Add a server.** If a Plex, Jellyfin or Emby provider is already set up it is listed with a checkbox (only the
  provider is remembered; its URL and token are read from the provider each time). A server that is **not** a
  provider can be typed in (type, URL, token or API key), for people who don't want its titles imported into the
  catalog. More than one server is fine: a title is *In Library* if any of them has it.
- **Pick the libraries.** **Test** checks the connection and lists the server's movie and TV libraries; only the ones
  you tick count, so a stream or VOD bridge library on the same server doesn't mark every title.
- **Scanning.** The app lists the ticked libraries every few hours (default 6, changeable), when you press
  **Scan now**, and straight after Radarr or Sonarr import a file. Results are kept locally: browsing never contacts
  your media server, and a server that is briefly down keeps its previous results rather than clearing the badges.
  Matching is by TMDB id, then IMDb id, then title and year (a year either side).
  Scanning a very large catalog is a lot of work for the app, so it can take a while right after a big import.

![Movies filtered to Only In Library, each with the lime In Library badge](docs/screenshots/in-library-badge.png)

- **The badge.** Movie and show cards get a lime **In Library** badge (hover it to see which server and library has
  it), and episodes your server already has show **✓ in library**, so the missing ones stand out.
- **The filter.** Movies and TV Shows have an **In Library** filter: *any*, **Hide In Library** or **Only In Library**.
  *Place all filtered* and *Remove all filtered* are switched off while it is on.
- **Download anyway or Cancel.** When you queue a movie, an episode, a season or a selection, the app first checks
  your library. If any of it is already there a dialog says so ("Already in your library (Jellyfin: Movies)") and,
  for a season or selection, lists which episodes or titles, with **Download anyway** and **Cancel**.

## 7. DVR recordings

DVR isn't a provider you add — it's a capability you turn on for a
Dispatcharr connection you already have (§6). There's no separate catalog to
set up: enabling it just tells VOD & DVR Manager "also pull finished recordings
from this instance," and they show up in your pool alongside everything else.

Under **Configuration → Dispatcharr Connections**, each row has a DVR
button — **Enable DVR** if it's off, **DVR ✓** once it's on. Either opens the
same settings modal.

![DVR settings modal on a Dispatcharr connection](docs/screenshots/dvr-settings-modal.png)

### The path field — and why it's easy to get wrong

The **Local/NFS path** field is not a path on your host machine, and not a
path inside Dispatcharr's own container. It's a path **as seen from inside
the VOD & DVR Manager container itself**. That distinction is the single most
common way to misconfigure this.

**Leave it blank** and VOD & DVR Manager downloads each recording's file once,
over Dispatcharr's own API, into its own storage — no shared filesystem
needed at all. This always works, regardless of where either instance runs,
and is the right choice for a Dispatcharr instance on a different machine
with no shared/NFS mount. It costs one extra copy of each recording's bytes
and is a little slower to import than reading the file directly, but nothing
about setup or ongoing use requires touching Docker volumes at all.

**Set a path** only when VOD & DVR Manager's own container can read that
Dispatcharr instance's recordings directory directly off disk — which means
that directory has to be *mounted into VOD & DVR Manager's container*, not just
present somewhere on the host. Two ways to get there:

- **Same host, Dispatcharr also running in Docker** (the common case): mount
  the *same* volume Dispatcharr's own container already uses for its
  recordings into `vod-manager` as well. `docker inspect <dispatcharr
  container>` shows what that volume is and where Dispatcharr mounts it
  (typically `/data`, with recordings under `/data/recordings`). See the
  commented example in `docker-compose.yml` for the exact syntax — put your
  real values in a `docker-compose.override.yml` (gitignored) rather than
  editing the tracked file, so a `git pull` never clobbers your local setup.
- **Different host, reachable over NFS**: mount the NFS share at the host
  level first (plain Docker/OS NFS client config — VOD & DVR Manager itself never
  talks NFS), then bind-mount that host path into the container, same
  syntax as any other bind mount.

Either way, whatever path you land on **inside the container** is what goes
in the field — e.g. `/mnt/dvr/dispatch-test/recordings`, not
`/var/lib/docker/volumes/.../_data/recordings` and not Dispatcharr's own
internal `/data/recordings`. Point it at the `recordings` subfolder
specifically — Dispatcharr reports each file's path with a `/data/recordings`
prefix, and VOD & DVR Manager strips that prefix and re-joins the remainder onto
whatever you put here, so mounting one level too high or low silently
produces file-not-found on every recording.

If you're not sure whether the mount is right, leave the path blank and use
download mode first — it needs zero Docker configuration and proves DVR
import works end to end. Come back and wire up the local-path mount as a
later optimization once that's confirmed.

### Connection-level categories — the last-resort fallback, not the main path

**Movie category** / **TV category** on the connection's own DVR settings
modal are the *lowest-priority* fallback in a 4-step chain a completed
recording's category goes through on import:

1. The **Recording Rule** that matched it has its own target category set →
   use that.
2. Otherwise, whoever's rule matched it (or, for a one-off "record this
   episode" with no rule at all, whoever scheduled it) has their own
   personal DVR category set (see **Users**, below) → use that.
3. Otherwise, this connection-level category, if you set one here.
4. Otherwise, the recording still imports and still counts toward whoever
   owns it — it just isn't placed in any category, so it won't show up
   anywhere in the exported catalog until placed manually.

This connection-level setting is a safety net for admin-managed setups —
e.g. you're not using per-person Recording Rules at all and just want every
recording from this connection to land in one shared bucket. It is
**deliberately not available** to the self-service Portal: a Portal user can
only ever schedule into their own personal category (step 2), never fall
back to this one — see **Users** below for why.

### Deleting from Dispatcharr once safely copied

Neither ingestion mode ever cleaned up the original recording on
Dispatcharr's own side — Dispatcharr has no automatic retention of its own,
so left alone, its disk just fills up forever with content VOD & DVR Manager has
already absorbed. **Delete from Dispatcharr once safely copied**, on the
same DVR settings modal, fixes this — off by default, so it's always a
deliberate choice, never a surprise the moment you update.

What it actually does depends on which mode you're using:

- **Local/NFS path (shared-volume) mode** — normally just references
  Dispatcharr's own file directly, no bytes ever copied. With this on,
  a completed recording gets copied into VOD & DVR Manager's own storage first
  (independent of Dispatcharr's file), verified against the exact byte size
  Dispatcharr itself reports for that recording, and only *after* that
  verified copy exists does VOD & DVR Manager ask Dispatcharr to delete the
  original — which removes the underlying file too, not just Dispatcharr's
  own database record.
- **Download mode** — already makes an independent copy of every recording;
  this just adds the same verify-then-delete step afterward.

**Turning this on also gradually cleans up recordings you already imported
before this setting existed.** Every completed recording Dispatcharr reports
goes through the same check on every import pass, whether it's brand new or
was ingested months ago under the old reference-only behavior — so nothing
needs a separate migration step, it just catches up a few recordings at a
time as your normal import schedule runs.

A couple of things worth knowing:

- The size check only ever proceeds on a **confirmed match** — if
  Dispatcharr hasn't reported a size, or the copy doesn't match it, nothing
  gets deleted that pass; it's simply retried on the next one. Nothing is
  ever deleted without a verified independent copy already in place first.
- Dispatcharr's own file deletion is best-effort on its side (it happens in
  the background after the delete request is accepted), so don't expect
  Dispatcharr's disk usage to drop the instant an import pass finishes —
  give it a little time.

### Recording Rules

A **Recording Rule** (renamed from "Recording Profiles" — you may see the
old name in older screenshots) watches one EPG channel for anything matching
a title, and keeps discovering and scheduling new airings as Dispatcharr's
guide data updates — this is VOD & DVR Manager's own replacement for Dispatcharr's
built-in Series Rules, which have a channel-matching bug of their own for
this kind of setup. Create one from the DVR tab's **Scheduled Recordings**
page or the EPG search.

Each rule can set:

- Its own **target movie/series category** — takes priority over everything
  else in the resolution chain above. Leave blank to fall through to the
  rule owner's personal category instead.
- **Backfill mode** (optional) — before recording a new airing, check
  whether the same title already exists somewhere in your pool (from a
  regular provider, or another recording) and reuse it instead of recording
  again:
  - **Pointer** — no extra disk cost; just references the existing source's
    stream. The file stays wherever it already lived.
  - **Download-and-store** — makes a real local copy of the existing
    source's bytes under VOD & DVR Manager's own storage, same as a normal
    recording, but without needing Dispatcharr to record it again.
  - Either mode still counts the matched item toward the rule owner's disk
    quota (as virtual usage for pointer mode, real usage for download mode)
    and places it in the rule's own target category exactly like a fresh
    recording would.
- **Monitored** toggle — an unmonitored rule stops being checked for new
  episodes (e.g. a show you've finished collecting) without deleting its
  history or already-scheduled recordings.

![Scheduled Recordings — an existing Recording Rule and the "Add a rule" creation form](docs/screenshots/dvr-scheduled-recordings.png)

### The DVR tab's subpages

DVR is split into five subpages once you're actually using it day to day:

- **Scheduled Recordings** — your Recording Rules and what's currently
  upcoming/in-progress on Dispatcharr's side, plus the EPG search used to
  create new rules or one-off single recordings.
- **Users** — per-person configuration: stream-concurrency reserve (how many
  of this connection's total stream slots are held back for this person's
  own recordings), disk quota (with a choice of **hard fail**, block new
  recordings once they're at quota, or **delete oldest**, auto-evict their
  own oldest recordings to make room), retention policy (max age / max
  episodes per show, surfaced for manual review rather than auto-deleted),
  and — new — each person's own **DVR movie category** and **DVR TV
  category**.

  These two categories are the person's own, not a shared default: nothing
  stops two different people from being assigned the *same* category if you
  want that (e.g. a shared "Family Recordings" bucket), but each person only
  ever manages their *own* content in the Portal even when a category is
  shared — the Portal's Library is always scoped to what that person
  actually owns, never to everyone who happens to share the same category.
  What a category *does* determine is what shows up together when browsing
  it as a regular category in an IPTV player/Dispatcharr — that view has no
  concept of per-person ownership at all, same as any other category.

  ![DVR Users card showing a person with no category assigned yet](docs/screenshots/dvr-users-category-required.png)

  **A person can't schedule anything from the Portal until you've assigned
  them a category for that content type.** This is intentional, not a
  missing default: DVR categories share the same underlying table as every
  other VOD category (smart categories, TMDB Lists, provider-created ones),
  so an unmistakable, deliberately-assigned name is what keeps disk-quota
  accounting and the Portal's own display honest — a category name like
  "Emby TV Shows" left over from general catalog curation has nothing to do
  with any particular person's recordings and shouldn't be silently reused
  as if it did. When creating a person's category from this screen, name it
  something that says whose it is and what it's for — e.g. **"Steven DVR
  Movies"** / **"Steven DVR TV Shows"** — the quick-create button here
  pre-fills exactly that suggestion.

  ![DVR Users card with categories assigned, plus Portal Access below it](docs/screenshots/dvr-users-configured.png)

- **DVR Library** — browse, preview, and delete recordings directly
  (admin view of everything, not scoped to one person).

  ![DVR Library subpage](docs/screenshots/dvr-library.png)

- **Missing Episodes** — a Sonarr/Radarr-style view per show: episodes a
  monitored Recording Rule hasn't captured yet, with a find/record cascade
  (checks the show's own known channel first, falls back to a cross-channel
  EPG search).

  ![Missing Episodes subpage](docs/screenshots/dvr-missing-episodes.png)

- **Metrics** — rule health (is each rule's channel/title still matching
  anything real) and disk usage, split into actual bytes (real files this
  connection owns) vs. virtual bytes (pointer-backfilled content that lives
  elsewhere but still counts toward someone's quota).

  ![Metrics subpage — per-person usage, recording load by channel, rule health, and unresolved missing episodes](docs/screenshots/dvr-metrics.png)

### The self-service Portal

DVR also ships a separate, lightweight web app for end users — not admins —
to manage their own recordings without touching the main VOD & DVR Manager UI at
all. It has its own login (a **Portal account**, created per-person under
the Users page — separate from both the admin login and their Dispatcharr
credentials) and its own URL. Its first login always requires setting up an
authenticator app (Google Authenticator, Authy, 1Password, etc.) — mandatory,
not optional — before the account can sign in at all.

![Portal two-factor setup on first login — scan the QR/enter the key, then confirm a code](docs/screenshots/portal-mfa-setup.png)

From the Portal, a person can:

- Browse the EPG and schedule a single episode or a recurring series rule
  for anything on a channel visible to their Dispatcharr user

  ![Portal Scheduler tab — everything airing in the next 24 hours, tap anything to schedule it](docs/screenshots/portal-scheduler.png)

- See their own upcoming/in-progress recordings

  ![Portal Upcoming tab](docs/screenshots/portal-upcoming.png)

- Browse their own Library — everything they've recorded or been attached to
  (see below), grouped by their own assigned DVR category — and play, or
  remove, anything in it

  ![Portal Library tab](docs/screenshots/portal-library.png)

- See their own disk usage against their quota, and their stream-limit
  budget

  ![Portal Usage tab](docs/screenshots/portal-usage.png)

The landing tab (**My Recordings**) is the person's own dashboard —
upcoming count, active rules, storage used, and stream budget at a glance,
plus their own Recording Rules — and **Account** lets them set a
notification email.

![Portal landing tab — My Recordings, with the at-a-glance stat tiles every tab shares](docs/screenshots/portal-my-recordings.png)
![Portal Account tab](docs/screenshots/portal-account.png)

**Shared recordings, not duplicated ones.** If two people's rules both match
the same airing, or someone schedules something another person already has,
they share the one real file — each person's Library entry for it is
independent, so one person removing it from their own Library never affects
the other; the file itself is only actually deleted once nobody has it left.

**Nothing schedules without a category.** As covered under Users above, a
Portal account can't schedule a movie recording without their own DVR movie
category assigned, or a series recording without their own DVR TV category
— they'll see a clear message telling them to ask their admin, rather than
a recording silently succeeding with nowhere to be filed.

### Disabling DVR

**Disable DVR** on the connection's settings modal removes that connection's
recording rules, upcoming recordings, per-person limits, and portal
accounts — the same cascade a regular provider delete does today. It does
not touch the Dispatcharr connection itself, which stays fully usable for
its other job (pushing usage data, checking live-TV viewer counts).

---

## 8. Security hardening

If this is reachable beyond a network you fully trust — and especially if
it's reachable from the public internet at all — do these:

1. **Set a real login** (§4) and don't use the Skip option.
2. **Put TLS in front of it.** VOD & DVR Manager doesn't terminate TLS itself —
   use a reverse proxy (nginx, Caddy, Traefik) or a tunnel (Cloudflare
   Tunnel, Tailscale, WireGuard) if it's reachable from outside your LAN.
   This matters more than usual here: the XC protocol itself has no session
   concept beyond a username/password checked on every request, so an
   unencrypted connection exposes real streaming credentials on the wire.
3. **Leave the login lockout on** (Configuration → Security) — repeated
   failed admin-login or XC-client-login attempts from one address get
   temporarily locked out. Defaults are reasonable; tighten them for an
   internet-facing deployment.

![API Keys and Security settings](docs/screenshots/configuration-api-keys-security.png)

4. **Give every connected instance its own credential** (already the
   default — §6) rather than sharing one across multiple Dispatcharr
   instances, so a compromised credential is cheap to revoke without
   affecting anything else.
5. **Optional per-instance IP allowlist**, if a connected instance's source
   IP is known and stable. Leave it blank for anything behind CGNAT or a
   rotating IP — locking those would just break them, not add real
   security, since the address isn't a reliable identity signal for them.
6. Lockout state is in-memory and resets on container restart — this
   slows down a sustained automated attacker; it isn't a substitute for
   putting this behind a VPN/tunnel once it's reachable beyond your own
   network.
7. **Provider passwords, Dispatcharr tokens, and XC client secrets are
   encrypted at rest** in the database (not just hashed logins) — the
   encryption key lives in `config.json` so it travels with that file's own
   backup/restore lifecycle (§13). Existing plaintext values from before
   this was added upgrade automatically on next startup, no action needed.

---

## 9. Browsing and managing your catalog

A small **Status** widget in the sidebar (bottom-left, always visible) shows
whether any background job — import, enrichment, bulk AI resolve — is
currently running, plus the app's own process CPU usage, so you can tell at
a glance whether something's actively working before digging into a
specific tab's own progress display.

![The sidebar, with the Download Configuration page under System and the Hide menu button at the top](docs/screenshots/sidebar-download-configuration.png)

To get more room, click the **Hide menu** button at the top of the sidebar.
The **Show menu** button at the left of the top bar brings it back. Your
browser remembers which one you picked.

On long pages, a round **Return to top** button appears at the bottom right once
you have scrolled down a little (a bit sooner on Metadata Review, whose lists are long); one click scrolls smoothly back to the top. On
the **Configuration** and **Curation & Maintenance** pages the sections start
collapsed, each with a one-line description under its title, so you can scan the
page and open only what you need.

### Episode list preloading

**This is ON by default.** After you update, VOD Manager starts quietly fetching
episode lists in the background for Xtream Codes providers: up to **100 shows
per provider every 15 minutes, one request every 3 seconds**. It only covers
series that have not had their episode list fetched yet, so the first episode
view of a show is faster and there is no large burst of requests. Opening a
series still loads its episodes immediately, and the existing import,
enrichment and on-demand paths are unchanged.

To change or turn it off, open **Configuration → Refresh Schedule → Episode
list preloading**: *Shows per batch* (0–500; **set it to 0 to turn this
scheduled preloading off**), *Pause between batches* (5 minutes–24 hours) and
*Gap between requests* (1–60 seconds). The page shows an estimate of how many
shows per hour that works out to. A provider's batch stops after three
consecutive failures or when that provider is already in backoff, and a series
source that recently failed waits 24 hours before another automatic attempt.
Inactive providers and sources in languages you have not enabled are skipped.

To watch it work, open **Curation & Maintenance → Episode discovery** (expand
the section by clicking its title). While a batch is running it shows how many
sources have been fetched out of the batch total, with a count of errors and of
providers paused because they were in backoff, and a **Cancel episode
discovery** button that stops the batch after the request in flight. Between
batches it reads "Waiting for the next scheduled tick", and the last batch's
result stays on screen. The same progress also appears in the status banner at
the top of the page while a batch runs. (Progress and Cancel by
[@knmplace](https://github.com/knmplace).)

![Episode discovery card on Curation & Maintenance](docs/screenshots/episode-discovery.png)

Above the catalog itself, the dashboard always shows two live cards:

- **Activity** — what's playing right now, across every viewer, refreshed
  continuously. Empties out the moment playback stops; nothing here
  persists.
- **Failed Streams** — the opposite: a *persisted* log of playback attempts
  that failed outright (every source for that title was tried and none
  worked) or broke mid-stream after starting, surviving restarts unlike
  Activity above. Each row lists every provider that was actually tried and
  its own specific error — not just the last one — so you can tell "every
  source for this title is genuinely down" apart from "one specific
  provider keeps failing while the others are fine." Dismiss individual
  rows or **Clear all**; the log itself is capped at the most recent 500
  entries and prunes automatically. Where the failure's still resolvable to
  a real movie/episode, each row also shows **"Playing from"** — the source
  that would actually be tried first right now, using the same
  priority/failover ordering real playback uses, flagged if that source is
  itself currently failing — and, for a series, **"All series providers"**,
  every provider with a source anywhere in that series, not just the one
  episode that happened to fail.

![Failed Streams, showing a mid-stream crash and an every-source-exhausted failure](docs/screenshots/failed-streams.png)

If a catalog import fails, the **Catalog status** card at the top turns red and
names each provider whose latest import failed, with the error (for example
"Import failed for *My Provider* (ConnectError)"; up to three are listed, then
"and N more"). A provider drops off the list as soon as its next import
succeeds, or when you deactivate or delete it; **Sync History** keeps the
per-provider record. Fix the provider (credentials, URL, User-Agent)
and run **Import** again.

### Episode air dates and images

Each episode now carries the date it first aired and its TMDB picture (the
"still"), and the series feed to Dispatcharr includes them (`air_date` and
`releasedate`, plus `movie_image` for the picture), so apps that show an
episode date or thumbnail can show them. Movies get a release date the same way when their card is opened and
none is stored yet. Dates and pictures come from your local TMDB library first
and from a TMDB request only when it does not have them; **providers are never asked**
for this, and a title with no date or picture simply stays blank. New ones are filled in
during import, sync and the episode trickle, and when a series card is opened.

For a catalog that already has episodes without dates or pictures, **Configuration →
Fill missing episode air dates and images** runs a one-time background job over every series
that has a TMDB ID. Click **Start**; you can leave the page, and if the app
restarts it carries on by itself. When it finishes it shows how many shows were
checked, how many episode dates and images were added, and how many shows were
skipped (no TMDB match, so no source) or errored. It paces its own TMDB requests
(about 20 a second at most) and slows down by itself if TMDB asks it to.

![The Fill missing episode air dates and images card while it runs](docs/screenshots/fill-air-dates-and-images.png)

### Sync History

**Curation & Maintenance → Sync History** (click the section title to expand
it) lists every catalog import, newest first: when it ran, which provider,
whether it finished or failed, how many catalog cards it changed, and how long
it took. Click a run's date to open its report: the timings, the counters for
that run ("What this run did"), and the individual movies and series it added
or changed, on **Movies** and **Series** tabs, each with an **Open** shortcut to
that page. A run's changes are *added* (a brand-new title) or *changed* (a
provider source was attached, or the title was archived or restored by your
import rules). A failed run shows its error. Tick one or more reports and use
**Delete selected reports** to clear them; this only removes the report and
never changes your catalog. Reports from before this screen existed show their
original start and end times. (Sync History report by
[@knmplace](https://github.com/knmplace).)

![Sync History with one run expanded, showing its counters and Movies and Series changes](docs/screenshots/sync-history.png)

On the **Movies** and **TV Shows** pages, the **All categories** dropdown next to
the provider filter shows only the items placed in one of your categories —
the same view as the eye icon in Manage Categories, without opening it.

### Stream Recovery

A separate, dedicated page (its own sidebar entry under Operations) for the
case Failed Streams alone can't fully resolve: a movie whose *every* active,
enabled-language source has failed repeatedly gets automatically hidden from
client VOD listings — Dispatcharr and any downstream player simply won't see
it any more, instead of continuing to advertise a stream that's actually
dead. Nothing is deleted; its sources stay intact.

Stream Recovery lists every currently-hidden movie with each of its
sources and how many times that specific source has failed. Click **Test
source** on any one of them to try it directly, bypassing the normal
priority/failover ordering — a successful test immediately restores the
movie to client listings; a failed test leaves it blocked and moves on to
the next thing to try. This is the fastest way to tell "this whole title is
actually gone everywhere" apart from "one provider copy is bad, but another
one would work if the client just retried."

The **Movies** and **TV Shows** tabs below that are the main catalog views,
each with a **list** or **grid** (poster wall) mode.

![Movies tab, grid view, with the trailer badge on titles that have one](docs/screenshots/movies-grid.png)

In grid mode, a title that has a trailer shows a small **▶** badge in the top-right corner of its
poster. Click it to watch the trailer in a pop-up (YouTube's player, so the browser needs to reach YouTube);
this does not open the title's detail view. If a title is also marked 18+, that badge sits just below the ▶.

- **Search / provider filter / page size** — top toolbar.
- **Manage Categories**, **Needs Review**, **Missing Artwork**, **Language
  Filter** — open the curation tool modals covered in §11, scoped to
  whichever tab (movies vs. series) you opened them from.
- **Bulk actions** — check items individually, shift-click to select a range,
  **Select all visible** to grab everything on the current page, or (TV Shows)
  **Select all filtered** to grab every series matching the current search,
  provider, category and No TMDB ID filters across all pages. **Place
  selected**/**Place all filtered** place into a category ("all filtered"
  covers everything matching the current search/filter, not just the current
  page, without paging through results manually); **Archive selected**
  (**Un-archive selected** when viewing the Archived toggle) applies the same
  archive action described below to the whole selection at once.
- **Removing titles from a category** (without archiving them) — choose the
  category in the *All categories* dropdown and every row gets a **Remove from
  category** button (the folder icon), and the selection bar gets **Remove
  selected from category** and **Remove all filtered from category** (the latter
  covers everything matching the search/provider/No TMDB ID filters, across all
  pages). A single title can also be removed with the **X** next to the category
  in its expanded detail. The title stays in the pool; only that one placement is
  removed. This is different from **Archive**, which also hides the title and
  strips it from every category. Removal **sticks**: a Smart category's rule, a
  list-synced category or an AI evaluation will not put the title back, and the
  bar shows "N removed title(s) are kept out of this category" with **Allow them
  again** to undo it. Placing a title in the category by hand also lifts it.
  Episodes are not placed in categories on their own — a show is placed as a
  whole, so remove the show.
- **Rename / fix year** — every item's detail view (click a row, or a tile
  in grid mode) has this. Providers occasionally send a blank, garbled, or
  otherwise wrong title/year with no other way to correct it — this fixes
  that directly. If the corrected name+year now matches an existing pool
  entry exactly, the two are merged automatically instead of leaving a
  duplicate — **unless both titles already carry a TMDB id and the ids
  differ.** Two different films can share a title and a year (a remake in
  another category, say); once each has its own TMDB id they are kept as
  separate entries no matter how you rename them or what year you give them.
  The same rule applies when you set a year from Metadata Review or Needs
  Review, or fix a title from Missing Artwork. If only one of the two has a
  TMDB id (or neither does), the merge still happens as before, so set the
  TMDB id on each title first (**Set TMDB id**, below) if they really are
  different movies.

![Renaming a movie](docs/screenshots/rename-movie.png)

![Two movies named the same with the same year, kept separate because their TMDB ids (#111 and #222) differ](docs/screenshots/same-title-different-tmdb.jpg)

- **Use TMDB title** — appears next to *Rename / fix year* whenever the item
  already has a confirmed TMDB match. One click renames it to TMDB's own
  canonical title and year — useful after *Use TMDB title* or a Title &
  Metadata Rule has left the display name slightly different from what TMDB
  itself calls it. If the corrected title collides with an existing pool
  entry, the two merge (same as a manual rename above), and the confirmed
  TMDB id carries over to whichever row survives.
- **Clear TMDB match** — appears next to *Use TMDB title* whenever the item
  has a confirmed TMDB match (its id is also shown, e.g. "TMDB #623"). If a
  match turns out to be wrong (whether from the automatic matching TMDB
  Lists sync does or anything else), this breaks it — only the TMDB id is
  removed, name/year/sources/poster are untouched — so the item goes back
  to unmatched and can pick up a correct id on the next enrichment pass
  instead of staying confirmed-wrong. Note this can't undo a merge that
  already happened from a bad match (see *Use TMDB title* above) — that
  needs a Backup & Restore snapshot taken before the merge.
- **Set TMDB id** — appears next to *Clear TMDB match*. For when you
  already know the correct TMDB id (e.g. from browsing TMDB directly) and
  don't need to go through a search — type the id and it's set directly,
  same as if a search+match had confirmed it.
- **Revert to this** — every source records the provider's *original* name
  at import time even after a Title & Metadata Rule cleans it up for
  display. If a source's captured original name differs from the item's
  current name, a **"Provider's original name: ..."** line appears under
  that source with a one-click **Revert to this** button. Search also
  matches this original name, so a title is still findable by what the
  provider called it even after a rule has rewritten the display name.

![Use TMDB title and Revert to this, on a source whose display name was rewritten by a Title & Metadata Rule](docs/screenshots/revert-and-tmdb-title.png)

- **Apply TMDB Titles** (Movies/TV Shows toolbar) is the bulk version of
  *Use TMDB title* above — renames every item in the library that already
  has a confirmed TMDB match to TMDB's own title/year, wherever it currently
  differs, instead of clicking through one at a time. Still only ever
  touches items with an already-confirmed match; it doesn't go looking for
  new matches itself. Large libraries process in bounded batches, so this
  can take a little while — the button's label updates with a running "N
  renamed, N checked" count as it works, and finishes with a summary
  breaking out how many were renamed vs. needed no change vs. hit an error
  (hover the summary for the first few error reasons). If a batch fails
  partway through (e.g. a slow TMDB round-trip timing out), a **Resume**
  button appears next to the error and picks up from where it left off
  instead of restarting the whole library from the beginning.
- **Client Title Format** (Curation & Maintenance) is a separate, ongoing
  setting rather than a one-time rename: *Append year to titles served to
  clients* controls what Dispatcharr/TiviMate/etc. actually display for
  every title, e.g. "Movie Name (2024)" — the pool's own name/year fields,
  dedup matching, and Title & Metadata Rules are untouched by it. Combine
  with *Apply TMDB Titles* above to have clients see TMDB's own canonical
  title, with its year, instead of whatever a provider happened to send.

![Client Title Format toggle](docs/screenshots/client-title-format.png)
- **Archive** (the archive-box icon on each row) is a true archive: an
  archived item is immediately removed from every category placement (so
  Dispatcharr stops seeing it right away, not just eventually) and hidden
  from the normal Movies/TV Shows view — click the **Archived** toggle in the
  filter bar to see only what's archived. Nothing is deleted; sources,
  metadata, and history all stay intact, and restoring is one click.
- **Delete** only works on genuine orphans — an item with zero sources.
  Anything a provider still actively serves can't be deleted (the button is
  disabled with an explanation): a real provider will just re-import it on
  the next sync no matter how many times you delete it locally, so Archive is
  the only way to durably hide something that's still provider-backed. Use
  the **Orphan Checker** (§11) to find and clean up genuine orphans in bulk.

### Fixing a wrong match, and removing dead sources

Every movie or episode can have more than one **source** — one entry per
provider currently serving it. Expand any item to see its full source list;
each source line has two actions beyond the usual **Play** and **Copy
playable stream URL**. (The copied link is VOD & DVR Manager's own
`/preview/...` address, with your XC login in it, not the provider's link, so
opening it in VLC tests the whole path through the app. If your browser blocks
copying, which can happen when you open the app over plain `http://` on your
network instead of `localhost` or `https://`, the link is shown selected in a
small box so you can press Ctrl+C.):

- **Move to a different movie/episode** (the ↔ icon) — for when a
  provider's own listing was matched to the wrong title on import (a typo,
  a title collision, a garbled name). Search for the correct movie, or for
  an episode, search for the correct series and give it the right
  season/episode number — that episode is created if it doesn't exist yet —
  and the source moves there with its history intact, instead of you having
  to delete and re-add it. If the source you moved was the old item's only
  source, that now-empty item is cleaned up automatically.
- **Remove source** (the × icon) — deletes just that one source. If it's
  the item's only source, this deletes the item itself, since nothing would
  be left to serve it; if other sources remain, the item stays available
  from them.

![A movie's Sources list: a failing source, a source whose provider name doesn't match the movie ("Cinderella" under "The Crew"), and the Move/Remove actions](docs/screenshots/move-and-remove-source.png)

A source that keeps failing shows a warning right on its own line —
**"Failed Nx in a row, last &lt;time&gt; — likely dead, consider
removing"** — updated on every real playback attempt, not just when every
source for that title fails outright (see *Failed Streams* above). This
catches what Failed Streams alone can't: a title that *looks* healthy
because one provider covers it, while a second provider's copies are almost
all actually broken and simply never get tried because the first one
already succeeded. A source with a live failure streak is automatically
tried *last* during playback, behind every source without one, so it stops
being everyone's slow first (and doomed) attempt.

On a TV show, if more than one episode from the *same* provider is
currently failing, a **Failing sources** box appears at the top of that
show's Episodes list, grouped by provider — with a one-click **Remove all**
to strip every one of that provider's sources from the whole show at once,
instead of clearing them episode by episode.

![Failing sources box on a TV show, grouped by provider, with Remove all](docs/screenshots/failing-sources.png)

As with any source removal, **Remove all** can delete an episode (or, if
that provider was the only one covering it, the whole show) if nothing else
was serving it — the confirmation prompt warns before you commit.

### Editing an episode's name or number

A provider occasionally sends a wrong or blank episode name, or gets the
season/episode number wrong — every episode's own detail view has an inline
edit for both, same idea as the movie/series-level *Rename / fix year*
above but scoped to just that one episode.

**Use TMDB episode titles.** A series that has a confirmed TMDB match also has a
**Use TMDB episode titles** link next to *Use TMDB title*. It sets *that one
series'* episode names from TMDB, matching on season and episode number. It
always shows a preview first ("Would rename 62 of 62 episode(s)…") and writes
nothing until you click **Apply**. By default it only replaces blank names,
placeholders like "Episode 5", and provider-formatted names that embed the
season/episode code (e.g. "Show (2008) - S01E01 - Pilot"); a real name your
provider sent is kept. Tick **Replace existing names too** to overwrite every
matched episode. Episodes TMDB has no entry for are left alone and counted.

Episode names you set this way — or by hand with the inline edit — are
**locked**: a later provider re-sync no longer reverts them. (Apply TMDB Titles
in the toolbar renames series and movies only, not episodes.)

**Automatic TMDB episode titles.** When a provider adds episodes later, they
usually arrive as "Episode 5" or with the season/episode code in the name.
**Curation & Maintenance → Automatic TMDB Episode Titles** fills those in for
you, once an hour (up to 250 series per pass). Choose which series it covers:
the ones you have already applied TMDB episode titles to (the default), every
series with a confirmed TMDB ID, or off. It only replaces blank or placeholder
names, so a real name your provider sent and any name you set or locked is never
changed, and a series is only sent to TMDB when it actually has a placeholder
name to fix. When the local TMDB library is on, names come from it first and TMDB is only asked for
what it could not fill, so a normal pass costs no TMDB requests. **Run now** does one pass immediately.

![Automatic TMDB Episode Titles settings](docs/screenshots/auto-episode-titles.png)

**Finding items with no TMDB ID.** The **No TMDB ID** button next to *Archived*
on the Movies and TV Shows pages lists only the titles that still have no TMDB
match. **Metadata Review** lists the same titles (no year, a year that never
matched, or an ambiguous auto-match), so the two counts agree. While the filter
is on, a note above the list says whether automatic matching is running and
links to the page to turn it on (or to Metadata Review).

![The note shown above the list while the No TMDB ID filter is on](docs/screenshots/no-tmdb-id-hint.png)

**Pick a match yourself.** Open a title with no TMDB ID and click **Find TMDB
match**. It searches TMDB (your local TMDB library first, when it is on) using
the title with any language tag such as `EN|` or `ES -`, a trailing year and a
quality label like `4K:` removed, and lists the results with poster, year, TMDB
id and overview. Click one to save its TMDB id (and year, when TMDB gives one).
Type a different title in the box to search again, or use *Set TMDB id* when you
already know the number. A matching id may merge the title into the card you
already have.

![Find TMDB match in a title's details](docs/screenshots/find-tmdb-match.png)

**Have them matched for you.** On the **TMDB Library** page, save a TMDB API key
and turn the library **on**, then click **Match titles without a TMDB ID**.
Automatic matching only runs while the library is on (the button is disabled
when it is off, and nothing runs in the background). It matches 2,000 titles per
run and 4 runs a day, series first, so a catalog with many thousands of
unmatched titles takes a few days. It searches with the same cleaned title
(language tag and trailing year removed). Titles TMDB cannot find are retried
after a week, and ones it cannot settle are listed in Metadata Review with the
candidates.

![The No TMDB ID filter with Select all filtered and Remove from category](docs/screenshots/no-tmdb-filter-and-remove.png)

**For several series at once**, tick them on the TV Shows page (or click
**Select all filtered** to take the whole library, or the whole filtered set, in
one go) and click
**TMDB episode titles (N)** in the selection bar. It previews the total ("Would
rename 412 episode(s) across 7 of 9 series"), lists how many series have no
confirmed TMDB match (skipped, with a few names so you can find them) or failed, and only writes when you click
**Apply**. The same **Replace existing names too** option applies.

![Selecting a series and previewing TMDB episode titles](docs/screenshots/bulk-episode-titles.png)

### Flagging wrong content

Every movie, series, episode, and individual source has a **flag** icon —
use it to report "this isn't actually what its label says" when playback or
browsing turns up something that doesn't match its title (a provider
mislabeling, a bad TMDB match that slipped through, or a source that's
actually a different cut/language than what it claims). Flagging asks for a
short reason, which shows up alongside the flag everywhere it's visible.

**Curation & Maintenance → Flagged Content** lists everything flagged
across the whole catalog in one place, so you don't have to remember which
item you flagged or go hunting for it again. Resolving a flag there just
clears it — it doesn't fix anything on its own, since a mismatch can mean
different things (a name that needs correcting, a TMDB match that needs
clearing and redoing, or a specific source that needs moving/removing). Fix
the actual problem from the item's own detail view first (the tools in this
section — rename, *Clear TMDB match*, *Move to a different movie/episode*,
*Remove source* — cover all of those), then clear the flag once it's done.

![Flagged Content queue](docs/screenshots/flagged-content-queue.jpg)

---

## 10. AI-assisted features

An API key from **any** of Anthropic, OpenAI, or Google (Gemini) unlocks
the AI-assisted features — configure one or more under **Configuration →
API Keys**, then pick which one is active. Switching providers later is
just a click; nothing else about the features changes.

![Multi-provider AI configuration, with TMDB and MDBList keys above it](docs/screenshots/configuration-api-keys-mdblist.jpg)

None of these ever apply anything automatically — every one is a suggestion
you still review and confirm yourself:

- **Suggest a category with AI** (Categories modal) — describe a category
  in plain English; the AI proposes a structured filter rule using the same
  fields the manual rule builder uses (name, genre, year, country/language,
  director, is_adult).
- **AI Evaluate** (✨ on any category) — for criteria the rule fields can't
  express (mood, plot, audience fit), the AI judges actual titles against
  your description instead of matching fields. Runs over a bounded
  candidate set, never silently against the whole pool — the result always
  reports how many were actually considered.
- **Ask AI** (Needs Review, Missing Artwork) — when an item is ambiguous
  (no year, or no confident poster match), the AI picks the most likely
  correct match among the real TMDB search candidates already shown, with
  its reasoning and a confidence level. You still click a candidate
  yourself to apply it.
- **Bulk resolve with AI** (Needs Review, Missing Artwork, Duplicate
  Finder) — select several items (or, in Duplicate Finder, work through a
  page of candidate groups) and run the same judgment as *Ask AI* above
  over all of them as one background job, instead of clicking through one
  at a time. A fix is only ever applied when the AI reports **high**
  confidence; anything medium, low, or with no confident match is left
  completely untouched, with the AI's reasoning shown so you know why it
  was skipped. A **year guard** adds a second check: a high-confidence pick
  is also skipped when its release year is more than one year away from the
  year the catalog holds for the title (a title with no stored year is not
  blocked by this). A progress summary (`N resolved · M skipped · E errors`)
  appears once the job finishes, with an expandable per-item detail list.
  Duplicate Finder's version is a little different: a group whose
  candidates already agree on one TMDB id merges immediately with no AI
  call at all (that agreement is already stronger proof than an AI guess),
  the AI is only asked to judge genre/plot when a group has **no** shared
  TMDB id, and a group with a genuine **conflicting** TMDB id is never
  merged no matter what the AI says — the same conflict rule the manual
  merge flow already uses.

**Ask AI stays greyed out until at least one TMDB candidate is shown to
choose among** — it picks from that list, it doesn't search TMDB itself.
That candidate list depends on your **TMDB API key** (Configuration → API
Keys), which is a *separate* key from the AI provider key above — having an
AI provider configured isn't enough on its own if the TMDB key is missing
or the search for that title's stored name genuinely returns nothing. If
you see "No TMDB matches found for this name" under an item, that's why
the button is disabled for it: try a cleaned-up search term in the "search
TMDB as" box first, or set the year manually.

![Ask AI disabled on an item with zero TMDB candidates — the "No TMDB matches found" message is why](docs/screenshots/ask-ai-disabled.png)

Each provider has a model dropdown (Configuration → API Keys) with a
curated set of options, from cheapest/fastest to most capable — defaults to
the cheapest tier, since most of these features make many small requests
rather than needing flagship-level reasoning per call. Switching provider
resets the model choice to that provider's own default rather than carrying
over a model id that belongs to a different provider.

**Google Gemini models:** the default is `gemini-flash-latest` (and
`gemini-pro-latest` for the most capable tier) — aliases Google keeps pointed
at a current model. Google retires specific versions quickly: Gemini 2.5
Flash/Pro now answer "no longer available to new users" on newer accounts, so
they stay in the list only for accounts that still have them. If you pick a
model your account can't use you'll see Google's own message. Two other
responses come from Google rather than the app: **503 "high demand"** (the app
retries a few times, then tells you to try again) and **429 "exceeded your
current quota"**, which means this key has run out of requests for that model —
common on free-tier keys, which have little or no quota for the Pro models.
Check your plan and usage on Google's side. A **free-tier** key allows only about
20 requests per day per model (and none for Pro), so a busy review session can
use a day's allowance; **Gemini Flash-Lite (latest)** is counted separately, so it
keeps working when Flash has run out, or you can enable billing on the key's project.

**When an AI request fails**, the message under the item (Needs Review,
Missing Artwork) now includes the provider's own explanation — a retired
model, exceeded quota, a rejected key — instead of a generic "check your API
key". **AI Evaluate** on a category likewise reports the error when every
batch failed, instead of showing zero matches; if only some batches fail you
still get the matches from the rest.

---

## 11. Curation tools

All of these live under the **Movies**/**TV Shows** toolbars or the
**Curation & Maintenance** tab, and follow the same philosophy throughout:
*scan or filter first, review what's found, then apply* — nothing runs
automatically against your whole library without you seeing what it found
first.

### Rich Metadata (enrichment)

Fetches detail — genre, poster, description, cast — for every movie and
series in the pool (**Curation & Maintenance** tab). Runs in the
background; safe to navigate away while it works. Where that detail
actually comes from depends on what's already known:

- **Series** — most detail (genre, cast, director, poster, rating, TMDB id)
  is captured for free during the regular **catalog refresh** itself,
  before enrichment ever runs, for any provider whose catalog listing
  includes it (most do). What's left for enrichment is discovering
  episodes, which still needs one call per series to that series' own
  provider — but only when the provider reports something's actually
  changed (`last_modified`), a provider that never had its episodes fetched
  appears, or — for providers that don't report changes at all — the
  Enrichment TTL comes due, backed off the longer nothing new shows up (see
  Bulk Enrich All below). A series the provider reports no change for is
  skipped, even past the TTL.
- **Movies** — once a movie has a known TMDB id (captured at catalog-refresh
  time if the provider includes it, or from a prior enrichment pass),
  enrichment fetches its detail straight from TMDB instead of the provider
  — same fields, but against TMDB's own rate limit rather than your
  provider account's. A movie with no TMDB id yet still goes to its
  provider once to discover one.

This matters most if you run providers with aggressive rate limits:
enrichment now makes far fewer provider requests overall, since most series
metadata and any movie with a known TMDB id never touch the provider at
all.

- **Bulk Enrich All** — enriches everything that hasn't been enriched yet,
  or has aged past the **Enrichment TTL** (Configuration → Refresh
  Schedule), skipping anything still fresh. A movie whose last refetch found
  nothing new is rechecked on a growing interval — the wait doubles with each
  unchanged check, up to 16× the TTL (16 days at the default 24 hours) — and
  any change in what the provider/TMDB returns resets it to the plain TTL.
  Providers rarely change a movie's details, so this avoids re-requesting the
  whole catalog every day; **Force Re-Enrich All** below still refreshes
  everything on demand.
  **Series** without a provider change signal follow the same growing interval:
  an ended show whose episode list keeps coming back the same (complete or not)
  is rechecked less and less often, and a newly listed episode resets it.
  The background pass itself starts about one TTL after the previous pass
  *started* (not finished), with at least a 15-minute rest between passes, so
  items enriched early in a pass are still fresh when the next pass reaches them.
- **Force Re-Enrich All** — re-fetches every movie/series regardless of
  freshness, ignoring the TTL entirely. Use this once after an update adds
  a new field it captures (e.g. rating, release date, bitrate), so existing
  items backfill it right away instead of waiting out the normal freshness
  window.
- Progress tracks movies and series separately, each with its own running
  error count — a nonzero count usually means a source's own API rejected
  or timed out on some items, not that the whole run failed.
- If a provider starts throwing connection failures or 403/429/503
  responses on a request that still needs to reach it, enrichment
  automatically **backs off just that provider** (an amber banner names it
  and shows the remaining cooldown) instead of continuing to hammer it —
  other providers keep enriching at full speed. Items skipped this way
  aren't errors and aren't lost; they're retried automatically once the
  cooldown ends or on the next run.
- Even short of a full backoff, each provider's own share of concurrent
  requests **adapts automatically** to how it's actually responding: a
  provider starts at full concurrency, narrows itself the moment it shows
  trouble, and eases back up as requests keep succeeding (a status line
  shows which provider is currently running at reduced concurrency, if
  any). No configuration needed — this is separate from, and layered on
  top of, the pause-and-cooldown backoff above.
- Enrichment also happens lazily, per item, the moment it's actually
  needed (e.g. a movie/series detail modal's own **Fetch full detail**
  button) — so a freshly-imported series showing no episodes yet just
  hasn't been enriched yet, not necessarily broken (see Orphan Checker
  below).

### Managing categories

**Manage Categories** (Movies/TV Shows toolbar) is where you rename, reorder,
enable/disable, schedule, and delete your own categories — separate from the
provider-side Exclude Categories picker (§5), which controls what gets
imported in the first place.

- **Title counts** — every category shows how many titles are in it (a red
  `0` badge means empty). Above the list, a summary reads *N categories · M
  empty*; tick **Empty only** to list just the empty ones (handy for cleaning
  up leftovers from a removed provider), or use the **Sort** menu to order by
  most or fewest titles. Counts are distinct titles, so a title that is in a
  category through two providers counts once.

  ![Manage Categories with a title count on every category](docs/screenshots/category-counts.png)

  ![Sorted by fewest titles: empty categories first](docs/screenshots/category-counts-sorted.png)

- **Enable/disable** (power icon) is a soft on/off switch, not a delete: a
  disabled category stops being exported to Dispatcharr but keeps everything
  already in it, so a seasonal category (Halloween, Christmas) can be turned
  off after the season and back on next year without rebuilding it. You can't
  disable the last active category for movies or series — Dispatcharr's own
  VOD sync fails outright against an empty category list, so this is blocked
  with an explanation rather than letting you accidentally break it.
- **Annual schedule** (calendar icon) automates that same on/off switch —
  set a start and end date (month-day, e.g. `10-01` → `11-01`) and the
  category enables/disables itself on those dates every year going forward,
  no need to remember it each season.
- **Smart (rule-based) categories** fill themselves from a rule. Tick **Smart
  (rule-based)** when adding a category, pick a field (name, genre, year,
  language, director, is_adult, provider_category or content_rating) and how to
  compare it (contains, equals, starts_with, or gte/lte for a number), and type
  the value. To match **several values**, separate them with commas, for example
  `Action, Comedy`; a menu then lets you choose **matches any of these** (a title
  needs just one) or **matches all of these** (it needs every one). Number
  comparisons and the 18+ and content rating pickers take a single value.
  Press **Add condition** to mix fields in one rule (for example genre
  *Western, Musical* **and** year *gte 1950*); a menu then chooses whether a
  title must meet **all conditions** or **any condition**.

  ![Adding a smart category with several values](docs/screenshots/categories-multi-value.png)

  **Editing a rule:** press the **pencil** icon on a smart category to change
  its rule later, without deleting it. **Also remove titles that no longer match
  the new rule** (on by default) takes out titles the old rule had placed;
  untick it to only add. Titles you removed by hand stay out either way. Every
  condition can be changed, removed, or added to, including the mixed-field rules
  the AI suggestion makes. Only the built-in *All Movies* / *All TV Shows*
  categories can't be edited here.

  Titles can also be placed by hand into a rule-based category (marked
  **(rule)**) from the **Place in category** menu on the bulk bar. They stay
  until you remove them, unless you save the rule with **Also remove titles
  that no longer match** ticked, which clears hand-placed titles that don't fit
  the rule.

  ![Editing a smart category's rule](docs/screenshots/categories-edit-rule.png)

- **Search, select, and bulk actions** — the same search bar, **Select
  visible**/**Deselect visible**, and shift-click range-select as the Exclude
  Categories picker, plus bulk **Enable selected**/**Disable selected**/
  **Delete selected** buttons once you've checked a few. Deleting a category
  only unplaces items from it — nothing in your pool is touched.

- **Periodic reconciliation** — smart categories are evaluated whenever an
  import, provider sync, curation change or saved rule change touches them, and
  on top of that a safety-net pass re-checks every smart category across the
  whole library every 15 minutes. That pass is on by default; to turn it off,
  untick **Configuration → Refresh Schedule → Periodic smart-category
  reconciliation** and press **Save**. The 15-minute interval is fixed and
  can't be changed. Unticking it stops only that pass — the event-driven
  evaluation above keeps working.

### Missing Artwork

Movies/series with no poster — usually because the source provider's own
catalog data just didn't include one. Search or filter (by language, see
below), then either pick a real TMDB match per item (with an AI-suggest
option) or blanket-apply one image to everything matching your filter at
once — useful for content that will never have a real per-title poster
(e.g. a batch of clips from the same creator/source).

![Missing Artwork queue](docs/screenshots/missing-artwork.png)

**Artwork Review page.** For a bigger, table-style view, click **Open Artwork
Review** in the Missing Artwork popup. Each row expands to show TMDB
suggestions, searched in your local TMDB library first and falling back to
the TMDB API (when a key is configured) only if the local library has no
answer. Picking a suggestion saves the poster and the TMDB identity, shows a
confirmation, and refreshes the queue and the counts. When the search finds
exactly one result whose title and year match the card and that has a poster,
it is applied for you automatically; anything ambiguous, or where the year
differs, is left for you to choose. **Hide adult** is on by default (adult
titles stay playable and are one toggle away). Closing the Missing Artwork
popup while **Bulk resolve with AI** is running now cancels that job, so it
no longer keeps working through titles in the background.

![Artwork Review page with a TMDB suggestion for a title whose year differs, left for you to choose](docs/screenshots/artwork-review.png)

Also supports **archiving**: hide matching items from this queue (and
Needs Review, and Duplicate Finder) without deleting anything — still fully
browsable, playable, and usable in categories, just no longer flagged as
needing attention. Useful for content you've decided not to curate further
(e.g. a language you don't plan to add posters for).

**Broken posters repair themselves.** If a card's poster fails to load (the
provider's image host is gone, or the stored address has no image path) and
the title has a TMDB id, the card asks once for TMDB's poster, saves it and
shows it. A title TMDB has no poster for keeps its normal placeholder and
isn't asked again that session. The Portal does the same, only for titles in
the signed-in user's own library.

### Language Filter

The same language-based filtering as Missing Artwork, but over your *whole*
library — a title with a real poster is just as much "not in your language"
as one without.

![Language Filter with a live archive preview](docs/screenshots/language-filter.png)

Two independent ways to isolate content by language:

- **Non-Latin script detection** — flags titles containing Arabic, Thai,
  Chinese/Japanese/Korean, Cyrillic, Greek, Hebrew, or Devanagari
  characters. Broad and automatic, no setup needed.
- **Language-prefix picker** — many providers tag dubbed/subtitled variants
  with a leading code like `AR|`, `FR|`, `EN|`. The picker shows exactly
  which codes are actually present in *your* catalog, with real counts —
  not a fixed guessed-in-advance list, so it adapts to whatever your
  providers actually use, including non-language category tags some
  providers reuse the same convention for (you'll see those too — just
  don't select ones that obviously aren't languages).

**Archiving here is sibling-aware by design**: type a code (or several) into
*"Keep a title if also available as"*, and a title only gets archived if a
copy also exists in a kept language (or with no language tag at all) —
never your only copy of something, just because it happens to not be in a
language you picked. The archive button shows a live preview
(`Archive all filtered (25 of 36 — 11 would be skipped)`) that updates as
you adjust the filter, so you can see exactly what will happen before you
commit to it.

### Duplicate Finder

Some duplicates now resolve themselves automatically, before you'd ever see
them here: whenever enrichment confirms or refreshes a movie's or series'
TMDB id, anything else in your pool sharing that exact id gets merged in
right away — a shared TMDB id is unambiguous proof, so there's nothing for a
human to review. This never merges on a fuzzy or heuristic match, only an
exact shared id, and it still respects any pair you've already told the
Duplicate Finder to **Ignore** (below) — a dismissed pair stays split even
if it later shares an id. Auto-archiving disabled-language content (see
[Enabled Playback Languages](#enabled-playback-languages) above) works the
same automatic way. An item archived this way (or by an import-exclusion
rule) also stays archived when a *different* provider's own import later
matches it by name — only re-importing from the exact same source it was
archived from can bring it back, so one provider's catalog never silently
resurrects something another provider's rules already hid. What's left for
Duplicate Finder itself is everything that isn't (yet) that clear-cut,
found three ways at once:

- **Cosmetic punctuation** — a colon, a dash, quote style — the same title
  formatted slightly differently by different providers.
- **Adjacent-year mislabeling** — the same name with years one apart (a
  provider getting a release year wrong by one is a common, real pattern).
  A gap of two or more years never clusters — that's almost always two
  different films that happen to share a title, not a duplicate. A same-name
  row with **no year at all** (a common provider pattern) still joins the
  group when it shares a confirmed TMDB id with a dated row already in it —
  the same proof standard used to split conflicting matches apart, just
  applied the other way to join a matching one.
- **A shared TMDB id** — when two candidates carry the same TMDB id, that's
  confirmed proof they're the same real title, even across a bigger year
  gap than the rule above alone would allow. A *conflicting* TMDB id is
  treated the opposite way: proof they're genuinely different, so that pair
  is ruled out and never shown as a duplicate at all.

A candidate in a group that has no TMDB id or no year shows a **Find TMDB
match** (or **Fix missing year**) link that opens an inline picker, so you
don't have to leave the page: it searches by name (your local TMDB library
first, then TMDB), lets you pick the exact result or enter a year and TMDB ID
by hand, and **Save** records them and refreshes the group. If the saved
identity matches a title already in your pool, the two merge, as everywhere
else in the app.

There's also an **opt-in fourth check, off by default**: a checkbox above the
scan button groups a quality-tagged title with its plain version — e.g.
"4K: Predator" with "Predator", "4K-DE - Severance (2022) (US)" with
"Severance (2022)" (a compound quality+country prefix and trailing
country-code suffix, both allowlist-only against known codes so a real title
that happens to end in a parenthetical is never mistaken for one) — as
candidates too. Leave it off and those stay two separate, unrelated pool
entries, same as today. Turn it on, merge the group, and Stream Priority's
"quality" mode (Configuration) then picks whichever source is actually the
best quality automatically — this is purely about getting split rows
*grouped* for review; nothing merges on its own just from turning the
checkbox on.

Each candidate shows its poster, a **same TMDB match** badge when a shared id
confirms the group, and a per-candidate **true match**/**year mismatch** badge
comparing that candidate's own year against TMDB's real release year for that
id — a shared id only proves the title matched, not that a given row's year
field is correct. An inline **Preview** (Direct/Transcoded/HLS, same as the
main player) lets you play more than one candidate side by side before
deciding. Pick which candidate to keep — the rest merge into it (sources,
categories, and episodes all move over automatically, nothing is lost) — or
**Ignore** a group that isn't actually a duplicate so it stops resurfacing on
future scans. The pre-selected candidate favors TMDB confirmation over raw
source count — a candidate with a confirmed, cross-checked TMDB match is
picked by default even if another candidate happens to have more sources,
since an unconfirmed candidate outranking a confirmed one by source count
alone was more often wrong than right. Still just a starting point — pick a
different one any time before merging.

**Check TMDB-confirmed matches** goes a step further: it checks every group in
the current scan against TMDB in the background (a real API call per
candidate id, so it can take a few minutes on a large scan — progress shows
live). A group counts as **confirmed** when every candidate shares the same
TMDB id — that alone is proof they're duplicates. The merge target is
whichever candidate's name matches TMDB's own title exactly, when one does;
otherwise the most-sourced candidate is used instead of dropping the group.
Confirmed groups are pulled out of the manual review list entirely and
offered as a single **Merge all confirmed matches** action — one click merges
the whole batch, since there's no real ambiguity left for a human to resolve.

A second, separate tier catches the case where only *one* candidate in a
group carries the shared TMDB id and the rest have no id at all — less
airtight than a corroborated match (no sibling confirms the id), so it's
never folded into the confirmed batch above. It's only offered when that
lone candidate's own year also matches TMDB's canonical year for that id
(the same self-consistency check behind the per-candidate **unconfirmed**
badge) — a candidate whose year *doesn't* match is never trusted here.
**Trust TMDB for these too** merges this second tier in one click, same as
the confirmed batch.

**Bulk resolve this page with AI** goes further still, for the groups
neither of the above can touch — a group with **no** shared TMDB id at all,
where a human would normally have to eyeball genre/plot to tell a real
duplicate from a coincidental name+year collision (a remake, an unrelated
title). The AI is only asked to judge those; a group that already agrees on
one TMDB id merges immediately with no AI call needed, and a group with a
genuine conflicting TMDB id is never merged regardless of what the AI says
— same rules as the tiers above, just extended to cover what they can't.
Scoped to the current page (not the whole scan) since each group judged
this way is a real AI call. See [§10](#10-ai-assisted-features) for the
full bulk-resolve behavior shared with Needs Review and Missing Artwork.

Each candidate also has its own **flag** icon to report "this isn't
actually the same title" directly from the group, without leaving Duplicate
Finder — see [Flagging wrong content](#flagging-wrong-content) in §9.

![Curation & Maintenance: each tool is a collapsible section, including Orphan Checker, Duplicate Finder, TMDB Lists, Episode discovery and Sync History](docs/screenshots/curation-tools.png)
![Duplicate Finder with TMDB-confirmed matches](docs/screenshots/duplicate-finder.png)

### Needs Review

Items imported with no year, where more than one existing pool entry shares
the same name — too ambiguous to auto-merge, so they're held out of every
category until you (or the AI, as a suggestion) pick the right one, usually
from a real TMDB match rather than having to research it yourself.

An item imported with no year is also never attached to an existing title
whose confirmed TMDB id is **different** from the id the provider sent for it.
Two films that share a name (a remake, say) stay separate entries across
re-imports; the new one is created on its own and held here until you give it
a year.

### Metadata Review

A broader, sidebar-level version of the same idea (**Metadata Review** nav
item) — fixes active titles a provider left without a usable TMDB identity
(missing, blank or whitespace-only), whether or not a release year came with
it, plus the same ambiguous-year hold queue Needs Review covers above.
Archived titles are never listed, and a title you resolve with a year but no
TMDB id counts as settled and stays out of the queue. A provider supplying neither a TMDB id nor a year never even entered
the ambiguity detector Needs Review relies on, and is a common real cause of
duplicate-looking titles that Duplicate Finder can't cleanly resolve on its
own. Movies/TV Shows tabs, a **Hide adult titles** toggle, and bulk select
with **Archive selected** and **Resolve selected with AI** (the same
AI-assisted TMDB matching described in [§10](#10-ai-assisted-features), just
scoped to this queue) — search TMDB and select the exact result to record a
confirmed TMDB id and year; if the corrected identity already matches an
existing pool entry, sources and categories merge into it automatically,
same as everywhere else in the app. A title that has its own, different TMDB
id never merges into another one just because the name and year match — see
*Rename / fix year* above. The search looks in your
local TMDB library (TMDB Library page) first when it is on, and only asks TMDB
when that has nothing, so a name search works even without a TMDB key as long
as the local library can answer it. Suggested TMDB matches are narrowed to
the same cleaned title and year as the item, and a quality prefix or tag a provider
adds to the name (`4K:`, `[4K]`, `UHD |`, `HD:`, a trailing `4K-EN -`) is stripped
from the automatic search first; text you type into the search box yourself is
never altered.

**Existing matches.** The **Existing matches** button on this page lists
titles that have no TMDB identity of their own but share a name with a title
already in your catalog, for Movies and TV Shows separately. Each row shows the
incoming title, the existing candidate(s) and why they look alike (same title and
year, year differs by N, or year missing). Choose a candidate with its radio
button, then:

- **Approve merge** merges the incoming title into the chosen existing one:
  sources and category placements move to the existing title, which keeps its
  identity.
- **Keep separate** keeps both titles active and dismisses the pair so it is
  not suggested again.
- **Archive selected** archives the incoming title and removes its category
  placements.
- **User Merge** (also on the main Metadata Review list) searches TMDB for each
  selected title and applies the result **only when exactly one candidate** is
  found. Titles with no candidate, or several, are skipped and listed with the
  reason; nothing is guessed.

Every bulk action asks you to confirm first, and shift-click selects a range.
**Hide adult titles** is on by default here.

![Metadata Review's Existing matches view](docs/screenshots/existing-matches.png)

A series that already carries a TMDB id but no year gets resolved
automatically in the background after each provider import, straight from
that id — no provider detail request and no manual step needed — so it
often never appears in this queue at all. Any duplicate this uncovers
(two rows that turn out to share the same id) merges the same automatic
way described in Duplicate Finder above.

### Incorrect TMDB IDs

A sibling queue on the same page — different problem from Metadata Review
above, which is for titles with no TMDB identity at all. This one catches
a *stored* TMDB id that TMDB itself has since confirmed no longer exists (a
404 on lookup), so the item is surfaced here instead of silently carrying a
dead id forever. Same shape as Metadata Review: Movies/TV Shows tabs and
bulk select with **Resolve selected with AI** — search TMDB and select the
exact result to replace the bad id, same merge-if-it-already-exists
behavior as everywhere else. Empty most of the time; a clean message says
so when there's nothing currently flagged.

### Suspect TMDB IDs

Some providers stamp one fake TMDB id — `999999`, `0`, `-1` — on hundreds of
unrelated titles. Because auto-merge and the Duplicate Finder join on TMDB
id, a placeholder like that could otherwise fold every one of those titles
into a single item. They no longer do: placeholder ids are ignored by
auto-merge and by the Duplicate Finder, new imports drop a placeholder id
instead of storing it, and an id shared by many clearly unrelated titles
(8 or more different names spread over 3 or more years, or 20 or more
names) is treated the same way. Real translations of one title (same id,
different language) are not affected and still merge.

This card, on the same Metadata Review page, lists every suspect id still in
your catalog with the titles using it and why it was flagged. **Clear ID**
removes the id from every listed title (and drops any failed-lookup entries
for them) so they fall into the normal Metadata Review queue and can be
matched properly; **Clear all** does the same for every suspect id at once.
Only ids currently flagged can be cleared here — a real id is refused.
Merges that already happened before this check existed are not undone.

![Suspect TMDB IDs card](docs/screenshots/suspect-tmdb-ids.png)

### Orphan Checker

Finds dead rows a provider deletion (or a bug) can leave behind — a series
with neither a provider-level source nor a single episode source anywhere,
or movies/episodes with zero sources at all. A series that still has real
sources from another provider is never flagged, even if the provider it was
originally imported from is long gone — only a series with *zero* sources
left, from any provider, is actually broken. Run it periodically, especially
after removing a provider. It won't flag a series with no episodes yet —
that's normal for anything not yet lazily enriched, not broken. Once a scan
finds anything, a **Delete N orphans** button purges everything the scan
found in one action — useful when a provider's fully abandoned and its dead
rows just need to go, rather than investigating one at a time.

### Language Backfill and Language Split

Two related maintenance tools, both scanning the whole catalog and safe to
re-run any time (each becomes a no-op once nothing's left to fix):

- **Language Backfill** — every source's language (used by Enabled Playback
  Languages, Import Language Exclusion, and Duplicate Finder's language
  matching) is detected from its raw title and provider category. A source
  written before that detection existed on a given import path — or
  classified by a since-fixed version of it — sits with the wrong value
  until backfilled. This includes provider categories that carry the tag at
  the end of the name (`Series Korean [KR]`), which older versions read as
  English. Scan shows what's missing or outdated per table/language
  code with sample titles; **Backfill N rows** applies it, then run
  **Language Split** to separate any foreign-language copy that had been
  merged into an English title of the same name.
- **Language Split** — a movie or series with sources in two languages that
  share no common source can end up merged into a single catalog entry from
  before the auto-merge language gate existed (a shared TMDB id used to be
  the only thing auto-merge checked). Language Split finds and undoes those:
  the largest-source language stays on the original entry, and every other
  language gets split off into its own new entry with its own sources (and,
  for a series, its own episodes) and the same category placements. Run
  this after Language Backfill — it depends on accurate per-source
  language.

### Language Mismatch Report

A provider's category or title says what language a movie or episode is
supposed to be in, but the file itself can disagree. The **Language Mismatch
Report** (sidebar → System) reads the language tags embedded in the audio of a
few sources at a time and lists the ones that don't match what the catalog says.
Nothing is changed until you decide; it is an audit, not an automatic fix. The
report lists up to 1,000 real mismatches at a time; sources with no usable tag
(those belong to **Unknown language review**) never use up that allowance.

![The Language Mismatch Report, with monitoring off, auto-clean off and nothing waiting for review](docs/screenshots/language-mismatch-report.png)

**Shows are checked by their first episode.** For each show on each provider,
the first episode is opened. If it confirms a language you want, the rest of that
show's episodes on that provider, including new seasons, are given the same
language and approved without being downloaded, and read **(from first
episode)**. Movies are always checked one by one.

**A wanted language in the audio is settled for you.** When the audio holds a
language you want but the provider labelled the source differently, the label is
changed to that language and approved, exactly as if you had clicked Apply. Your
primary language wins when several wanted languages are present. Audio tagged
MULTI under a label you already want keeps that label, since it does not name
the languages and so cannot contradict it. Only audio with
no wanted language is listed here for your decision, and untagged audio goes to
Unknown Language.

**How a check works.** The app reads only the first small chunk of a source's
stream (not the whole file), saves it to a temporary file and runs `ffprobe` on
it to read the audio tracks' language tags. One source can also be checked by
hand with the **Check language** button next to a source on a movie or episode.
A check never changes playback by itself.

- **Matches the catalog** — the source's language is confirmed, it is marked
  validated and is not checked again. These need no review.
- **Doesn't match** — it appears in the report with the configured language, the
  language found in the audio, and the proposed result.
- **No usable tag** — shown separately under **Unknown language review**, where you
  choose one of your enabled playback languages (your Primary Language is
  pre-selected) and confirm it. Rows can be selected in bulk: **Confirm selected as
  XX** records one language for all of them in a single request (up to 3,000 at a
  time), **Retry selected** queues them for another check, **Archive selected**
  archives the movie or series (the source itself is kept), and **Delete selected**
  removes the sources, up to 250 at a time. Each asks for confirmation first.

**Monitoring is off by default.** Press **Enable monitoring** to let the app check
sources quietly in the background, or **Run one cycle now** to run a single batch.
Under **Monitoring controls** you set how many sources are checked per cycle, the
seconds between cycles and an optional daily cap (leave it blank for no cap). Each
check uses one provider connection and one short `ffprobe` run, so start small;
the contributor who built this feature reported roughly one to two CPU cores and
about 600 MB of memory in use at 30 sources per cycle.

**Provider safeguards.** The checks rotate across your active providers. They use
the same connection-limit coordination as downloads, so a provider with no free
connection is never pushed:

- A provider with no free connection is put on a **capacity hold** and retried two
  hours later. **Provider capacity holds** lists each hold with its next retry
  time. Other providers carry on meanwhile.
- A provider that answers with errors or throttling gets its pace reduced, then is
  paused for the rest of the day. **Provider probe history** shows how each provider
  is doing, and a paused provider can be put back to normal from there.
- A source that fails twice is **quarantined**: it is left out of the checks and of
  normal playback until you look at it. **Probe issues** lists deferred (failed once,
  still in rotation) and quarantined sources. For each you can approve it after
  playing it yourself, retry it, or delete it.

**Deciding on a mismatch.** Every action asks you to confirm first, and rows can
be selected in bulk (shift-click selects a range):

- **Apply language** — records the language found in the audio as the source's
  language. The movie or series is not archived. A row is proposed automatically
  when the audio carries one language, or several of which only one is in your
  enabled playback languages (for example Spanish and Turkish proposes Spanish).
  When two or more enabled languages are present, the row shows a **Choose
  language** list of just those; pick one and use **Apply selected language**.
- **Apply XX to selected** — pick a language next to the button to record it on
  every selected source whose audio contains it. Other selected rows are not
  changed, stay selected and are counted in the summary.

  ![Every pending row selected, with ES chosen next to "Apply ES to selected (6)"](docs/screenshots/language-apply-to-selected.jpg)

  ![The summary after applying: 6 sources relabeled, 2 not changed and still selected](docs/screenshots/language-apply-result.jpg)
- **Archive parent** — shown when every language found is outside your enabled
  playback languages. It sets the source to the language found, which hides that
  source, and archives the movie or series **only if no other source has a wanted
  language**; if another feed is wanted, the title stays active.
- **Keep as-is** — changes nothing and stops future checks of that source.
- **Approve all proposed** — applies each row's proposed action in one go after a
  single confirmation, and reports one summary. A language you already decided on a
  source is never overwritten by a later check.

A language you confirm by hand is shown as "Language: XX (confirmed)" in the source
preview. Manual approvals are recorded the same way as checks, so they appear under
**Completed checks today** and count toward any daily cap.

#### Auto-clean unwanted-language feeds (off by default)

An optional extra under the report, **Auto-clean unwanted-language feeds**, does
the "hide it" part without you clicking. It is **off by default** and nothing
happens until you press **Turn on auto-clean** and confirm.

A feed is hidden only when three independent signals agree: the audio check found
tracks and none is a wanted language, TMDB's original language is not a wanted
language, and no TMDB spoken language is wanted either. It only hides a feed while
another wanted feed keeps the title playable (it never archives a title), and it
never touches a source someone already decided. It reads only checks already done
and TMDB details already stored, so it contacts neither your providers nor TMDB.

- **Preview what it would hide** lists the feeds it would act on, and how many it
  left alone and why, without changing anything.
- It works in small batches (**Feeds per batch**, default 25; **Seconds between
  batches**, default 300; **Cooldown after other jobs**, default 900), pauses while
  an import, sync, enrichment or episode preloading is running, and waits the
  cooldown afterwards. After a restart it waits one cooldown before its first batch.
- **Recent auto-clean changes** logs every feed it hid with the old and new
  language. **Revert** puts a feed back exactly as it was, and auto-clean will not
  touch that feed again. A change can be reverted once.

![The auto-clean panel, off, with its pacing settings](docs/screenshots/language-autoclean.png)

When a check finds a mismatch, a notice appears in the bell at the top of the
screen. It clears itself the next time you open the report and nothing is left to
review. On a library of a million
sources the **Eligible sources** total is recalculated at most every five minutes,
so the report opens quickly after the first load.

---

## 12. TMDB integration

A free [TMDB API key](https://www.themoviedb.org/settings/api) (v3 auth)
under Configuration → API Keys is used for **all** TMDB lookups — bulk
metadata enrichment, ID matching, trailers and library-source matching, not
just the features below. TMDB's terms require attribution (shown on the
Configuration page and in the README) and limit how long TMDB data may be
cached (6 months); the key is yours, so following
[TMDB's API terms](https://www.themoviedb.org/api-terms-of-use) is up to you.
The optional local TMDB library is off by default; turn it on from the TMDB Library page in the sidebar
(it needs the TMDB key above). It fills your catalog's movie and show IDs first,
then the most popular TMDB titles (**Popular titles to keep**, default 25,000 movies
and 25,000 shows; **0 = catalog only**), so newly imported titles are usually local
already and need no TMDB call. Each stored title takes about 5 KB, so the default adds roughly 300 MB of disk
and about 50,000 TMDB requests spread over the first fills (the daily request budget still applies); lower
the number to keep the library smaller. It refreshes records after 150 days, keeps any
stored title until 170 days, never serves data older than that, and compacts
the file when deletes leave more than a quarter of it free. The TMDB Library page
has a cleanup preview, so you can review the affected records before
applying removal. Once it is on, TMDB's daily ID export is downloaded at most
once a day (no API key or request budget needed) so name search can be
answered locally.

**Match titles without a TMDB ID.** Providers send plenty of titles with a clean
name and year but no TMDB ID. Without one they can't merge with the same title
from another provider (you see duplicate cards), and they are never enriched. With
the local TMDB library on, the app matches them for you: after each fill burst it
takes up to **Titles to match per burst** of them (default 2000; **0 turns it
off**) and looks each up by name and year, in the local library first and TMDB
search on a miss. The same never-guess rule as the rest of the app applies:

- a confident match sets the TMDB ID, and merges the title with any existing one
  that already has that ID, as if you had fixed it by hand;
- anything uncertain (TMDB's year differs, several titles share the name) sets
  nothing and is listed in **Metadata Review** with the candidates, so you pick;
- titles TMDB doesn't know are retried after a week;
- a network error or rate limit is simply retried on the next run.

Names like "Show (2022)" are searched by the bare title. Click **Match titles
without a TMDB ID** to run a pass now; the page shows the last pass's counts and
an "Answered locally today" hit-rate, so you can see how many lookups cost no TMDB
request. Search answers it saves are kept only within the six-month limit above
and are removed by the daily cleanup after that.

![TMDB Library page](docs/screenshots/tmdb-library.png)

The TMDB key unlocks real TMDB search for the Needs Review
and Missing Artwork flows above, plus two ways to auto-populate
categories from a public list — both only ever place items already present
in your pool; neither pulls in anything new.

- **TMDB Lists** (Curation & Maintenance) — link a public TMDB List (a
  personal watchlist, or a well-known curated list like IMDB's Top 250) to
  create a **new** category pair from it in one step. A list can contain
  both movies and shows, so linking one creates a paired movie category and
  series category — kept separate since Dispatcharr's movie and TV catalogs
  are different endpoints. This is the quick path for "I don't have a
  category for this list yet."
- **Genre Categories** (Curation & Maintenance) — one click to replace provider
  categories like "EN - ACTION & WAR" with plain genres. **Load genres** lists
  the genres in your library (TMDB supplies them, so run enrichment first;
  providers also write odd spellings, so rare ones are hidden below the "at
  least N titles" threshold). Tick the ones you want and **Create** makes a smart
  category for each, named after the genre with the rule *genre contains …* (a
  title in several genres appears in each). Existing category names are skipped,
  and the new categories fill in over the next minute. To show only them in
  Dispatcharr, open the VOD Manager M3U source there and turn off the other
  groups (and "auto sync new categories") before refreshing.

  ![Genre Categories picker](docs/screenshots/genre-categories.png)
- **MDBList Lists** (Curation & Maintenance) — the same quick path for an
  [MDBList](https://mdblist.com) list: enter its list ID and a name template
  and it creates a paired movie and series category linked to it (needs your
  MDBList API key under Configuration → API Keys). Lists linked this way appear
  in their own section, separate from TMDB Lists.

  ![TMDB Lists and MDBList Lists sections in Curation & Maintenance](docs/screenshots/mdblist-lists.png)

- **List Sync** (Manage Categories → the list icon on any category) is the
  more general version — attach one or more list sources, of either kind,
  to **any existing category**, movie or series. Mix sources freely on the
  same category (e.g. a TMDB List and an MDBList list both feeding one
  "Top Horror" category); the same title appearing on more than one linked
  source is naturally deduplicated, never placed twice. A free
  [MDBList API key](https://mdblist.com) (Configuration → API Keys) unlocks
  MDBList as a second source kind, alongside TMDB Lists.

**Finding a list's ID.** A TMDB List ID is the number at the end of a list's
own page, `themoviedb.org/list/<number>`. Only user-made lists have one. An
MDBList ID is the list's numeric ID, shown in the list's API/Info section on
mdblist.com. Lists of any length are fetched in full (MDBList lists are read
page by page).

**TMDB charts.** TMDB's built-in browse pages — **Top Rated**, **Popular**,
**Now Playing**, **Upcoming** (movies) and **Top Rated**, **Popular**,
**Airing Today**, **On The Air** (TV) — are not lists and have no ID, so they
have their own source type: in **List Sync**, choose **TMDB Chart** and pick
one from the dropdown. TMDB keeps these charts current, so the category
follows them on the normal list-sync schedule (use *Mirror* mode to also drop
titles that fall off the chart). A chart source covers TMDB's top 500 entries.
A movie chart fills a movie category and a TV chart a series category.

> **Charts do not update on their own until you turn on List Sync.** Adding a
> chart source and clicking **Sync now** fills the category once; after that it
> only changes when you click **Sync now** again. To keep it current
> automatically, set **Configuration → Refresh Schedule → List Sync (hrs)** to
> how often it should re-check (e.g. `24` for daily — charts move slowly, so
> daily is plenty). That one setting applies to every category linked to a
> TMDB List, MDBList list or TMDB chart; it is blank (off) by default.
>
> **Titles that drop off the chart are not removed unless the category is in
> Mirror mode.** In the default **Add only** mode a sync only ever adds, so the
> category slowly accumulates everything that has ever been on the chart. Set
> the category's **On sync** mode to **Mirror (also removes)** (next to its
> sources) to have it track the chart exactly: anything no longer on the chart
> is removed on the next sync — including titles you placed by hand, so use
> Mirror only for categories that exist to reflect their sources. A sync where
> any source failed to load never removes anything.
>
> For a "stays up to date with Top Rated" category: add the chart, choose
> **Mirror**, and set **List Sync (hrs)**.

![TMDB Chart as a List Sync source](docs/screenshots/category-list-sync-tmdb-chart.png)

![Multi-source List Sync on a category, with the Add only / Mirror mode picker](docs/screenshots/category-list-sync-mirror-mode.jpg)

Both matching engines work the same way: each list entry's own TMDB id is
tried against your pool directly, falling back to a forgiving title+year
match (tolerating a provider mislabeling a release year by one) for pool
items that don't have a confirmed TMDB id yet — a real hit backfills the
id, so the match is instant on the next sync. Without this fallback, a list
only ever matched the handful of items a provider happened to tag with
their own TMDB id at import time, which is why a large curated list used to
place almost nothing. The full list is fetched regardless of size — a list
with hundreds of entries (e.g. IMDB's Top 250) is never capped at the first
page a provider's API returns.

**List Sync's two sync modes** (per category, next to its sources):

- **Add only** (default) — a hand-curated category (e.g. "Halloween -
  Kids") that you also want to top up from a public list. Nothing already
  placed is ever removed just because it fell off a list — only new matches
  get added.
- **Mirror (also removes)** — the category becomes an exact reflection of
  its linked source(s): anything previously placed by List Sync that's no
  longer on **any** linked list gets removed on the next sync. Built for a
  cycling list (a "Top 100" that changes week to week) where you want the
  category to track it exactly, not just accumulate everything it's ever
  contained. Skipped for that one sync pass if any linked source's fetch
  fails (rate limit, network hiccup, the list host briefly down) — a
  transient failure never gets treated as "everything not just
  reconfirmed is gone."

A manual **Sync now** on the category runs immediately; **Configuration →
Refresh Schedule → List Sync (hrs)** controls how often every list-sourced
category (TMDB List, MDBList or TMDB chart) re-syncs automatically — **blank
means off**, the default, in which case categories only update when you click
**Sync now**. A list-sourced category also has its own schedule dropdown in
Manage Categories (global / hourly / every 6h / daily / weekly) that overrides
the global interval for just that category, so a chart can refresh daily while
the others stay manual.

> **Want every list to update on a schedule?** Set it once, for all of them:
> **Configuration → Refresh Schedule → List Sync (hrs)**, for example `24` for
> daily. Every list-linked category left on **global** in its dropdown then follows
> that interval; a category with its own hourly / 6h / daily / weekly choice keeps
> its own. The dropdown itself shows the current global value (for example
> *global (every 24h)* or *global (off)*), and Manage Categories states it above the list.

![Manage Categories: a list-sourced category with its own schedule dropdown](docs/screenshots/list-category-schedule.png)

![Configuration → Refresh Schedule with the List Sync (hrs) setting](docs/screenshots/refresh-schedule-list-sync.png)

---

## 13. Backup and restore

Configuration → Backup & Restore lets you download, restore, or reset each
piece of state independently — configuration, login sessions, and the
catalog database. Useful for resetting a corrupted database without losing
saved credentials, or rolling back just the config. Database downloads use
SQLite's `VACUUM INTO` for a consistent snapshot even while the app is
actively writing to it.

**Diagnostics.** Configuration → Diagnostics has a "Download Diagnostic
Logs" button — it exports the app's own log history with provider
credentials, hostnames, and IP addresses scrubbed, safe to attach to a bug
report or support request without exposing anything sensitive about your
setup. The version shown in the top header (hover it for the branch/tag it
was built from) is worth including too, especially when running a `:dev`
build rather than a tagged release.

---

## 14. Troubleshooting

**A provider's catalog won't import / times out.** Check the User-Agent
override (§5) — some providers reject requests that don't look
browser-like. Also confirm the base URL and credentials work with a
regular XC client first, to rule out a provider-side issue.

**Catalog status says "Import failed for …".** The card names the provider
whose most recent import failed and the error type. Check that provider's URL,
credentials and User-Agent (§5), then run **Import** again. If several providers
fail, only the latest shows — Curation & Maintenance → Sync History lists each run.

**Emby/Jellyfin shows an empty library after the .strm export.** Confirm the
export reported files written, that the media server mounts the same folder
(read-only is fine) at the path you gave the library, and run **Scan Library**
again. Playback returning 401 means the XC user's IP allowlist doesn't include
the media server, or the base URL points at the wrong address (§6, Emby and
Jellyfin: the .strm export).

If the export says it wrote files but the folder you mounted is empty, check the
mount's **container path**: the *Output folder* in the export card is a path
inside the VOD & DVR Manager container, so it must be the path on the right-hand
side of your volume mapping (`strm_library:/strm` means Output folder `/strm`, not
`/app/strm`).

**Locked out of your own login.** Set `VODMANAGER_ADMIN_USER` and
`VODMANAGER_ADMIN_PASSWORD` as environment variables on the container and
restart — this overrides the stored login while set, letting you sign in
and set a new one from the UI. Remove the environment variables afterward.

**Dispatcharr says "Provider returned no VOD categories... aborting VOD
refresh."** This means VOD & DVR Manager currently has zero categories — normally
impossible since a fresh install auto-seeds "All Movies"/"All TV Shows"
(§6), but it can happen if every category was manually deleted. Create at
least one category (Manage Categories) and re-run the Dispatcharr sync.

**A Dispatcharr instance can't reach VOD & DVR Manager.** Double check the URL
you gave it during "Connect a new instance" is reachable *from that
instance's own network position*, not just from your browser — a
Docker-internal hostname won't resolve from a remote instance, and vice
versa.

**My list-linked categories never update by themselves.** By default they only
update when you click **Sync now**. Set **Configuration → Refresh Schedule → List
Sync (hrs)** (blank = off) to refresh every list-linked category on one schedule, or
pick hourly / 6h / daily / weekly on an individual category in Manage Categories (§11,
List Sync).

**A download says "Waiting: … in use by playback" or "at its connection limit".**
Downloads never take a connection a viewer is using, and a provider with no *max
streams* set counts as one connection. It starts by itself when the connection frees
up; set the provider's **max streams** if it really allows more (§6, Downloading
files). **"… said HTTP 429 (slow down)"** means the provider objected to the pace:
lower its speed cap or downloads-at-once under **Providers → Downloads**; the download
retries on its own with a growing delay.

**A download fails with "The provider returned a web page instead of a video file."**
The provider answered with a page instead of the video. The message now shows the HTTP status and the first
words of that page, which usually say why: an expired or blocked account, a login page, or an unsupported
link. (If the page says the connection limit is reached, the download simply waits and tries again.) Check
the title plays from **Preview** on the VOD page; if it does not, the source is dead or the account has
expired. With several sources, failover moves on to the next one by itself.

**The progress bar sits at 50% while it is re-encoding.** The first half is the download and the second
half the re-encode. The bar moves with the encode when the file reports its length; if it does not, the bar
follows how much of the file ffmpeg has read, and the status line shows how much has been written so far.

**Downloads start fast and then crawl (0.5 to 2 MB/s).** Provider speeds vary a lot per request, and some providers
slow an account after several big transfers in a row. The queue note shows the live speed and the server id; with
**Reconnect when slow** on (the default) a crawling transfer is resumed on a fresh connection by itself. You can also add a
**Pause between** downloads, lower **At once per provider**, pick a different source for the title, or try again later.
A VPN or other network path can change which server the provider sends you to.

**Movies/series show up as duplicates.** Run Duplicate Finder (§11) — most
duplication is either a punctuation difference between providers (that
tool) or a language variant (Language Filter, §11). If neither explains
it, check Needs Review for an unresolved year ambiguity.

**A title has no poster.** Check Missing Artwork (§11) — it's usually
either genuinely unavailable from the source provider, or fixable with a
real TMDB search from there.

**Something's wrong with the database.** Configuration → Backup & Restore
lets you download a snapshot before troubleshooting further, and reset just
the database (keeping your saved login/config) if you need a clean slate.
