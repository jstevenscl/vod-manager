import { Fragment, useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import Hls from 'hls.js'
import { Activity, AlertCircle, Archive, ArchiveRestore, ArrowRightLeft, CalendarClock, CalendarDays, CheckCircle2, ChevronDown, ChevronRight, ChevronUp, Copy, Download, Eye, EyeOff, Film, Flag, Gauge, HardDriveDownload, ImageOff, Info, Languages, LayoutGrid, List, Loader2, Mail, Pencil, Play, Plus, Power, PowerOff, RefreshCw, RotateCcw, Search, Settings, ShieldCheck, Sparkles, FolderMinus, Stethoscope, Tag, Trash2, Tv, Type, Upload, Users, Wrench, X, Zap } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Chip, inputCls, KpiTile, QuotaBar, SectionCard, StatusPill } from '@/components/dvr-shared'
import api from '@/lib/api'
import { toast } from '@/lib/toast'
import { askConfirm, ConfirmDialogHost, notify, NotifyDialogHost } from '@/lib/confirm'

interface Provider {
  id: number
  name: string
  base_url: string
  username: string
  max_streams: number
  is_active: number
  priority: number
  provider_type: 'xc' | 'plex' | 'emby' | 'jellyfin' | 'library' | 'dispatcharr_dvr'
  shared_connection_limit: number | null
  custom_user_agent: string | null
  download_speed_limit_mbps?: number | null
  download_max_concurrent?: number | null
  download_pause_seconds?: number | null
  has_password: boolean
  movie_count: number
  series_count: number
  episode_count: number
  last_movie_provider_total: number | null
  last_series_provider_total: number | null
  synced_connection_count: number
  live_account_count: number
  sub_account_count: number
  import_exclude_categories: string[]
  import_exclude_uncategorized: number
  dispatcharr_connection_id: number | null
  dvr_local_path: string | null
  dvr_movie_category_id: number | null
  dvr_series_category_id: number | null
  dvr_delete_after_copy: number
  auto_create_categories: number
  archive_new_categories: number
  library_backend: 'local' | 'smb' | 'sftp' | 's3' | 'gdrive' | 'dropbox' | 'box'
  library_remote_config: Record<string, unknown>
  has_library_remote_secret: boolean
}

interface ExcludedCategoryPurgePreview {
  dry_run: boolean
  provider_id: number
  saved_category_names: string[]
  saved_exclude_uncategorized: boolean
  movie_sources_removed: number
  series_sources_removed: number
  episode_sources_removed: number
  movies_deleted: number
  series_deleted: number
  sample_movies: string[]
  sample_series: string[]
  proposed_category_names: string[]
  proposed_exclude_uncategorized: boolean
}

interface RecordingProfile {
  id: number
  provider_id: number
  label: string
  tvg_id: string | null
  title: string
  title_mode: 'exact' | 'contains' | 'search' | 'regex'
  description: string | null
  description_mode: 'contains' | 'search' | 'regex'
  mode: 'all' | 'new'
  channel_id: number | null
  target_movie_category_id: number | null
  target_series_category_id: number | null
  dispatcharr_user_id: number | null
  backfill_mode: 'pointer' | 'download' | null
  monitored: number
  created_at: string
}

interface DispatcharrUser {
  id: number
  username: string
  stream_limit: number
  channel_profiles?: number[]
}

interface DispatcharrChannelProfile {
  id: number
  name: string
  channels: number[]
}

interface DvrUpcomingRecording {
  id: number
  channel: number
  start_time: string
  end_time: string
  custom_properties?: {
    program?: { title?: string; sub_title?: string | null }
    scheduled_by?: { dispatcharr_user_id?: number; dispatcharr_username?: string | null; profile_label?: string } | null
  }
}

interface EpgSearchProgram {
  id: number
  title: string
  sub_title: string | null
  start_time: string
  end_time: string
  tvg_id: string
  channels: { id: number; name: string; channel_number: number | null; channel_group: string | null; tvg_id: string }[]
}

interface DvrUserLimit {
  id: number
  provider_id: number
  dispatcharr_user_id: number
  dispatcharr_username: string
  stream_reserve: number
  disk_quota_bytes: number | null
  retention_max_age_days: number | null
  retention_max_episodes_per_show: number | null
  default_movie_category_id: number | null
  default_series_category_id: number | null
  quota_policy: 'hard_fail' | 'delete_oldest'
  created_at: string
}

interface PortalAccount {
  id: number
  provider_id: number
  dispatcharr_user_id: number
  username: string
  email: string | null
  totp_enabled: number
  totp_last_counter: number | null
  created_at: string
}

interface RetentionCandidateMovie {
  movie_id: number
  source_id: number
  name: string
  year: number | null
  created_at: string
  reason: string
}

interface WatchSession {
  id: number
  dispatcharr_connection_id: number
  client_id: string
  dispatcharr_user_id: number | null
  dispatcharr_username: string | null
  content_type: string | null
  content_name: string | null
  content_uuid: string | null
  client_ip: string | null
  bytes_sent: number
  position_seconds: number | null
  started_at: string
  last_seen_at: string
  ended_at: string | null
}

interface RetentionCandidateEpisode {
  episode_id: number
  source_id: number
  series_name: string
  season_number: number
  episode_number: number
  name: string
  created_at: string
}

interface DispatcharrConnection {
  id: number
  label: string
  url: string
  has_token: boolean
  vod_relay_account_id: number | null
  created_at: string
}

interface DiscoveredAccount {
  dispatcharr_account_id: number
  dispatcharr_profile_id: number
  name: string
  username: string | null
  password: string | null
  credentials_unparseable: boolean
  server_url: string
  max_streams: number
  already_linked: boolean
}

interface ProviderLiveAccount {
  id: number
  provider_id: number
  dispatcharr_connection_id: number
  dispatcharr_account_id: number
  dispatcharr_profile_id: number | null
  connection_label: string
}

interface ProviderSubAccount {
  id: number
  provider_id: number
  label: string
  username: string
  password: string
  max_streams: number
  is_active: number
  sort_order: number
}

interface DispatcharrAccountProfile {
  id: number
  name: string
  current_viewers?: number
  max_streams?: number
}

interface XcCredentials { username: string; password: string }

interface LockoutSettings {
  lockout_max_attempts: number
  lockout_window_seconds: number
  lockout_duration_seconds: number
}

interface RefreshSettings {
  catalog_refresh_seconds_xc: number
  catalog_refresh_seconds_plex: number
  catalog_refresh_seconds_emby: number
  catalog_refresh_seconds_jellyfin: number
  enrichment_ttl_seconds: number
  tmdb_sync_interval_seconds: number | null
  smart_category_reconciliation_enabled: boolean
  episode_trickle_batch: number
  episode_trickle_interval_seconds: number
  episode_trickle_spacing_seconds: number
}

interface BackupComponent {
  id: string
  label: string
  kind: 'json' | 'sqlite'
  exists: boolean
  size_bytes: number
  modified_at: number | null
}

interface ActivitySession {
  conn_id: string
  kind: 'movie' | 'series'
  title: string
  provider_name: string
  provider_type: 'xc' | 'plex' | 'emby' | 'jellyfin' | 'library' | 'dispatcharr_dvr'
  started_at: number
  bytes_sent: number
  total_bytes: number
  duration_secs: number | null
  range_start_byte: number
}

interface CurrentBestSource {
  provider_name: string
  is_failing: boolean
  consecutive_failures: number
}

interface StreamFailure {
  id: number
  kind: string
  title: string
  username: string | null
  attempts: { provider: string; error: string }[]
  final_reason: string
  created_at: string
  current_source: CurrentBestSource | null
  series_providers: string[] | null
  client_ip: string | null
  client_label: string | null
}

interface BlockedMovie {
  id: number
  name: string
  year: number | null
  poster_url: string | null
  stream_blocked_at: string | null
  sources: {
    source_id: number
    provider_id: number
    provider_stream_id: string
    container_extension: string
    provider_name: string
    consecutive_failures: number
    last_failed_at: string | null
  }[]
}

interface FlaggedContentItem {
  level: 'movie' | 'series' | 'episode' | 'movie_source' | 'episode_source'
  id: number
  title: string
  reason: string | null
  flagged_at: string | null
  context: { movie_id?: number; series_id?: number }
}

interface NeedsReviewItem {
  id: number
  name: string
  year: number | null
  tmdb_id?: string | null
  needs_year_review?: number
  is_adult?: number
  genre: string | null
  sample_episode_id?: number | null
  sample_source_id?: number | null
  sample_episode_source_id?: number | null
  imported_season_count?: number
  imported_episode_count?: number
}

interface NeedsReviewData {
  movies: NeedsReviewItem[]
  series: NeedsReviewItem[]
}

interface OrphanGroup {
  count: number
  sample: { id: number; name: string }[]
}

interface OrphanReport {
  orphaned_series: OrphanGroup
  sourceless_movies: OrphanGroup
  sourceless_episodes: OrphanGroup
}

interface UncategorizedReport {
  movies_needing_year_review: OrphanGroup
  series_needing_year_review: OrphanGroup
  movies_uncategorized: OrphanGroup
  series_uncategorized: OrphanGroup
}

interface LanguageBackfillBucket {
  count: number
  sample_titles: string[]
}
interface LanguageBackfillReport {
  missing: Record<string, Record<string, LanguageBackfillBucket>>
  outdated: Record<string, Record<string, LanguageBackfillBucket>>
}

interface LanguageSplitCandidate {
  movie_id?: number
  series_id?: number
  name: string
  groups: { languages: string[]; source_count: number }[]
}
interface LanguageSplitReport {
  count: number
  sample: LanguageSplitCandidate[]
}

interface TmdbSuggestion {
  tmdb_id: string
  name: string
  year: number | null
  poster_url: string | null
  overview: string | null
  vote_average: number | null
  season_count: number | null
  episode_count: number | null
  cast: string[]
}

interface MissingArtworkItem {
  id: number
  name: string
  year: number | null
  tmdb_id?: string | null
}

interface DuplicateGroupItem {
  id: number
  name: string
  year: number | null
  tmdb_id: string | null
  poster_url: string | null
  source_count: number
  category_count: number
  provider_names: string[]
  is_adult?: boolean
}

interface DuplicateGroup {
  items: DuplicateGroupItem[]
}

interface XcClient {
  id: number
  label: string
  username: string
  password: string
  enabled: boolean
  ip_allowlist: string | null
  category_allowlist: string | null
  created_at: string
  last_seen_at: string | null
  last_seen_ip: string | null
}

function formatElapsed(startedAt: number): string {
  const secs = Math.max(0, Math.floor(Date.now() / 1000 - startedAt))
  const m = Math.floor(secs / 60)
  const s = secs % 60
  return `${m}:${s.toString().padStart(2, '0')}`
}

function buildStreamUrl(kind: 'movie' | 'series', exportId: number, ext: string, creds?: XcCredentials) {
  if (!creds) return null
  return `${window.location.origin}/${kind}/${creds.username}/${creds.password}/${exportId}.${ext}`
}

// Plays/copies a movie or episode directly by its own id — works even before
// it's placed in any category (placement-based export_stream_id only exists
// once placed; see xc_server.py's /preview/ routes for why).
function buildPreviewUrl(kind: 'movie' | 'series', itemId: number, ext: string, creds?: XcCredentials) {
  if (!creds) return null
  return `${window.location.origin}/preview/${kind}/${creds.username}/${creds.password}/${itemId}.${ext}`
}

// Provider poster_url values are plain http:// (XC providers never serve
// catalog art over https) -- once this app is served over https (a reverse
// proxy or Cloudflare Tunnel, the README's own recommended remote-access
// setup), the browser hard-blocks a http:// <img> on a https:// page as
// mixed content: not a warning, the request never goes out, so posters just
// silently render as nothing. Routing through the backend's image-proxy
// (which fetches server-side, no browser involved) sidesteps that
// entirely. TMDB-sourced posters (already https://) pass through untouched.
function posterSrc(url: string): string {
  if (!url.startsWith('http://')) return url
  const token = localStorage.getItem('vodmanager-session') ?? ''
  return `/api/vod/image-proxy?url=${encodeURIComponent(url)}&token=${encodeURIComponent(token)}`
}

// Centralizes the proxy rewrite above and adds the onError fallback none of
// the raw <img src={poster_url}> call sites had -- a poster that fails
// mid-load (dead link, upstream timeout) previously just showed a broken-
// image icon forever instead of falling back. `fallback` lets each call
// site keep its own existing no-poster art (a Film/Tv/ImageOff icon, or
// nothing at all) rather than forcing one look everywhere.
// With `item`, a failed poster asks the backend once for the TMDB poster (saved
// server-side) before falling back. Titles TMDB had no poster for aren't asked
// again this session.
const posterFallbackMissed = new Set<string>()

function PosterThumb({ url, className, fallback, item }: {
  url: string | null; className: string; fallback?: React.ReactNode
  item?: { kind: 'movie' | 'series'; id: number }
}) {
  const [failed, setFailed] = useState(false)
  const [replacement, setReplacement] = useState<string | null>(null)
  const onError = () => {
    const key = item ? `${item.kind}:${item.id}` : ''
    if (!item || replacement || posterFallbackMissed.has(key)) { setFailed(true); return }
    api.post(`/vod/${item.kind}/${item.id}/poster-fallback/`)
      .then((r) => {
        if (r.data?.poster_url) setReplacement(r.data.poster_url)
        else { posterFallbackMissed.add(key); setFailed(true) }
      })
      .catch(() => { posterFallbackMissed.add(key); setFailed(true) })
  }
  const src = replacement ?? url
  if (src && !failed) {
    return <img src={posterSrc(src)} alt="" className={className} loading="lazy" onError={onError} />
  }
  return <>{fallback !== undefined ? fallback : <div className={`${className} bg-muted`} />}</>
}

// Same buckets as the server's vod_probe.quality_label.
function qualityLabel(w?: number | null, h?: number | null): string | null {
  if (!h) return null
  const width = w ?? 0
  if (width >= 3200 || h >= 2000) return '4K'
  if (width >= 1800 || h >= 1000) return '1080p'
  if (width >= 1200 || h >= 700) return '720p'
  if (width >= 700 || h >= 460) return '480p'
  return `${h}p`
}

type QualitySource = { id: number; file_size_bytes?: number | null; probe_width?: number | null; probe_height?: number | null; probe_codec?: string | null; probed_at?: string | null }
type LanguageProbeSource = { id: number; language?: string | null; language_probe_languages?: string | null; language_probe_status?: string | null; language_probe_confidence?: string | null; language_probe_method?: string | null; language_probed_at?: string | null }

// On-demand resolution + size for ONE source. The server paces every provider (one at a time, spaced out,
// never while a download or viewer holds the connection), so a refusal here just says when to try again.
function QualityCheck({ kind, source, size = 11 }: { kind: 'movie' | 'episode'; source: QualitySource; size?: number }) {
  const [res, setRes] = useState({ width: source.probe_width, height: source.probe_height, codec: source.probe_codec, bytes: source.file_size_bytes, checked: !!source.probed_at, unreadable: false })
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState<string | null>(null)
  const check = (force: boolean) => {
    setBusy(true); setNote(null)
    api.post('/vod/sources/check-quality/', { kind, source_id: source.id, force })
      .then((r) => setRes({ width: r.data.width, height: r.data.height, codec: r.data.codec, bytes: r.data.file_size_bytes, checked: !!r.data.checked, unreadable: !!r.data.unreadable }))
      .catch((e) => setNote(e?.response?.data?.detail ?? e?.message ?? 'Could not check this source.'))
      .finally(() => setBusy(false))
  }
  const label = qualityLabel(res.width, res.height)
  const parts = [label, res.codec ? res.codec.toUpperCase() : null, res.bytes != null ? formatFileSize(res.bytes) : null].filter(Boolean)
  return (
    <span className="flex items-center gap-1.5">
      {note && <span className="text-destructive">{note}</span>}
      {res.checked && <span className="text-foreground" title="Measured from the stream itself">{parts.length ? parts.join(' · ') : 'Checked, no video found'}</span>}
      {res.unreadable && <span title="The provider answered but the start and end of the file had no readable video information">{res.bytes != null ? `${formatFileSize(res.bytes)} · ` : ''}resolution unreadable</span>}
      <button
        title={res.checked ? 'Check this source again' : 'Check resolution and file size (reads a few MB from the provider)'}
        className="hover:text-foreground disabled:opacity-50 flex items-center gap-0.5"
        disabled={busy}
        onClick={() => check(res.checked)}
      >
        {busy ? <Loader2 size={size} className="animate-spin" /> : <Gauge size={size} />}
        {!res.checked && !res.unreadable && <span>Check quality</span>}
      </button>
    </span>
  )
}

function LanguageProbe({ kind, source, size = 11 }: { kind: 'movie' | 'episode'; source: LanguageProbeSource; size?: number }) {
  const [res, setRes] = useState(() => ({
    configured: source.language ?? null,
    observed: (() => { try { return JSON.parse(source.language_probe_languages || '[]') } catch { return [] } })() as string[],
    status: source.language_probe_status ?? null,
    confidence: source.language_probe_confidence ?? null,
    checked: !!source.language_probed_at,
    mismatch: false,
  }))
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState<string | null>(null)
  useEffect(() => {
    setRes({
      configured: source.language ?? null,
      observed: (() => { try { return JSON.parse(source.language_probe_languages || '[]') } catch { return [] } })() as string[],
      status: source.language_probe_status ?? null,
      confidence: source.language_probe_confidence ?? null,
      checked: !!source.language_probed_at,
      mismatch: false,
    })
  }, [source.language, source.language_probe_languages, source.language_probe_status, source.language_probe_confidence, source.language_probed_at])
  const check = (force: boolean) => {
    setBusy(true); setNote(null)
    api.post('/vod/sources/check-language/', { kind, source_id: source.id, force })
      .then((r) => setRes({
        configured: r.data.configured_language ?? null,
        observed: r.data.observed_languages ?? [],
        status: r.data.status ?? null,
        confidence: r.data.confidence ?? null,
        checked: !!r.data.checked,
        mismatch: !!r.data.mismatch,
      }))
      .catch((e) => setNote(e?.response?.data?.detail ?? e?.message ?? 'Could not check language.'))
      .finally(() => setBusy(false))
  }
  const labels = res.observed.map((code) => LANGUAGE_CODE_NAMES[code] ? `${code} (${LANGUAGE_CODE_NAMES[code]})` : code)
  const confirmedLanguage = res.configured || labels[0]
  const hasDetectedAudioLanguage = ['observed', 'auto_approved'].includes(res.status ?? '') && labels.length > 0
  const languageSummary = res.status === 'manual_approved'
    ? confirmedLanguage ? `Language: ${confirmedLanguage} (confirmed)` : 'Audio language: unknown'
    : hasDetectedAudioLanguage ? `Audio: ${labels.join(', ')}` : 'Audio language: unknown'
  return (
    <span className="flex items-center gap-1.5">
      {note && <span className="text-destructive">{note}</span>}
      {res.checked && <span className={res.mismatch ? 'text-amber-500' : 'text-muted-foreground'} title={res.status === 'manual_approved' ? 'Language confirmed by a reviewer and saved for this provider source.' : 'Embedded audio-track tags only; this never changes playback eligibility'}>
        {languageSummary}{res.mismatch ? ' · review' : ''}
      </span>}
      <button
        title={res.checked ? 'Check embedded audio language tags again' : 'Read a small bounded stream header for embedded audio language tags'}
        className="hover:text-foreground disabled:opacity-50 flex items-center gap-0.5"
        disabled={busy}
        onClick={() => check(res.checked)}
      >
        {busy ? <Loader2 size={size} className="animate-spin" /> : <Languages size={size} />}
        {!res.checked && <span>Check language</span>}
      </button>
    </span>
  )
}

type QualityBatch = { id: number; series_id: number; season: number | null; state: 'running' | 'paused' | 'done' | 'cancelled'; message: string; total: number; done: number; failed: number; more_not_queued: number }

// Slow background check of a whole series or one season. The server does one episode at a time with long gaps
// and stops everything at the first sign the provider is unhappy; this only starts it and shows how it is going.
function SeriesQualityBatch({ seriesId, seasons }: { seriesId: number; seasons: number[] }) {
  const qc = useQueryClient()
  const [season, setSeason] = useState('all')
  const q = useQuery<QualityBatch[]>({
    queryKey: ['vod-quality-batch', seriesId],
    queryFn: () => api.get('/vod/sources/check-quality/batch/', { params: { series_id: seriesId } }).then((r) => r.data),
    refetchInterval: (query) => ((query.state.data ?? []).some((b) => b.state === 'running' || b.state === 'paused') ? 3000 : false),
  })
  const batch = (q.data ?? []).slice(-1)[0]
  const active = !!batch && (batch.state === 'running' || batch.state === 'paused')
  const progress = batch ? batch.done + batch.failed : 0
  useEffect(() => { if (progress > 0) qc.invalidateQueries({ queryKey: ['vod-series'] }) }, [progress, batch?.state])  // eslint-disable-line react-hooks/exhaustive-deps
  const refresh = () => qc.invalidateQueries({ queryKey: ['vod-quality-batch', seriesId] })
  const fail = (e: any) => notify(e?.response?.data?.detail ?? e?.message ?? 'Could not start the check.')
  const start = useMutation({
    mutationFn: () => api.post('/vod/sources/check-quality/batch/', { series_id: seriesId, season: season === 'all' ? null : Number(season) }).then((r) => r.data),
    onSuccess: refresh, onError: fail,
  })
  const act = (what: 'cancel' | 'resume') => api.post(`/vod/sources/check-quality/batch/${batch!.id}/${what}/`).then(refresh).catch(fail)
  return (
    <span className="flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
      {!active && (
        <>
          {seasons.length > 1 && (
            <select className={inputCls('w-auto')} value={season} onChange={(e) => setSeason(e.target.value)}>
              <option value="all">All seasons</option>
              {seasons.map((n) => <option key={n} value={n}>Season {n}</option>)}
            </select>
          )}
          <button
            title="Checks resolution and file size one episode at a time in the background, with long pauses so the provider isn't strained"
            className="hover:text-foreground flex items-center gap-1 disabled:opacity-50" disabled={start.isPending} onClick={() => start.mutate()}
          >
            {start.isPending ? <Loader2 size={12} className="animate-spin" /> : <Gauge size={12} />} Check quality
          </button>
        </>
      )}
      {batch && <span className={batch.state === 'paused' ? 'text-amber-500' : undefined}>
        {active ? `Checking ${progress} of ${batch.total}. ` : ''}{batch.message}{batch.more_not_queued > 0 && batch.state === 'done' ? ` ${batch.more_not_queued} more left: run it again.` : ''}
      </span>}
      {batch?.state === 'paused' && <button className="underline hover:text-foreground" onClick={() => act('resume')}>Resume</button>}
      {active && <button className="underline hover:text-foreground" onClick={() => act('cancel')}>Cancel</button>}
    </span>
  )
}

function formatFileSize(n: number): string {
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(0)} KB`
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(0)} MB`
  return `${(n / 1024 ** 3).toFixed(2)} GB`
}

// Poster-less fallback for DVR-recorded content (vod_manager-8fi) -- fresh
// recordings often haven't been through TMDB enrichment yet, so no real
// poster exists. A deterministic gradient (hashed off the row's own id, so
// it's stable across re-renders/re-fetches, not random each time) plus the
// title's first letter, matching the approved redesign mockup's own
// "glyph" placeholder treatment instead of a generic blank box.
const LIBRARY_GLYPH_GRADIENTS = [
  'from-amber-900 to-stone-950', 'from-teal-900 to-emerald-950',
  'from-violet-900 to-indigo-950', 'from-orange-900 to-red-950',
  'from-cyan-900 to-slate-950', 'from-rose-900 to-pink-950',
]
function LibraryGlyph({ seed, name }: { seed: number; name: string }) {
  const gradient = LIBRARY_GLYPH_GRADIENTS[seed % LIBRARY_GLYPH_GRADIENTS.length]
  return (
    <div className={`w-full aspect-[2/3] bg-gradient-to-br ${gradient} flex items-center justify-center`}>
      <span className="text-white/25 text-5xl font-extrabold">{(name || '?').slice(0, 1).toUpperCase()}</span>
    </div>
  )
}

// DVR Library's series card (vod_manager-8fi) -- poster + season-collapsed
// episode modal, matching the approved redesign mockup's own show-detail
// interaction exactly (latest season open by default, a toggle to reveal
// earlier ones). rows is already pre-filtered to this provider's own
// sources by the caller (DVR Library only ever shows what THIS provider
// recorded, same scoping the old flat list had).
function DvrLibrarySeriesCard({ series, rows, providerId, qc, xcCredentials, deleteDvrEpisodeSource }: {
  series: Series
  rows: { episode: Episode; source: EpisodeSource }[]
  providerId: number
  qc: ReturnType<typeof useQueryClient>
  xcCredentials?: XcCredentials
  deleteDvrEpisodeSource: { isPending: boolean; mutate: (v: { episodeId: number; sourceId: number }) => void }
}) {
  const [open, setOpen] = useState(false)
  const [showEarlier, setShowEarlier] = useState(false)
  const [showMissing, setShowMissing] = useState(false)

  const bySeason = new Map<number, { episode: Episode; source: EpisodeSource }[]>()
  for (const row of rows) {
    if (!bySeason.has(row.episode.season_number)) bySeason.set(row.episode.season_number, [])
    bySeason.get(row.episode.season_number)!.push(row)
  }
  const seasons = Array.from(bySeason.entries())
    .map(([season_number, seasonRows]) => ({ season_number, rows: seasonRows.sort((a, b) => a.episode.episode_number - b.episode.episode_number) }))
    .sort((a, b) => b.season_number - a.season_number)
  const [latest, ...earlier] = seasons

  function seasonBlock(block: { season_number: number; rows: { episode: Episode; source: EpisodeSource }[] }, defaultOpen: boolean) {
    return (
      <SeasonBlock key={block.season_number} label={`Season ${block.season_number}`} defaultOpen={defaultOpen}>
        {block.rows.map(({ episode, source }) => {
          const ext = source.container_extension || 'mp4'
          return (
            <div key={`${episode.id}-${source.id}`} className="flex items-center gap-2 text-xs px-1 py-1.5 border-t border-border/60 first:border-t-0">
              <PlayButton
                url={buildPreviewSourceUrl('series', source.id, ext, xcCredentials)}
                transcodedUrl={buildTranscodedPreviewSourceUrl('series', source.id, xcCredentials)}
                hlsUrl={buildHlsPreviewSourceUrl('series', source.id, xcCredentials)}
                title={`${series.name} S${episode.season_number}E${episode.episode_number}`}
              />
              <span className="font-mono text-[10.5px] font-bold text-primary bg-primary/10 rounded px-1.5 py-0.5 shrink-0">E{episode.episode_number}</span>
              <span className="flex-1 truncate">{episode.name}</span>
              <span className="text-muted-foreground text-[10.5px] shrink-0">
                {ext.toUpperCase()}{source.file_size_bytes != null && ` · ${formatFileSize(source.file_size_bytes)}`}
              </span>
              {episode.sources.length > 1 && <Chip>+{episode.sources.length - 1}</Chip>}
              <button
                title="Remove this provider's copy from the pool"
                className="text-muted-foreground hover:text-destructive p-1 shrink-0"
                disabled={deleteDvrEpisodeSource.isPending}
                onClick={() => askConfirm(`Remove "${series.name}" S${episode.season_number}E${episode.episode_number} from the DVR pool? This can't be undone.`, () => deleteDvrEpisodeSource.mutate({ episodeId: episode.id, sourceId: source.id }))}
              >
                <Trash2 size={12} />
              </button>
            </div>
          )
        })}
      </SeasonBlock>
    )
  }

  return (
    <div className="rounded-xl border border-border bg-card overflow-hidden shadow-sm hover:shadow-lg hover:-translate-y-0.5 hover:border-primary/40 transition-all relative">
      <button className="block w-full text-left relative" onClick={() => setOpen(true)}>
        <PosterThumb url={series.poster_url} item={{ kind: 'series', id: series.id }} className="w-full aspect-[2/3] object-cover" fallback={<LibraryGlyph seed={series.id} name={series.name} />} />
        <div className="absolute inset-x-0 bottom-0 h-2/3 bg-gradient-to-t from-black/85 via-black/35 to-transparent pointer-events-none" />
        <div className="absolute inset-x-0 bottom-0 p-2.5 text-white">
          <p className="font-bold text-[13px] leading-tight line-clamp-2 drop-shadow">{series.name}</p>
          <p className="text-[11px] text-white/70 mt-0.5">{seasons.length} season{seasons.length === 1 ? '' : 's'}</p>
        </div>
      </button>
      <div className="px-2.5 py-1.5 text-[10.5px] text-muted-foreground border-t border-border/60">
        {rows.length} episode{rows.length === 1 ? '' : 's'} from this provider
      </div>
      {open && (
        <Modal onClose={() => setOpen(false)} maxWidth="max-w-lg">
          <div className="relative px-4 py-3.5 border-b border-border bg-gradient-to-br from-brand2/25 via-card to-card overflow-hidden">
            <div aria-hidden className="absolute -right-3 -bottom-6 text-[90px] font-extrabold opacity-[0.08] leading-none select-none">
              {series.name.slice(0, 1).toUpperCase()}
            </div>
            <span className="relative text-sm font-bold truncate pr-6 block">{series.name}</span>
            <span className="relative text-[11px] text-muted-foreground mt-0.5 block">
              {seasons.length} season{seasons.length === 1 ? '' : 's'} · {rows.length} episode{rows.length === 1 ? '' : 's'}
            </span>
          </div>
          <div className="p-4 text-xs space-y-2 overflow-y-auto">
            {latest && seasonBlock(latest, true)}
            {earlier.length > 0 && (
              <>
                <label className="flex items-center justify-between gap-2 text-xs py-1.5 border-t border-border/60 mt-1 cursor-pointer select-none">
                  <span className="text-muted-foreground">
                    {earlier.length} earlier season{earlier.length === 1 ? '' : 's'} ({earlier.reduce((n, s) => n + s.rows.length, 0)} episodes) hidden
                  </span>
                  <input type="checkbox" checked={showEarlier} onChange={(e) => setShowEarlier(e.target.checked)} />
                </label>
                {showEarlier && earlier.map((block) => seasonBlock(block, false))}
              </>
            )}
            {series.tmdb_id && (
              <button
                className="text-[10px] text-muted-foreground hover:text-foreground flex items-center gap-1 pt-2"
                onClick={() => setShowMissing((v) => !v)}
              >
                {showMissing ? <ChevronUp size={11} /> : <ChevronDown size={11} />}
                Missing episodes
              </button>
            )}
            {showMissing && <MissingEpisodesPanel series={series} providerId={providerId} qc={qc} />}
          </div>
        </Modal>
      )}
    </div>
  )
}

// Collapsible season group (vod_manager-8fi), matching the approved
// redesign mockup's season-block chevron treatment.
function SeasonBlock({ label, defaultOpen, children }: { label: string; defaultOpen: boolean; children: React.ReactNode }) {
  const [open, setOpen] = useState(defaultOpen)
  return (
    <div className="border border-border/60 rounded-lg overflow-hidden">
      <button
        className="w-full flex items-center justify-between gap-2 px-2.5 py-1.5 bg-secondary/50 hover:bg-secondary text-xs font-bold text-left"
        onClick={() => setOpen((v) => !v)}
      >
        <span className="flex items-center gap-1.5">
          <ChevronRight size={12} className={`text-muted-foreground transition-transform ${open ? 'rotate-90' : ''}`} />
          {label}
        </span>
      </button>
      {open && <div className="px-2">{children}</div>}
    </div>
  )
}

// Forces one specific provider's copy — belongs on each Sources row (testing
// a particular provider's file), not on a category placement, which plays
// identically regardless of which category you look at it from.
function buildPreviewSourceUrl(kind: 'movie' | 'series', sourceId: number, ext: string, creds?: XcCredentials) {
  if (!creds) return null
  const path = kind === 'movie' ? 'movie-source' : 'series-source'
  return `${window.location.origin}/preview/${path}/${creds.username}/${creds.password}/${sourceId}.${ext}`
}

// Re-encodes to browser-compatible H.264/AAC on the fly — fallback for when
// the direct preview above fails on a codec the browser can't decode. No
// mid-stream seeking (single forward-only ffmpeg pipe, not HLS — see
// _transcode_vod_stream) — startSecs instead starts a fresh stream partway
// into the file (ffmpeg -ss before -i, a fast input-side seek), so jumping
// past an intro to verify a title doesn't mean watching the whole thing.
function buildTranscodedPreviewSourceUrl(kind: 'movie' | 'series', sourceId: number, creds?: XcCredentials, startSecs = 0) {
  if (!creds) return null
  const path = kind === 'movie' ? 'movie-source-transcoded' : 'series-source-transcoded'
  const url = `${window.location.origin}/preview/${path}/${creds.username}/${creds.password}/${sourceId}.mp4`
  return startSecs > 0 ? `${url}?start=${startSecs}` : url
}

// Same re-encode as above, but as a real HLS playlist (see xc_server.py's
// _serve_hls_playlist) instead of a single forward-only pipe -- gives the
// in-app player genuine seek support (backward across everything encoded so
// far; forward past the live edge is naturally blocked, same as any
// in-progress live/event HLS playlist). Slower to start than the plain
// transcode above (ffmpeg has to produce a first segment before anything
// plays), so this is offered as a separate choice, not a replacement.
function buildHlsPreviewSourceUrl(kind: 'movie' | 'series', sourceId: number, creds?: XcCredentials) {
  if (!creds) return null
  const path = kind === 'movie' ? 'movie-source-hls' : 'series-source-hls'
  return `${window.location.origin}/preview/${path}/${creds.username}/${creds.password}/${sourceId}/index.m3u8`
}

// "This isn't actually what its label says" -- reusable at all 5 flaggable
// granularities (movie, series, episode, movie_source, episode_source).
// Each caller owns its own mutation/cache-invalidation (the right query key
// differs by context), this just manages the inline reason-input UI. A
// styled inline input, not window.prompt(), per real UX feedback: a native
// prompt() is jarring next to every other inline input in this UI, and
// can't be dismissed programmatically by browser-automation testing.
function FlagMismatchControl({ isFlagged, reason, onFlag, onResolve, pending }: {
  isFlagged: boolean
  reason?: string | null
  onFlag: (reason: string) => void
  onResolve: () => void
  pending?: boolean
}) {
  const [open, setOpen] = useState(false)
  const [draft, setDraft] = useState('')
  if (isFlagged) {
    return (
      <button
        title={reason ? `Flagged: ${reason} — click to resolve` : 'Flagged as wrong content — click to resolve'}
        className="text-warning hover:text-foreground disabled:opacity-50"
        disabled={pending}
        onClick={onResolve}
      >
        <Flag size={11} fill="currentColor" />
      </button>
    )
  }
  if (open) {
    return (
      <span className="flex items-center gap-1">
        <input
          autoFocus
          className={inputCls('h-6 w-36 text-[11px]')}
          placeholder="Why is this wrong?"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && draft.trim()) { onFlag(draft.trim()); setOpen(false); setDraft('') }
            if (e.key === 'Escape') setOpen(false)
          }}
        />
        <Button size="sm" className="h-6 text-[10px] px-1.5" disabled={!draft.trim() || pending} onClick={() => { onFlag(draft.trim()); setOpen(false); setDraft('') }}>
          Flag
        </Button>
        <button className="text-muted-foreground hover:text-foreground text-[10px]" onClick={() => setOpen(false)}>Cancel</button>
      </span>
    )
  }
  return (
    <button title="Flag this as wrong content (not actually what its title/label says)" className="text-muted-foreground hover:text-warning" onClick={() => setOpen(true)}>
      <Flag size={11} />
    </button>
  )
}

// navigator.clipboard only exists on https:// pages and localhost, so over a
// plain http://192.168.x.x LAN address it is undefined and copying silently
// did nothing. Fall back to a hidden textarea + execCommand, which still works
// on insecure origins.
async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch { /* fall through to the textarea fallback */ }
  const ta = document.createElement('textarea')
  ta.value = text
  ta.setAttribute('readonly', '')
  ta.style.position = 'fixed'
  ta.style.opacity = '0'
  document.body.appendChild(ta)
  ta.select()
  try {
    return document.execCommand('copy')
  } catch {
    return false
  } finally {
    document.body.removeChild(ta)
  }
}

function CopyUrlButton({ url }: { url: string | null }) {
  const [state, setState] = useState<'idle' | 'copied' | 'failed'>('idle')
  if (!url) return null
  // If the browser refuses every copy method, show the text selected so it can be copied by hand.
  if (state === 'failed') {
    return (
      <input
        autoFocus
        readOnly
        value={url}
        title="Copy blocked by the browser. Press Ctrl+C to copy this."
        className="h-5 w-48 rounded border border-warning bg-background px-1 text-[10px]"
        onFocus={(e) => e.currentTarget.select()}
        onBlur={() => setState('idle')}
        onKeyDown={(e) => { if (e.key === 'Escape') setState('idle') }}
      />
    )
  }
  return (
    <button
      title="Copy playable stream URL"
      className="hover:text-foreground"
      onClick={async () => {
        const ok = await copyText(url)
        setState(ok ? 'copied' : 'failed')
        if (ok) setTimeout(() => setState('idle'), 1500)
      }}
    >
      {state === 'copied' ? <CheckCircle2 size={12} /> : <Copy size={12} />}
    </button>
  )
}

function PlayButton({ url, transcodedUrl, hlsUrl, title }: { url: string | null; transcodedUrl?: string | null; hlsUrl?: string | null; title: string }) {
  const [open, setOpen] = useState(false)
  if (!url) return null
  return (
    <>
      <button title="Play" className="hover:text-foreground" onClick={() => setOpen(true)}>
        <Play size={12} />
      </button>
      {open && <VodPlayer url={url} transcodedUrl={transcodedUrl} hlsUrl={hlsUrl} title={title} onClose={() => setOpen(false)} />}
    </>
  )
}

// Sonarr/Radarr-style gap view for one series -- every canonical (TMDB)
// episode not yet in the pool, with a "Find" action that runs the backend
// cascade the user specced 2026-07-27: pool backfill first (silent,
// instant), else EPG candidates to pick from (nothing auto-scheduled --
// picking a channel is a real decision, same reasoning as the Scheduled
// Recordings picker), else a flagged-for-review message.
function MissingEpisodesPanel({ series, providerId, qc }: {
  series: Series
  providerId: number
  qc: ReturnType<typeof useQueryClient>
}) {
  const missingQuery = useQuery<MissingEpisode[]>({
    queryKey: ['vod-missing-episodes', series.id],
    queryFn: () => api.get(`/vod/series/${series.id}/missing-episodes/`).then((r) => r.data),
  })
  const [resolving, setResolving] = useState<string | null>(null)
  const [resolveResult, setResolveResult] = useState<Record<string, { resolved: boolean; mode: string | null; candidates: EpgSearchProgram[]; message: string | null }>>({})

  async function findEpisode(ep: MissingEpisode) {
    const key = `${ep.season_number}-${ep.episode_number}`
    setResolving(key)
    try {
      const res = await api.post(`/vod/series/${series.id}/missing-episodes/resolve/`, {
        provider_id: providerId, season_number: ep.season_number, episode_number: ep.episode_number, episode_name: ep.name,
      })
      setResolveResult((prev) => ({ ...prev, [key]: res.data }))
      if (res.data.resolved) {
        qc.invalidateQueries({ queryKey: ['vod-missing-episodes', series.id] })
        qc.invalidateQueries({ queryKey: ['vod-dvr-library-series', providerId] })
        qc.invalidateQueries({ queryKey: ['vod-series'] })
      }
    } catch (e: any) {
      setResolveResult((prev) => ({ ...prev, [key]: { resolved: false, mode: null, candidates: [], message: e?.response?.data?.detail ?? e.message ?? 'Failed.' } }))
    } finally {
      setResolving(null)
    }
  }

  async function scheduleCandidate(ep: MissingEpisode, program: EpgSearchProgram, channelId: number | undefined) {
    if (!channelId) return
    const key = `${ep.season_number}-${ep.episode_number}`
    setResolving(key)
    try {
      await api.post(`/vod/series/${series.id}/missing-episodes/schedule/`, { provider_id: providerId, channel_id: channelId, program })
      setResolveResult((prev) => { const next = { ...prev }; delete next[key]; return next })
      qc.invalidateQueries({ queryKey: ['vod-missing-episodes', series.id] })
      qc.invalidateQueries({ queryKey: ['vod-dvr-upcoming', providerId] })
    } catch (e: any) {
      notify(e?.response?.data?.detail ?? e.message ?? 'Failed to schedule.')
    } finally {
      setResolving(null)
    }
  }

  if (missingQuery.isLoading) return <p className="text-[11px] text-muted-foreground px-1">Loading canonical episode list…</p>
  if (missingQuery.isError) return <p className="text-[11px] text-destructive px-1">{(missingQuery.error as any)?.response?.data?.detail ?? 'Failed to load TMDB episode list.'}</p>
  const missing = (missingQuery.data ?? []).filter((e) => !e.in_pool)
  if (!missing.length) return <p className="text-[11px] text-muted-foreground px-1">No gaps — every canonical episode is already in the pool.</p>

  const bySeason = new Map<number, MissingEpisode[]>()
  for (const ep of missing) {
    if (!bySeason.has(ep.season_number)) bySeason.set(ep.season_number, [])
    bySeason.get(ep.season_number)!.push(ep)
  }

  return (
    <div className="space-y-3">
      {[...bySeason.entries()].sort((a, b) => a[0] - b[0]).map(([season, eps]) => (
        <div key={season}>
          <div className="flex items-center gap-2 mb-1.5">
            <span className="text-[11px] font-bold uppercase tracking-wide text-muted-foreground">Season {season}</span>
            <span className="h-px flex-1 bg-border" />
          </div>
          <div className="space-y-1.5">
            {eps.sort((a, b) => a.episode_number - b.episode_number).map((ep) => {
              const key = `${ep.season_number}-${ep.episode_number}`
              const result = resolveResult[key]
              const busy = resolving === key
              return (
                <div key={key} className="rounded-lg border border-border bg-card px-3 py-2 text-xs shadow-sm">
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-muted-foreground shrink-0 w-9 tabular-nums">E{ep.episode_number}</span>
                    <span className="flex-1 truncate">
                      <span className="font-semibold">{ep.name || 'Untitled'}</span>
                      {ep.air_date && <span className="text-muted-foreground"> ({ep.air_date})</span>}
                    </span>
                    {ep.flagged_unresolved && <StatusPill tone="warning" label="flagged" />}
                    <button
                      className="rounded-md border border-border bg-background px-2 py-1 text-[11px] font-semibold text-muted-foreground hover:text-foreground hover:border-primary/40 flex items-center gap-1 shrink-0 disabled:opacity-50"
                      disabled={busy}
                      onClick={() => findEpisode(ep)}
                    >
                      {busy ? <Loader2 size={11} className="animate-spin" /> : <Search size={11} />} Find
                    </button>
                  </div>
                  {result?.resolved && (
                    <div className="mt-2 pt-2 border-t border-border">
                      <StatusPill
                        tone="success"
                        label={
                          result.mode === 'recorded'
                            ? "Found on this show's usual channel and recorded -- no manual pick needed."
                            : result.mode === 'already_scheduled'
                              ? 'Already has a real recording scheduled for this exact airing.'
                              : `Backfilled (${result.mode}) from the pool instead of recording.`
                        }
                      />
                    </div>
                  )}
                  {result && !result.resolved && result.candidates.length > 0 && (
                    <div className="mt-2 pt-2 border-t border-border space-y-1">
                      <p className="text-muted-foreground text-[11px]">{result.message || 'Not in the pool -- pick a channel/airing to record:'}</p>
                      {result.candidates.slice(0, 8).map((c, i) => (
                        <button
                          key={i}
                          className="flex items-center gap-1.5 w-full text-left rounded-md border border-border bg-background hover:border-primary/40 hover:bg-accent px-2 py-1 disabled:opacity-50"
                          disabled={busy || !c.channels?.[0]?.id}
                          onClick={() => scheduleCandidate(ep, c, c.channels?.[0]?.id)}
                        >
                          <span className="flex-1 truncate">{c.channels?.[0]?.name ?? c.tvg_id} — {c.title}{c.sub_title ? `: ${c.sub_title}` : ''}</span>
                          <span className="text-muted-foreground shrink-0">{c.start_time ? new Date(c.start_time).toLocaleString(undefined, { dateStyle: 'short', timeStyle: 'short' }) : ''}</span>
                        </button>
                      ))}
                    </div>
                  )}
                  {result && !result.resolved && result.candidates.length === 0 && result.message && (
                    <div className="mt-2 pt-2 border-t border-border">
                      <StatusPill tone="warning" label={result.message} />
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        </div>
      ))}
    </div>
  )
}

// Dedicated cross-rule Missing Episodes page -- covers every show with an
// active Recording Rule, not just ones this specific provider has already
// recorded an episode for (the old per-series toggle buried inside DVR
// Library only ever showed up for already-partially-recorded shows, real
// gap found live-testing 2026-07-27). Resolves each rule's own title to a
// pool series via the existing search endpoint (no new backend route
// needed), then reuses MissingEpisodesPanel unchanged -- same Find
// cascade, just surfaced somewhere any show with a rule can be found,
// recorded or not.
function RuleMissingBlock({ rule, providerId, qc }: {
  rule: RecordingProfile
  providerId: number
  qc: ReturnType<typeof useQueryClient>
}) {
  const [expanded, setExpanded] = useState(false)
  const seriesQuery = useQuery<{ items: Series[]; total: number }>({
    queryKey: ['vod-series-search-for-rule', rule.title],
    // limit=50, not a small number -- a common title (e.g. "This Is Us")
    // can have several regional/localized prefixed variants ("AR| This Is
    // Us") sorted ahead of the real exact-name match, confirmed live
    // 2026-07-27 that limit=5 missed it entirely even though the pool had
    // it. Cheap either way -- this is a handful of rules, not the whole
    // library.
    queryFn: () => api.get('/vod/series/', { params: { search: rule.title, limit: 50 } }).then((r) => r.data),
  })
  const matched = seriesQuery.data?.items.find((s) => s.name.trim().toLowerCase() === rule.title.trim().toLowerCase())
  // Same query key MissingEpisodesPanel itself uses -- react-query dedupes
  // this into one request and shares the cache, so expanding is instant
  // and the collapsed header's count never costs a second fetch.
  const missingQuery = useQuery<MissingEpisode[]>({
    queryKey: ['vod-missing-episodes', matched?.id],
    queryFn: () => api.get(`/vod/series/${matched!.id}/missing-episodes/`).then((r) => r.data),
    enabled: !!matched?.tmdb_id,
  })
  const gapCount = missingQuery.data?.filter((e) => !e.in_pool).length

  if (seriesQuery.isLoading) {
    return <div className="rounded-lg border border-border bg-card px-3 py-2.5 shadow-sm text-xs text-muted-foreground">Looking up "{rule.title}"…</div>
  }
  if (!matched) {
    return (
      <div className="rounded-lg border border-border bg-card px-3 py-2.5 shadow-sm">
        <div className="text-[13px] font-semibold">{rule.title}</div>
        <div className="text-[11px] text-muted-foreground mt-0.5">Not in the pool yet -- nothing to diff against until at least one episode has been recorded or backfilled.</div>
      </div>
    )
  }
  if (!matched.tmdb_id) {
    return (
      <div className="rounded-lg border border-border bg-card px-3 py-2.5 shadow-sm">
        <div className="text-[13px] font-semibold">{matched.name}</div>
        <div className="text-[11px] text-muted-foreground mt-0.5">No TMDB match yet -- nothing canonical to diff against.</div>
      </div>
    )
  }
  return (
    <div className="rounded-lg border border-border bg-card shadow-sm overflow-hidden">
      <button
        className="w-full flex items-center gap-2 px-3 py-2.5 text-left hover:bg-accent/50"
        onClick={() => setExpanded((v) => !v)}
      >
        {expanded ? <ChevronUp size={14} className="text-muted-foreground shrink-0" /> : <ChevronDown size={14} className="text-muted-foreground shrink-0" />}
        <span className="text-[13px] font-semibold flex-1 truncate">{matched.name}</span>
        {missingQuery.isLoading ? (
          <span className="text-[11px] text-muted-foreground">checking…</span>
        ) : gapCount === 0 ? (
          <StatusPill tone="success" label="no gaps" />
        ) : gapCount != null ? (
          <StatusPill tone="warning" label={`${gapCount} missing`} />
        ) : null}
      </button>
      {expanded && (
        <div className="px-3 pb-3 pt-1 border-t border-border">
          <MissingEpisodesPanel series={matched} providerId={providerId} qc={qc} />
        </div>
      )}
    </div>
  )
}

// Merges/overwrites a ?start=<secs> query param — used to restart the
// transcoded stream partway into the file (see buildTranscodedPreviewSourceUrl).
function withStartParam(url: string, startSecs: number): string {
  const u = new URL(url)
  if (startSecs > 0) u.searchParams.set('start', String(startSecs))
  else u.searchParams.delete('start')
  return u.toString()
}

const JUMP_MARKS_SECS = [0, 120, 300, 600, 1200]

function VodPlayer({ url, transcodedUrl, hlsUrl, title, onClose }: {
  url: string; transcodedUrl?: string | null; hlsUrl?: string | null; title: string; onClose: () => void
}) {
  const videoRef = useRef<HTMLVideoElement>(null)
  const hlsRef = useRef<Hls | null>(null)
  const [status, setStatus] = useState<'loading' | 'playing' | 'error'>('loading')
  const [error, setError] = useState<string | null>(null)
  const [mode, setMode] = useState<'direct' | 'transcode' | 'hls'>('direct')
  const [jumpSecs, setJumpSecs] = useState(0)
  const activeUrl = mode === 'transcode' && transcodedUrl
    ? (jumpSecs > 0 ? withStartParam(transcodedUrl, jumpSecs) : transcodedUrl)
    : mode === 'hls' && hlsUrl
      ? hlsUrl
      : url

  function jumpTo(secs: number) {
    setJumpSecs(secs)
    setStatus('loading')
    setError(null)
  }

  // hls.js attaches to the <video> element itself rather than a plain `src`
  // (only Safari plays .m3u8 natively) — wire/tear down manually instead of
  // the plain src= attribute the direct/transcode modes use below.
  useEffect(() => {
    const video = videoRef.current
    if (!video || mode !== 'hls' || !hlsUrl) return
    if (Hls.isSupported()) {
      const hls = new Hls({ liveSyncDurationCount: 6 })
      hlsRef.current = hls
      hls.on(Hls.Events.ERROR, (_evt, data) => {
        if (data.fatal) {
          setStatus('error')
          setError('HLS playback failed — the transcode may have failed to start or the source is unreachable.')
        }
      })
      hls.loadSource(hlsUrl)
      hls.attachMedia(video)
      return () => { hls.destroy(); hlsRef.current = null }
    } else if (video.canPlayType('application/vnd.apple.mpegurl')) {
      video.src = hlsUrl  // Safari: native HLS, no hls.js needed
    } else {
      setStatus('error')
      setError('This browser has no HLS support.')
    }
  }, [mode, hlsUrl])

  return createPortal(
    <div className="fixed inset-0 z-[200] flex items-center justify-center bg-black/80" onClick={onClose}>
      <div
        className="relative bg-card border border-border rounded-xl overflow-hidden w-full max-w-3xl mx-4 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between px-4 py-2.5 border-b border-border">
          <div className="flex items-center gap-2 min-w-0">
            <Play size={13} className="text-primary shrink-0" />
            <span className="text-sm font-medium truncate">
              {title}{mode === 'transcode' && ' (transcoded)'}{mode === 'hls' && ' (HLS, seekable)'}
            </span>
          </div>
          <button className="text-muted-foreground hover:text-foreground transition-colors p-1 rounded hover:bg-accent shrink-0 ml-2" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        {status === 'error' && error && (
          <div className="px-6 py-10 space-y-2 text-center">
            <div className="flex items-center justify-center gap-2 text-sm text-destructive">
              <AlertCircle size={14} className="shrink-0" />
              <span>{error}</span>
            </div>
            {mode === 'direct' && (transcodedUrl || hlsUrl) ? (
              <>
                <p className="text-xs text-muted-foreground">
                  This is usually a codec this browser can't decode natively (e.g. AVI, DTS/AC-3 audio) — the file
                  itself relayed fine. Try a transcoded copy instead, or use Copy URL with an external player.
                </p>
                <div className="flex items-center justify-center gap-2">
                  {transcodedUrl && (
                    <Button size="sm" variant="outline" onClick={() => { setMode('transcode'); setStatus('loading'); setError(null) }}>
                      Try transcoded playback
                    </Button>
                  )}
                  {hlsUrl && (
                    <Button size="sm" variant="outline" onClick={() => { setMode('hls'); setStatus('loading'); setError(null) }}>
                      Try HLS (seekable, slower start)
                    </Button>
                  )}
                </div>
              </>
            ) : (
              <p className="text-xs text-muted-foreground">
                The source provider may be down — failover already tried every active source for this item.
              </p>
            )}
          </div>
        )}

        {mode === 'hls' ? (
          <video
            ref={videoRef}
            controls
            autoPlay
            className={status === 'error' ? 'hidden' : 'w-full max-h-[70vh] bg-black'}
            onCanPlay={() => setStatus('playing')}
          />
        ) : (
          <video
            ref={videoRef}
            src={activeUrl}
            controls
            autoPlay
            className={status === 'error' ? 'hidden' : 'w-full max-h-[70vh] bg-black'}
            onCanPlay={() => setStatus('playing')}
            onError={() => { setStatus('error'); setError('Playback failed — the file may be unreachable or use a codec this browser can\'t play.') }}
          />
        )}
        {status === 'loading' && (
          <div className="absolute inset-0 top-[41px] flex items-center justify-center gap-2 text-sm text-muted-foreground pointer-events-none">
            <Loader2 size={14} className="animate-spin" /> Loading{mode === 'hls' && ' (starting transcode, first segment takes a few seconds)'}…
          </div>
        )}

        {mode === 'transcode' && status !== 'error' && (
          <div className="flex items-center gap-1.5 px-4 py-2 border-t border-border text-xs">
            <span className="text-muted-foreground">Jump to (no mid-stream scrubbing — starts a fresh stream):</span>
            {JUMP_MARKS_SECS.map((secs) => (
              <Button
                key={secs}
                size="sm"
                variant={jumpSecs === secs ? 'default' : 'outline'}
                onClick={() => jumpTo(secs)}
              >
                {secs === 0 ? 'Start' : `${Math.floor(secs / 60)}m`}
              </Button>
            ))}
          </div>
        )}
      </div>
    </div>,
    document.body,
  )
}

// Small reusable overlay wrapper -- createPortal + backdrop + centered card +
// corner close button, extracted from VodPlayer's inline pattern above so the
// per-content-type Categories/Needs Review modals (and grid-mode item detail)
// don't each duplicate that boilerplate. Purely a shell -- callers supply
// their own header/body content as children, including any title bar.
function Modal({ onClose, children, maxWidth = 'max-w-lg' }: { onClose: () => void; children: React.ReactNode; maxWidth?: string }) {
  return createPortal(
    <div className="fixed inset-0 z-[200] flex items-center justify-center bg-black/80 p-4" onClick={onClose}>
      <div
        className={`relative bg-card border border-border rounded-xl overflow-hidden w-full ${maxWidth} shadow-2xl max-h-[85vh] flex flex-col`}
        onClick={(e) => e.stopPropagation()}
      >
        <button
          className="absolute top-2 right-2 text-muted-foreground hover:text-foreground transition-colors p-1 rounded hover:bg-accent z-10"
          onClick={onClose}
        >
          <X size={16} />
        </button>
        {children}
      </div>
    </div>,
    document.body,
  )
}

function RuleRowFields({ row, onChange, onRemove }: { row: RuleRow; onChange: (r: RuleRow) => void; onRemove?: () => void }) {
  const set = (patch: Partial<RuleRow>) => onChange({ ...row, ...patch })
  const many = rowValues(row).length > 1
  return (
    <div className="flex items-center gap-1.5 text-muted-foreground flex-wrap">
      <select className={inputCls()} value={row.field} onChange={(e) => set({ field: e.target.value as RuleRow['field'], value: '' })}>
        {RULE_FIELDS.map((f) => <option key={f} value={f}>{f}</option>)}
      </select>
      <select className={inputCls()} value={row.op} onChange={(e) => set({ op: e.target.value as RuleRow['op'] })}>
        {RULE_OPS.map((op) => <option key={op} value={op}>{op}</option>)}
      </select>
      {row.field === 'is_adult' ? (
        <select className={inputCls()} value={row.value} onChange={(e) => set({ value: e.target.value })}>
          <option value="">value…</option>
          <option value="1">Yes (adult)</option>
          <option value="0">No</option>
        </select>
      ) : row.field === 'content_rating' ? (
        <select className={inputCls()} value={row.value} onChange={(e) => set({ value: e.target.value })}>
          <option value="">value…</option>
          <optgroup label="Movies (MPAA)">
            {['G', 'PG', 'PG-13', 'R', 'NC-17'].map((v) => <option key={v} value={v}>{v}</option>)}
          </optgroup>
          <optgroup label="TV">
            {['TV-Y', 'TV-Y7', 'TV-G', 'TV-PG', 'TV-14', 'TV-MA'].map((v) => <option key={v} value={v}>{v}</option>)}
          </optgroup>
        </select>
      ) : (
        <input className={inputCls('w-64')} placeholder={ruleAllowsMany(row) ? 'value, or several: a, b, c' : 'value'} title="Separate several values with commas, for example Action, Comedy" value={row.value} onChange={(e) => set({ value: e.target.value })} />
      )}
      {many && (
        <select className={inputCls()} title="Any of: a title needs just one of the values. All of: it needs every one." value={row.match} onChange={(e) => set({ match: e.target.value as RuleRow['match'] })}>
          <option value="any">matches any of these</option>
          <option value="all">matches all of these</option>
        </select>
      )}
      {onRemove && (
        <button type="button" title="Remove this condition" className="text-muted-foreground hover:text-destructive" onClick={onRemove}><X size={12} /></button>
      )}
    </div>
  )
}

function RuleFields({ form, onChange }: { form: RuleForm; onChange: (f: RuleForm) => void }) {
  const setRow = (i: number, r: RuleRow) => onChange({ ...form, rows: form.rows.map((x, j) => (j === i ? r : x)) })
  return (
    <div className="space-y-1.5">
      <p className="text-muted-foreground">Rule:</p>
      {form.rows.map((r, i) => (
        <div key={i} className="space-y-1.5">
          {i > 0 && <p className="text-muted-foreground text-[11px] uppercase tracking-wide">{form.match === 'all' ? 'and' : 'or'}</p>}
          <RuleRowFields row={r} onChange={(x) => setRow(i, x)} onRemove={form.rows.length > 1 ? () => onChange({ ...form, rows: form.rows.filter((_, j) => j !== i) }) : undefined} />
        </div>
      ))}
      <div className="flex items-center gap-1.5 text-muted-foreground flex-wrap">
        <button type="button" className="inline-flex items-center gap-1 hover:text-foreground" onClick={() => onChange({ ...form, rows: [...form.rows, newRuleRow()] })}>
          <Plus size={12} /> Add condition
        </button>
        {form.rows.length > 1 && (
          <select className={inputCls()} title="Whether a title must meet every condition, or just one" value={form.match} onChange={(e) => onChange({ ...form, match: e.target.value as RuleForm['match'] })}>
            <option value="all">must meet all conditions</option>
            <option value="any">may meet any condition</option>
          </select>
        )}
      </div>
    </div>
  )
}

interface Category {
  id: number
  name: string
  content_type: 'movie' | 'series'
  is_smart: number
  rule_json: string | null
  sync_source: string | null
  sync_sources: string | null
  sync_mode: 'add_only' | 'mirror'
  sort_order: number
  ai_description: string | null
  is_active: number
  schedule_start_mmdd: string | null
  schedule_end_mmdd: string | null
  schedule_interval_seconds: number | null
  use_ai_evaluation: number
  item_count?: number
}

const PROVIDER_TYPE_LABELS: Record<'xc' | 'plex' | 'emby' | 'jellyfin' | 'library' | 'dispatcharr_dvr', string> = {
  xc: 'Xtream-Codes', plex: 'Plex', emby: 'Emby', jellyfin: 'Jellyfin', library: 'Folder (local/SMB/NFS)', dispatcharr_dvr: 'Dispatcharr DVR',
}

// Best-effort friendly names for provider name-prefix codes (e.g. "AR|",
// "EN|"). These are arbitrary provider-chosen tags, not a real standard --
// mostly ISO 639-1 language codes, but IPTV providers also commonly use
// country-style or regional codes (BR, EXYU, ALB, MULTI-LANG...) that have
// no ISO equivalent. Unknown codes just show their raw form, never hidden.
const LANGUAGE_CODE_NAMES: Record<string, string> = {
  EN: 'English', AR: 'Arabic', FR: 'French', ES: 'Spanish', DE: 'German',
  IT: 'Italian', PT: 'Portuguese', BR: 'Brazilian Portuguese', RU: 'Russian',
  TR: 'Turkish', PL: 'Polish', NL: 'Dutch', GR: 'Greek', HU: 'Hungarian',
  BG: 'Bulgarian', RO: 'Romanian', SE: 'Swedish', NO: 'Norwegian', DK: 'Danish',
  FI: 'Finnish', CZ: 'Czech', SK: 'Slovak', HR: 'Croatian', SR: 'Serbian',
  SL: 'Slovenian', UA: 'Ukrainian', IN: 'Hindi/Indian', HI: 'Hindi',
  ZH: 'Chinese', CN: 'Chinese', JA: 'Japanese', JP: 'Japanese', KO: 'Korean',
  KR: 'Korean', TH: 'Thai', VI: 'Vietnamese', ID: 'Indonesian', MY: 'Malay',
  HE: 'Hebrew', FA: 'Persian/Farsi', UR: 'Urdu', BN: 'Bengali', TA: 'Tamil',
  TE: 'Telugu', PK: 'Pakistani', AF: 'Afrikaans', SW: 'Swahili',
  ALB: 'Albanian', EXYU: 'Ex-Yugoslavia (regional)', LT: 'Lithuanian',
  LV: 'Latvian', EE: 'Estonian', GE: 'Georgian', AM: 'Armenian',
  AZ: 'Azerbaijani', KZ: 'Kazakh', 'MULTI-LANG': 'Multi-language/Undetermined',
  MULTI: 'Multi-language/Undetermined', SC: 'Subtitled/Sub-Content',
  IR: 'Iranian', KU: 'Kurdish', PH: 'Filipino', AL: 'Albanian',
  SOM: 'Somali', MT: 'Maltese', MA: 'Moroccan', IL: 'Israeli', GB: 'British English',
  CHI: 'Chinese', LAT: 'Latin America (regional)',
  // CH, BL, NF, INI, JK, ENN, UXYU, ENYU intentionally left unlabeled --
  // no confident real-world meaning (could be Chinese/Swiss/something
  // else entirely for CH, and the rest look like provider-specific
  // shorthand with no reliable interpretation). A wrong guess here is
  // worse than just showing the raw code.
}
const PRIMARY_LANGUAGE_OPTIONS: Array<[string, string]> = [
  ['AA', 'Afar'], ['AB', 'Abkhazian'], ['AE', 'Avestan'], ['AF', 'Afrikaans'], ['AK', 'Akan'],
  ['AM', 'Amharic'], ['AN', 'Aragonese'], ['AR', 'Arabic'], ['AS', 'Assamese'], ['AV', 'Avaric'],
  ['AY', 'Aymara'], ['AZ', 'Azerbaijani'], ['BA', 'Bashkir'], ['BE', 'Belarusian'], ['BG', 'Bulgarian'],
  ['BH', 'Bihari'], ['BI', 'Bislama'], ['BM', 'Bambara'], ['BN', 'Bengali'], ['BO', 'Tibetan'],
  ['BR', 'Breton'], ['BS', 'Bosnian'], ['CA', 'Catalan'], ['CE', 'Chechen'], ['CH', 'Chamorro'],
  ['CO', 'Corsican'], ['CR', 'Cree'], ['CS', 'Czech'], ['CU', 'Church Slavic'], ['CV', 'Chuvash'],
  ['CY', 'Welsh'], ['DA', 'Danish'], ['DE', 'German'], ['DV', 'Divehi'], ['DZ', 'Dzongkha'],
  ['EE', 'Ewe'], ['EL', 'Greek'], ['EN', 'English'], ['EO', 'Esperanto'], ['ES', 'Spanish'],
  ['ET', 'Estonian'], ['EU', 'Basque'], ['FA', 'Persian'], ['FF', 'Fulah'], ['FI', 'Finnish'],
  ['FJ', 'Fijian'], ['FO', 'Faroese'], ['FR', 'French'], ['FY', 'Western Frisian'], ['GA', 'Irish'],
  ['GD', 'Scottish Gaelic'], ['GL', 'Galician'], ['GN', 'Guarani'], ['GU', 'Gujarati'], ['GV', 'Manx'],
  ['HA', 'Hausa'], ['HE', 'Hebrew'], ['HI', 'Hindi'], ['HO', 'Hiri Motu'], ['HR', 'Croatian'],
  ['HT', 'Haitian'], ['HU', 'Hungarian'], ['HY', 'Armenian'], ['HZ', 'Herero'], ['IA', 'Interlingua'],
  ['ID', 'Indonesian'], ['IE', 'Interlingue'], ['IG', 'Igbo'], ['II', 'Sichuan Yi'], ['IK', 'Inupiaq'],
  ['IO', 'Ido'], ['IS', 'Icelandic'], ['IT', 'Italian'], ['IU', 'Inuktitut'], ['JA', 'Japanese'],
  ['JV', 'Javanese'], ['KA', 'Georgian'], ['KG', 'Kongo'], ['KI', 'Kikuyu'], ['KJ', 'Kuanyama'],
  ['KK', 'Kazakh'], ['KL', 'Kalaallisut'], ['KM', 'Khmer'], ['KN', 'Kannada'], ['KO', 'Korean'],
  ['KR', 'Kanuri'], ['KS', 'Kashmiri'], ['KU', 'Kurdish'], ['KV', 'Komi'], ['KW', 'Cornish'],
  ['KY', 'Kyrgyz'], ['LA', 'Latin'], ['LB', 'Luxembourgish'], ['LG', 'Ganda'], ['LI', 'Limburgish'],
  ['LN', 'Lingala'], ['LO', 'Lao'], ['LT', 'Lithuanian'], ['LU', 'Luba-Katanga'], ['LV', 'Latvian'],
  ['MG', 'Malagasy'], ['MH', 'Marshallese'], ['MI', 'Māori'], ['MK', 'Macedonian'], ['ML', 'Malayalam'],
  ['MN', 'Mongolian'], ['MR', 'Marathi'], ['MS', 'Malay'], ['MT', 'Maltese'], ['MY', 'Burmese'],
  ['NA', 'Nauru'], ['NB', 'Norwegian Bokmål'], ['ND', 'North Ndebele'], ['NE', 'Nepali'], ['NG', 'Ndonga'],
  ['NL', 'Dutch'], ['NN', 'Norwegian Nynorsk'], ['NO', 'Norwegian'], ['NR', 'South Ndebele'], ['NV', 'Navajo'],
  ['NY', 'Chichewa'], ['OC', 'Occitan'], ['OJ', 'Ojibwa'], ['OM', 'Oromo'], ['OR', 'Odia'],
  ['OS', 'Ossetian'], ['PA', 'Punjabi'], ['PI', 'Pali'], ['PL', 'Polish'], ['PS', 'Pashto'],
  ['PT', 'Portuguese'], ['QU', 'Quechua'], ['RM', 'Romansh'], ['RN', 'Rundi'], ['RO', 'Romanian'],
  ['RU', 'Russian'], ['RW', 'Kinyarwanda'], ['SA', 'Sanskrit'], ['SC', 'Sardinian'], ['SD', 'Sindhi'],
  ['SE', 'Northern Sami'], ['SG', 'Sango'], ['SI', 'Sinhala'], ['SK', 'Slovak'], ['SL', 'Slovenian'],
  ['SM', 'Samoan'], ['SN', 'Shona'], ['SO', 'Somali'], ['SQ', 'Albanian'], ['SR', 'Serbian'],
  ['SS', 'Swati'], ['ST', 'Southern Sotho'], ['SU', 'Sundanese'], ['SV', 'Swedish'], ['SW', 'Swahili'],
  ['TA', 'Tamil'], ['TE', 'Telugu'], ['TG', 'Tajik'], ['TH', 'Thai'], ['TI', 'Tigrinya'],
  ['TK', 'Turkmen'], ['TL', 'Tagalog'], ['TN', 'Tswana'], ['TO', 'Tongan'], ['TR', 'Turkish'],
  ['TS', 'Tsonga'], ['TT', 'Tatar'], ['TW', 'Twi'], ['TY', 'Tahitian'], ['UG', 'Uyghur'],
  ['UK', 'Ukrainian'], ['UR', 'Urdu'], ['UZ', 'Uzbek'], ['VE', 'Venda'], ['VI', 'Vietnamese'],
  ['VO', 'Volapük'], ['WA', 'Walloon'], ['WO', 'Wolof'], ['XH', 'Xhosa'], ['YI', 'Yiddish'],
  ['YO', 'Yoruba'], ['ZA', 'Zhuang'], ['ZH', 'Chinese'], ['ZU', 'Zulu'],
]
// Country-of-origin suffix codes (backend _KNOWN_COUNTRY_SUFFIX_CODES,
// vod_db._country_suffix_code) -- a separate, trailing-tag provider
// convention from the leading language prefixes above, e.g. "Married at
// First Sight (NZ)". Kept as its own map rather than reusing
// LANGUAGE_CODE_NAMES since a few codes overlap but mean something
// different in this context (GB/UK here is "United Kingdom" the country,
// not "British English" the language dialect).
const COUNTRY_CODE_NAMES: Record<string, string> = {
  US: 'United States', GB: 'United Kingdom', UK: 'United Kingdom', ES: 'Spain',
  FR: 'France', CA: 'Canada', AU: 'Australia', KR: 'South Korea', IT: 'Italy',
  DE: 'Germany', MX: 'Mexico', TR: 'Turkey', SE: 'Sweden', BR: 'Brazil',
  PL: 'Poland', JP: 'Japan', NO: 'Norway', IN: 'India', ZA: 'South Africa',
  CO: 'Colombia', AR: 'Argentina', DK: 'Denmark', BE: 'Belgium', IL: 'Israel',
  NL: 'Netherlands', IE: 'Ireland', NZ: 'New Zealand', FI: 'Finland',
  TH: 'Thailand', IS: 'Iceland', PT: 'Portugal',
}
// The server's own explanation of a failed AI request (bad model, quota, rejected
// key...), so the reviewer isn't left guessing from a generic message.
function aiFailureDetail(error: unknown): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } } | null)?.response?.data?.detail
  return typeof detail === 'string' ? detail.replace(/\s+/g, ' ').trim().slice(0, 240) : ''
}
type AiProvider = 'anthropic' | 'openai' | 'gemini'
const AI_PROVIDER_DEFAULT_MODELS: Record<AiProvider, string> = {
  anthropic: 'claude-haiku-4-5-20251001', openai: 'gpt-5-mini', gemini: 'gemini-flash-latest',
}
const AI_PROVIDER_MODEL_OPTIONS: Record<AiProvider, { id: string; label: string }[]> = {
  anthropic: [
    { id: 'claude-haiku-4-5-20251001', label: 'Claude Haiku 4.5 — cheapest, fastest (default)' },
    { id: 'claude-sonnet-5', label: 'Claude Sonnet 5 — balanced' },
    { id: 'claude-opus-4-8', label: 'Claude Opus 4.8 — most capable, priciest' },
  ],
  openai: [
    { id: 'gpt-5-mini', label: 'GPT-5 Mini — cheapest, fastest (default)' },
    { id: 'gpt-5', label: 'GPT-5 — most capable, priciest' },
  ],
  gemini: [
    { id: 'gemini-flash-latest', label: 'Gemini Flash (latest) — cheapest, fastest (default)' },
    { id: 'gemini-flash-lite-latest', label: 'Gemini Flash-Lite (latest) — lightest; best for free-tier keys' },
    { id: 'gemini-pro-latest', label: 'Gemini Pro (latest) — most capable, priciest' },
    { id: 'gemini-2.5-flash', label: 'Gemini 2.5 Flash — older accounts only' },
    { id: 'gemini-2.5-pro', label: 'Gemini 2.5 Pro — older accounts only' },
  ],
}
const RULE_FIELDS = ['name', 'genre', 'year', 'language', 'director', 'is_adult', 'provider_category', 'content_rating'] as const
const RULE_OPS = ['contains', 'equals', 'starts_with', 'gte', 'lte'] as const
type RuleRow = { field: typeof RULE_FIELDS[number]; op: typeof RULE_OPS[number]; value: string; match: 'any' | 'all' }
// a rule is one or more rows joined by `match`; a row's own comma-separated values are a group matched by the row's `match`.
// A number compare and the fixed-choice fields take a single value.
type RuleForm = { match: 'any' | 'all'; rows: RuleRow[] }
const newRuleRow = (): RuleRow => ({ field: 'genre', op: 'contains', value: '', match: 'any' })
const newRuleForm = (): RuleForm => ({ match: 'all', rows: [newRuleRow()] })
const ruleAllowsMany = (r: RuleRow) => r.field !== 'is_adult' && r.field !== 'content_rating' && r.op !== 'gte' && r.op !== 'lte'
const splitRuleValues = (v: string) => v.split(',').map((x) => x.trim()).filter(Boolean)
const rowValues = (r: RuleRow) => (ruleAllowsMany(r) ? splitRuleValues(r.value) : r.value.trim() ? [r.value.trim()] : [])
const ruleComplete = (f: RuleForm) => f.rows.length > 0 && f.rows.every((r) => rowValues(r).length > 0)
function buildRuleJson(f: RuleForm): string {
  const conds = (r: RuleRow) => rowValues(r).map((value) => ({ field: r.field, op: r.op, value }))
  // one row stays a flat rule (what older versions wrote); several rows nest each multi-value row as a group
  if (f.rows.length === 1) return JSON.stringify({ match: f.rows[0].match, conditions: conds(f.rows[0]) })
  return JSON.stringify({
    match: f.match,
    conditions: f.rows.map((r) => { const c = conds(r); return c.length > 1 ? { match: r.match, conditions: c } : c[0] }).filter(Boolean),
  })
}
// null = a rule this form can't represent (the built-in catch-alls, or a group that mixes fields), so it isn't editable here
function parseRuleForm(ruleJson: string | null): RuleForm | null {
  try {
    const r = JSON.parse(ruleJson ?? '')
    const c: any[] = Array.isArray(r?.conditions) ? r.conditions : []
    if (r?.match_all || !c.length) return null
    const valid = (x: any) => (RULE_FIELDS as readonly string[]).includes(x?.field) && (RULE_OPS as readonly string[]).includes(x?.op)
    const row = (list: any[], match: string): RuleRow | null => {
      if (!list.length || !list.every((x) => valid(x) && !x.conditions && x.field === list[0].field && x.op === list[0].op)) return null
      return { field: list[0].field, op: list[0].op, value: list.map((x) => String(x.value ?? '')).join(', '), match: match === 'all' ? 'all' : 'any' }
    }
    // a flat list on one field/op is a single multi-value row (the older shape)
    const single = row(c, r.match)
    if (single) return { match: 'all', rows: [single] }
    const rows: RuleRow[] = []
    for (const x of c) {
      const one = Array.isArray(x?.conditions) ? row(x.conditions, x.match) : row([x], 'any')
      if (!one) return null
      rows.push(one)
    }
    return { match: r.match === 'any' ? 'any' : 'all', rows }
  } catch { return null }
}
const REWRITABLE_FIELDS = ['name', 'genre', 'description', 'director', 'cast_list', 'country'] as const

// Shared shape/hook for the three bulk-AI-resolve jobs (Needs Year Review,
// Missing Artwork, Duplicate Finder) -- one background job + polled progress
// pattern, mirrors the AI-evaluate-category job's fire-and-forget shape,
// just generalized to an arbitrary job_id since a caller-picked batch of
// ids/groups has no single natural key to poll on.
interface BulkAiJobResult {
  id?: number
  keep_id?: number
  merge_ids?: number[]
  name?: string
  status: 'resolved' | 'skipped' | 'error'
  detail: string
}
interface BulkAiJobStatus {
  running: boolean
  total: number
  done: number
  resolved: number
  skipped: number
  errors: number
  results: BulkAiJobResult[]
  error: string | null
}

function useBulkAiJob(startEndpoint: string, progressEndpointPrefix: string, cancelEndpointPrefix?: string) {
  const [jobId, setJobId] = useState<string | null>(null)
  const startMutation = useMutation({
    mutationFn: (body: object) => api.post(startEndpoint, body).then((r) => r.data as { job_id: string }),
    onSuccess: (data) => setJobId(data.job_id),
  })
  const progressQuery = useQuery<BulkAiJobStatus>({
    queryKey: ['vod-bulk-ai-job', progressEndpointPrefix, jobId],
    queryFn: () => api.get(`${progressEndpointPrefix}${jobId}/`).then((r) => r.data),
    enabled: !!jobId,
    refetchInterval: (query) => (query.state.data?.running ? 800 : false),
  })
  return {
    start: startMutation.mutate,
    starting: startMutation.isPending,
    startError: (startMutation.error as { response?: { data?: { detail?: string } } })?.response?.data?.detail ?? null,
    job: progressQuery.data ?? null,
    progressError: progressQuery.error
      ? ((progressQuery.error as { response?: { data?: { detail?: string } } })?.response?.data?.detail ?? 'Could not read AI job progress. The job may have expired; start it again.')
      : null,
    cancel: () => {
      const id = jobId
      setJobId(null)
      if (id && cancelEndpointPrefix) void api.post(`${cancelEndpointPrefix}${id}/cancel/`)
    },
    reset: () => setJobId(null),
  }
}

// Compact "N resolved · M skipped · E errors" summary + expandable per-item
// detail list, shared by all three bulk-AI panels below.
function BulkAiJobSummary({ job, labelFor, workingLabel = 'Resolving', completedLabel = 'resolved', skipExplanation = 'Only high-confidence AI matches are applied automatically.' }: {
  job: BulkAiJobStatus
  labelFor: (r: BulkAiJobResult) => string
  workingLabel?: string
  completedLabel?: string
  skipExplanation?: string
}) {
  const [expanded, setExpanded] = useState(false)
  // Why items were skipped, most common first -- otherwise "N skipped" gives no hint
  // that e.g. the AI wasn't confident enough (only high-confidence picks are applied).
  const skipReasons = Object.entries(
    job.results.filter((r) => r.status === 'skipped').reduce((acc, r) => {
      const key = (r.detail || 'no reason given').slice(0, 90)
      acc[key] = (acc[key] ?? 0) + 1
      return acc
    }, {} as Record<string, number>)
  ).sort((x, y) => y[1] - x[1])
  return (
    <div className="text-xs px-2 py-1.5 rounded border border-primary/30 bg-primary/5 space-y-1">
      <div className="flex items-center gap-2">
        {job.running ? (
          <span className="flex items-center gap-1 text-muted-foreground"><Loader2 size={11} className="animate-spin" /> {workingLabel} {job.done}/{job.total}…</span>
        ) : (
          <span>
            <strong>{job.resolved}</strong> {completedLabel} · <strong>{job.skipped}</strong> skipped
            {job.errors > 0 && <> · <strong>{job.errors}</strong> error{job.errors === 1 ? '' : 's'}</>}
          </span>
        )}
        {!job.running && job.results.length > 0 && (
          <button className="text-primary hover:underline ml-auto" onClick={() => setExpanded((v) => !v)}>
            {expanded ? 'Hide details' : 'Show details'}
          </button>
        )}
      </div>
      {!job.running && skipReasons.length > 0 && (
        <p className="text-muted-foreground">
          Skipped because: {skipReasons.slice(0, 3).map(([why, n]) => `${why} (${n})`).join(' · ')}
          {skipReasons.length > 3 ? ' · …' : ''}. {skipExplanation}
        </p>
      )}
      {job.error && <p className="text-destructive">{job.error}</p>}
      {expanded && (
        <div className="max-h-48 overflow-y-auto space-y-0.5 pt-1 border-t border-border/50">
          {job.results.map((r, i) => (
            <div key={i} className="flex items-start gap-1.5">
              <span className={r.status === 'resolved' ? 'text-success' : r.status === 'error' ? 'text-destructive' : 'text-muted-foreground'}>
                {r.status === 'resolved' ? '✓' : r.status === 'error' ? '✗' : '—'}
              </span>
              <span className="text-muted-foreground">{labelFor(r)} — {r.detail}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

interface MovieSource { id: number; provider_id: number; provider_stream_id: string; container_extension: string; provider_name: string; provider_category_name?: string; file_size_bytes?: number | null; probe_width?: number | null; probe_height?: number | null; probe_codec?: string | null; probed_at?: string | null; language?: string | null; language_probe_languages?: string | null; language_probe_status?: string | null; language_probe_confidence?: string | null; language_probe_method?: string | null; language_probed_at?: string | null; raw_name?: string | null; consecutive_failures?: number; last_failed_at?: string | null; flagged_mismatch?: number; flagged_reason?: string | null }
interface MoviePlacement { id: number; category_id: number; export_stream_id: number; name_suffix: string; category_name: string }
interface Movie {
  id: number
  name: string
  year: number | null
  genre: string | null
  description: string | null
  poster_url: string | null
  is_adult: number
  review_excluded: number
  tmdb_id: string | null
  content_rating: string | null
  flagged_mismatch?: number
  flagged_reason?: string | null
  sources: MovieSource[]
  placements: MoviePlacement[]
  in_library?: string | null   // "Plex: Movies" when the user's media server has it
  trailer_key?: string | null
}

interface MetadataRule {
  id: number
  content_type: 'movie' | 'series' | 'both'
  field: string
  pattern: string
  replacement: string
  is_active: number
  sort_order: number
  is_regex: number
}

interface EpisodeSource { id: number; provider_id: number; provider_stream_id: string; container_extension: string; provider_name: string; provider_category_name?: string; file_size_bytes?: number | null; probe_width?: number | null; probe_height?: number | null; probe_codec?: string | null; probed_at?: string | null; language?: string | null; language_probe_languages?: string | null; language_probe_status?: string | null; language_probe_confidence?: string | null; language_probe_method?: string | null; language_probed_at?: string | null; consecutive_failures?: number; last_failed_at?: string | null; flagged_mismatch?: number; flagged_reason?: string | null }
interface Episode { id: number; season_number: number; episode_number: number; name: string; export_episode_id: number; sources: EpisodeSource[]; flagged_mismatch?: number; flagged_reason?: string | null; in_library?: boolean }
interface SeriesPlacement { id: number; category_id: number; export_series_id: number; name_suffix: string; category_name: string }
interface Series {
  id: number
  name: string
  year: number | null
  genre: string | null
  description: string | null
  poster_url: string | null
  is_adult: number
  review_excluded: number
  import_provider_name: string | null
  tmdb_id: string | null
  content_rating: string | null
  flagged_mismatch?: number
  flagged_reason?: string | null
  raw_name: string | null
  episodes: Episode[]
  placements: SeriesPlacement[]
  in_library?: string | null
  trailer_key?: string | null
}

interface MissingEpisode {
  season_number: number
  episode_number: number
  name: string | null
  air_date: string | null
  in_pool: boolean
  flagged_unresolved: boolean
}

interface UnresolvedMissingEpisode {
  id: number
  series_id: number
  series_name: string
  season_number: number
  episode_number: number
  episode_name: string | null
  checked_at: string
}

interface DvrRecordingFailure {
  id: number
  provider_id: number
  dispatcharr_recording_id: number
  title: string
  season_number: number | null
  episode_number: number | null
  original_channel_id: number | null
  interrupted_reason: string | null
  outcome: 'rescheduled' | 'unresolved'
  replacement_channel_id: number | null
  detected_at: string
}

// Sync History report shapes (report layout by @knmplace).
interface CatalogSyncEvent {
  id: number
  content_type: 'movie' | 'series'
  content_id: number | null
  title: string
  year: number | null
  action: string
  detail: Record<string, any>
  created_at: string
}

interface CatalogSyncRun {
  id: number
  provider_name: string
  run_type: string
  queued_at: string
  import_started_at: string | null
  import_finished_at: string | null
  reconciliation_started_at: string | null
  reconciliation_finished_at: string | null
  enrichment_started_at: string | null
  enrichment_finished_at: string | null
  ready_at: string | null
  status: string
  error?: string | null
  summary: Record<string, unknown>
  event_count: number
  events?: CatalogSyncEvent[]
}

interface EpisodeDiscoveryProgress {
  running: boolean
  series_sources_total: number; series_sources_done: number
  series_errors: number; series_backoff_skipped: number
  started_at: number | null; finished_at: number | null
  cancelled?: boolean
}

function syncLabel(value: string): string {
  return value.replace(/_/g, ' ').replace(/\b\w/g, (letter) => letter.toUpperCase())
}

function syncDuration(start: string | null | undefined, finish: string | null | undefined): string {
  if (!start || !finish) return 'pending'
  const seconds = Math.max(0, Math.round(Number(finish) - Number(start)))
  if (seconds < 60) return `${seconds}s`
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) return `${minutes}m ${seconds % 60}s`
  return `${Math.floor(minutes / 60)}h ${minutes % 60}m`
}

function syncEventDescription(event: CatalogSyncEvent): string {
  if (event.action === 'added') return 'Added from the provider feed.'
  if (event.action === 'archived') return 'Archived from active review/playback queues by the import rules.'
  if (event.action === 'unarchived') return 'Returned to the active review/playback queues.'
  return 'Provider source added or updated for this catalog item.'
}

interface EnrichProgress {
  running: boolean
  movies_total: number; movies_done: number; movies_errors: number; movies_backoff_skipped: number
  series_total: number; series_done: number; series_errors: number; series_backoff_skipped: number
  started_at: number | null; finished_at: number | null
  providers_backing_off: { provider_id: number; seconds_remaining: number }[]
  providers_throttled: { provider_id: number; concurrency: number; max_concurrency: number }[]
}

interface Page<T> { items: T[]; total: number; limit: number; offset: number }

// SectionCard/KpiTile/StatusPill/Chip/QuotaBar/inputCls moved to
// @/components/dvr-shared so the end-user portal (src/pages/Portal.tsx) can
// share them without importing this whole file.

function Pager({ total, limit, offset, onOffset }: { total: number; limit: number; offset: number; onOffset: (o: number) => void }) {
  if (total <= limit) return null
  const page = Math.floor(offset / limit) + 1
  const pages = Math.ceil(total / limit)
  return (
    <div className="flex items-center gap-2 text-xs text-muted-foreground">
      <Button size="sm" variant="outline" disabled={offset === 0} onClick={() => onOffset(Math.max(0, offset - limit))}>Prev</Button>
      <span>page {page} of {pages} · {total} total</span>
      <Button size="sm" variant="outline" disabled={offset + limit >= total} onClick={() => onOffset(offset + limit)}>Next</Button>
    </div>
  )
}

const PAGE_SIZE_OPTIONS = [25, 50, 100, 200]

function PageSizeSelect({ value, onChange }: { value: number; onChange: (n: number) => void }) {
  return (
    <select className={inputCls()} value={value} onChange={(e) => onChange(Number(e.target.value))} title="Items per page">
      {PAGE_SIZE_OPTIONS.map((n) => <option key={n} value={n}>{n} / page</option>)}
    </select>
  )
}

// One flagged item: no year, ambiguous against 2+ existing pool entries with
// the same name. TMDB suggestions are fetched on demand (only once expanded)
// rather than eagerly for every flagged item on page load.
// Highlights whether our own imported season/episode counts line up with a
// TMDB candidate's — a useful secondary signal when the name/year alone
// don't settle it, though not proof either way: providers routinely have an
// incomplete catalog (missing seasons, gaps), so a mismatch just means
// "worth a second look," not "wrong."
function SeasonEpisodeMatch({ imported, candidate, label }: { imported?: number; candidate: number | null; label: string }) {
  if (imported == null || candidate == null) return null
  const close = Math.abs(imported - candidate) <= 1
  return (
    <span className={close ? 'text-green-600 dark:text-green-500' : 'text-muted-foreground'}>
      {label}: {imported} vs {candidate}{close ? ' ✓' : ''}
    </span>
  )
}

function NeedsReviewRow({ contentType, item, qc, xcCredentials, extraInvalidateKey }: {
  contentType: 'movie' | 'series'
  item: NeedsReviewItem
  qc: ReturnType<typeof useQueryClient>
  xcCredentials?: XcCredentials
  // Metadata Review's own queue key invalidates by default below; a caller
  // reusing this row for a different queue (e.g. Incorrect TMDB IDs) passes
  // its own key here so resolving a row here also refreshes that queue,
  // instead of leaving a now-stale row visible until a manual refresh.
  extraInvalidateKey?: string
}) {
  const [expanded, setExpanded] = useState(false)
  const [manualYear, setManualYear] = useState('')

  // Movies preview directly off their own id; series need a specific episode
  // (see xc_server.py's /preview/series/ route) — sample_episode_id is the
  // first episode we've actually imported for this flagged series, if any.
  // Transcoded fallback needs the specific *source* row, not the movie/
  // episode id — required for anything the browser can't decode natively
  // (e.g. Plex-sourced .avi files, a real case hit in this exact panel).
  const previewUrl = contentType === 'movie'
    ? buildPreviewUrl('movie', item.id, 'mp4', xcCredentials)
    : item.sample_episode_id
      ? buildPreviewUrl('series', item.sample_episode_id, 'mp4', xcCredentials)
      : null
  const transcodedUrl = contentType === 'movie'
    ? (item.sample_source_id ? buildTranscodedPreviewSourceUrl('movie', item.sample_source_id, xcCredentials) : null)
    : (item.sample_episode_source_id ? buildTranscodedPreviewSourceUrl('series', item.sample_episode_source_id, xcCredentials) : null)
  const hlsUrl = contentType === 'movie'
    ? (item.sample_source_id ? buildHlsPreviewSourceUrl('movie', item.sample_source_id, xcCredentials) : null)
    : (item.sample_episode_source_id ? buildHlsPreviewSourceUrl('series', item.sample_episode_source_id, xcCredentials) : null)

  // Same content is sometimes released under a different title in a
  // different region -- the default search (this item's own stored name)
  // won't find a match TMDB's index doesn't already associate with that
  // exact string, so let the reviewer search a different title when they
  // suspect/know one. Empty means "use the stored name" (the default).
  const [searchOverride, setSearchOverride] = useState('')
  const suggestionsQuery = useQuery<TmdbSuggestion[]>({
    queryKey: ['vod-needs-review-suggestions', contentType, item.id, searchOverride],
    queryFn:  () => api.get(`/vod/needs-review/${contentType}/${item.id}/suggestions/`, {
      params: searchOverride ? { q: searchOverride } : {},
    }).then((r) => r.data),
    enabled:  expanded,
    retry:    false,
  })

  const resolve = useMutation({
    mutationFn: (body: { year: number; tmdb_id?: string }) =>
      api.post(`/vod/needs-review/${contentType}/${item.id}/resolve/`, body),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-needs-review'] })
      if (extraInvalidateKey) qc.invalidateQueries({ queryKey: [extraInvalidateKey] })
      qc.invalidateQueries({ queryKey: contentType === 'movie' ? ['vod-movies'] : ['vod-series'] })
    },
  })

  // Asks Claude to pick the most likely correct match among the same TMDB
  // candidates already shown above -- purely a hint (name + reasoning +
  // confidence) the reviewer weighs before still clicking Resolve
  // themselves; never applies anything on its own.
  const aiSuggest = useMutation({
    mutationFn: () => api.get(`/vod/needs-review/${contentType}/${item.id}/ai-suggest/`, {
      params: searchOverride ? { q: searchOverride } : {},
    }),
  })

  // Flagged series often have no episodes yet -- they were never placed in a
  // category, so they never went through normal enrichment (which is also
  // what fetches episode listings). Fetch on demand so there's something to
  // preview instead of just a name to guess from, and so the imported
  // season/episode counts below have something real to compare against.
  const [fetchEpisodesMessage, setFetchEpisodesMessage] = useState<string | null>(null)
  const fetchEpisodes = useMutation({
    mutationFn: () => api.post(`/vod/series/${item.id}/enrich/`, null, { params: { force: true } }),
    onSuccess: (r) => {
      if (r.data.fetched) {
        setFetchEpisodesMessage(null)
        qc.invalidateQueries({ queryKey: ['vod-needs-review'] })
      } else {
        // e.g. "the provider this series was originally imported from no
        // longer exists" — previously this looked identical to success
        // (button just went back to normal, nothing shown).
        setFetchEpisodesMessage(r.data.reason ?? 'Nothing fetched.')
      }
    },
    onError: (e: any) => setFetchEpisodesMessage(e?.response?.data?.detail ?? e.message),
  })

  return (
    <li className="border-b border-border/50 py-2">
      <div className="flex items-center justify-between gap-2">
        <span className="min-w-0 truncate flex items-center gap-1.5">
          <PlayButton url={previewUrl} transcodedUrl={transcodedUrl} hlsUrl={hlsUrl} title={item.name} />
          {item.name} {item.genre && <span className="text-muted-foreground">({item.genre})</span>}
          {contentType === 'series' && !!item.imported_episode_count && (
            <span className="text-muted-foreground">
              — imported: {item.imported_season_count} season{item.imported_season_count === 1 ? '' : 's'}, {item.imported_episode_count} episode{item.imported_episode_count === 1 ? '' : 's'}
            </span>
          )}
          {contentType === 'series' && !item.sample_episode_id && (
            <button
              className="text-muted-foreground hover:text-foreground underline decoration-dotted shrink-0"
              disabled={fetchEpisodes.isPending}
              onClick={() => { setFetchEpisodesMessage(null); fetchEpisodes.mutate() }}
            >
              {fetchEpisodes.isPending ? 'fetching…' : 'fetch episodes to preview'}
            </button>
          )}
          {fetchEpisodesMessage && <span className="text-destructive">{fetchEpisodesMessage}</span>}
        </span>
        <button
          className="text-muted-foreground hover:text-foreground shrink-0"
          onClick={() => setExpanded((e) => !e)}
        >
          {expanded ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
        </button>
      </div>

      {expanded && (
        <div className="mt-2 space-y-2">
          <div className="flex items-center gap-1.5">
            <span className="text-muted-foreground">search TMDB as:</span>
            <input
              className={inputCls('w-40')}
              placeholder={item.name}
              defaultValue={searchOverride}
              onKeyDown={(e) => { if (e.key === 'Enter') setSearchOverride((e.target as HTMLInputElement).value.trim()) }}
              onBlur={(e) => setSearchOverride(e.target.value.trim())}
              title="Same title is sometimes released under a different name in a different region — search a different one if you suspect that's the case here"
            />
            <Button size="sm" variant="outline" disabled={!suggestionsQuery.data?.length || aiSuggest.isPending} onClick={() => aiSuggest.mutate()}>
              {aiSuggest.isPending ? <Loader2 size={12} className="animate-spin" /> : <><Sparkles size={12} className="mr-1" />Ask AI</>}
            </Button>
          </div>
          {aiSuggest.isError && (
            <p className="text-destructive">AI suggestion failed{aiFailureDetail(aiSuggest.error) ? `: ${aiFailureDetail(aiSuggest.error)}` : ''} — check the AI provider/model/API key in API Keys settings.</p>
          )}
          {aiSuggest.data && (
            <p className="text-muted-foreground border border-border rounded px-2 py-1">
              <Sparkles size={11} className="inline mr-1" />
              {aiSuggest.data.data.best_match_index != null && suggestionsQuery.data?.[aiSuggest.data.data.best_match_index]
                ? <>AI suggests <strong className="text-foreground">{suggestionsQuery.data[aiSuggest.data.data.best_match_index].name}</strong> ({aiSuggest.data.data.confidence} confidence) — {aiSuggest.data.data.reasoning}</>
                : <>AI found no confident match — {aiSuggest.data.data.reasoning}</>}
            </p>
          )}
          {suggestionsQuery.isLoading && <p className="text-muted-foreground">Searching TMDB…</p>}
          {suggestionsQuery.isError && <p className="text-destructive">TMDB search failed — check the API key in Rich Metadata settings.</p>}
          {!!suggestionsQuery.data?.length && (
            <div className="space-y-1.5">
              {suggestionsQuery.data.map((s) => (
                <button
                  key={s.tmdb_id}
                  disabled={resolve.isPending}
                  className="flex items-start gap-2 w-full border border-border rounded px-2 py-1.5 hover:bg-accent text-left"
                  onClick={() => resolve.mutate({ year: s.year ?? 0, tmdb_id: s.tmdb_id })}
                >
                  <PosterThumb
                    url={s.poster_url}
                    className="w-10 h-14 object-cover rounded shrink-0"
                    fallback={<div className="w-10 h-14 rounded bg-muted shrink-0" />}
                  />
                  <div className="min-w-0 space-y-0.5">
                    <div className="flex items-center gap-2">
                      <span className="font-medium">{s.name} {s.year ? `(${s.year})` : ''}</span>
                      {s.vote_average != null && <span className="text-muted-foreground">★ {s.vote_average.toFixed(1)}</span>}
                    </div>
                    {contentType === 'series' && (s.season_count != null || s.episode_count != null) && (
                      <div className="flex items-center gap-2 text-muted-foreground">
                        <SeasonEpisodeMatch imported={item.imported_season_count} candidate={s.season_count} label="seasons" />
                        <SeasonEpisodeMatch imported={item.imported_episode_count} candidate={s.episode_count} label="episodes" />
                      </div>
                    )}
                    {!!s.cast.length && <p className="text-muted-foreground">Cast: {s.cast.join(', ')}</p>}
                    {s.overview && <p className="text-muted-foreground line-clamp-2">{s.overview}</p>}
                  </div>
                </button>
              ))}
            </div>
          )}
          {suggestionsQuery.data && suggestionsQuery.data.length === 0 && (
            <p className="text-muted-foreground">No TMDB matches found for this name.</p>
          )}

          <div className="flex items-center gap-1.5">
            <span className="text-muted-foreground">or set year manually:</span>
            <input
              className={inputCls('w-16')}
              type="number"
              placeholder="year"
              value={manualYear}
              onChange={(e) => setManualYear(e.target.value)}
            />
            <Button
              size="sm"
              disabled={!manualYear || resolve.isPending}
              onClick={() => resolve.mutate({ year: Number(manualYear) })}
            >
              Resolve
            </Button>
          </div>
        </div>
      )}
    </li>
  )
}

function MissingArtworkRow({ contentType, item, qc, selected, onToggleSelect }: {
  contentType: 'movie' | 'series'
  item: MissingArtworkItem
  qc: ReturnType<typeof useQueryClient>
  selected: boolean
  onToggleSelect: () => void
}) {
  const [expanded, setExpanded] = useState(false)
  const [searchOverride, setSearchOverride] = useState('')
  const [manualPosterUrl, setManualPosterUrl] = useState('')
  const [autoMatchMessage, setAutoMatchMessage] = useState<string | null>(null)
  const [autoAppliedKey, setAutoAppliedKey] = useState<string | null>(null)

  const normalizeTitle = (value: string) => value
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/\s*\(\d{4}\)\s*$/, '')
    .replace(/&/g, ' and ')
    .replace(/[^a-z0-9]+/g, ' ')
    .trim()

  // Same reasoning as NeedsReviewRow's search override -- a mangled/
  // punctuation-stripped stored title (the actual cause of most missing
  // artwork) often just doesn't find its real TMDB entry, so let the
  // reviewer try a cleaned-up query instead of the stored name verbatim.
  const suggestionsQuery = useQuery<TmdbSuggestion[]>({
    queryKey: ['vod-missing-artwork-suggestions', contentType, item.id, searchOverride],
    queryFn:  () => api.get(`/vod/missing-artwork/${contentType}/${item.id}/suggestions/`, {
      params: searchOverride ? { q: searchOverride } : {},
    }).then((r) => r.data),
    enabled:  expanded,
    retry:    false,
  })

  const resolve = useMutation({
    mutationFn: (body: { poster_url: string; tmdb_id?: string; name?: string; year?: number }) =>
      api.post(`/vod/missing-artwork/${contentType}/${item.id}/resolve/`, body),
    onSuccess: () => {
      notify(`Artwork saved for “${item.name}”. The poster${item.tmdb_id ? '' : ' and TMDB identity'} was applied; the queue is refreshing.`)
      qc.invalidateQueries({ queryKey: ['vod-missing-artwork'] })
      qc.invalidateQueries({ queryKey: ['vod-missing-artwork-page'] })
      qc.invalidateQueries({ queryKey: ['vod-missing-artwork-counts'] })
      qc.invalidateQueries({ queryKey: contentType === 'movie' ? ['vod-movies'] : ['vod-series'] })
    },
    onError: (error: any) => {
      setAutoMatchMessage(`Automatic exact-match save failed: ${error?.response?.data?.detail ?? error.message}`)
    },
  })

  // A deterministic match is safe to apply without another click only when
  // the normalized title and year agree, the candidate has a poster, and an
  // existing TMDB id is either absent or already agrees. A conflicting id,
  // missing year, or multiple plausible candidates stays manual so an
  // original/remake cannot be silently mixed up.
  useEffect(() => {
    const candidates = suggestionsQuery.data ?? []
    const exact = candidates.filter((candidate) => normalizeTitle(candidate.name) === normalizeTitle(item.name) && !!candidate.poster_url)
    const match = item.year != null
      ? exact.find((candidate) => candidate.year === item.year && (!item.tmdb_id || item.tmdb_id === candidate.tmdb_id))
      : undefined
    if (!match) return
    const key = `${match.tmdb_id}:${match.year ?? ''}:${item.year ?? ''}`
    if (autoAppliedKey === key || resolve.isPending) return
    setAutoAppliedKey(key)
    setAutoMatchMessage(`Auto-applied exact TMDB match: ${match.name}${match.year ? ` (${match.year})` : ''}.`)
    resolve.mutate({
      poster_url: match.poster_url!,
      tmdb_id: match.tmdb_id,
      name: match.name !== item.name ? match.name : undefined,
      year: match.year ?? undefined,
    })
  }, [suggestionsQuery.data, item.name, item.year, item.tmdb_id, autoAppliedKey, resolve.isPending])

  // Ask AI remains an optional recommendation for cases that are not
  // deterministic exact title/year matches; it never overrides the picker.
  const aiSuggest = useMutation({
    mutationFn: () => api.get(`/vod/missing-artwork/${contentType}/${item.id}/ai-suggest/`, {
      params: searchOverride ? { q: searchOverride } : {},
    }),
  })

  return (
    <li className="border-b border-border/50 py-2">
      <div className="flex items-center justify-between gap-2">
        <span
          className="min-w-0 truncate flex items-center gap-1.5 cursor-pointer"
          onClick={() => setExpanded((e) => !e)}
          title="Open artwork suggestions"
        >
          <input type="checkbox" checked={selected} onChange={(e) => { e.stopPropagation(); onToggleSelect() }} onClick={(e) => e.stopPropagation()} title="Select for bulk action" />
          <ImageOff size={12} className="text-muted-foreground shrink-0" />
          {item.name} {item.year && <span className="text-muted-foreground">({item.year})</span>}
        </span>
        <button className="text-muted-foreground hover:text-foreground shrink-0" onClick={() => setExpanded((e) => !e)}>
          {expanded ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
        </button>
      </div>

      {expanded && (
        <div className="mt-2 space-y-2">
          {autoMatchMessage && <p className="text-xs text-green-500 border border-green-500/30 rounded px-2 py-1">{autoMatchMessage}</p>}
          <div className="flex items-center gap-1.5">
            <span className="text-muted-foreground">search TMDB as:</span>
            <input
              className={inputCls('w-40')}
              placeholder={item.name}
              defaultValue={searchOverride}
              onKeyDown={(e) => { if (e.key === 'Enter') setSearchOverride((e.target as HTMLInputElement).value.trim()) }}
              onBlur={(e) => setSearchOverride(e.target.value.trim())}
              title="Try a cleaned-up or differently-punctuated title if the stored name looks mangled — that's usually why the match failed"
            />
            <Button size="sm" variant="outline" disabled={!suggestionsQuery.data?.length || aiSuggest.isPending} onClick={() => aiSuggest.mutate()}>
              {aiSuggest.isPending ? <Loader2 size={12} className="animate-spin" /> : <><Sparkles size={12} className="mr-1" />Ask AI</>}
            </Button>
          </div>
          {aiSuggest.isError && (
            <p className="text-destructive">AI suggestion failed{aiFailureDetail(aiSuggest.error) ? `: ${aiFailureDetail(aiSuggest.error)}` : ''} — check the AI provider/model/API key in API Keys settings.</p>
          )}
          {aiSuggest.data && (
            <p className="text-muted-foreground border border-border rounded px-2 py-1">
              <Sparkles size={11} className="inline mr-1" />
              {aiSuggest.data.data.best_match_index != null && suggestionsQuery.data?.[aiSuggest.data.data.best_match_index]
                ? <>AI suggests <strong className="text-foreground">{suggestionsQuery.data[aiSuggest.data.data.best_match_index].name}</strong> ({aiSuggest.data.data.confidence} confidence) — {aiSuggest.data.data.reasoning}</>
                : <>AI found no confident match — {aiSuggest.data.data.reasoning}</>}
            </p>
          )}
          {suggestionsQuery.isLoading && <p className="text-muted-foreground">Searching TMDB…</p>}
          {suggestionsQuery.isError && <p className="text-destructive">TMDB search failed — check the TMDB API key in API Keys settings.</p>}
          {!!suggestionsQuery.data?.length && (
            <div className="space-y-1.5">
              {suggestionsQuery.data.map((s) => (
                <button
                  key={s.tmdb_id}
                  disabled={resolve.isPending || !s.poster_url}
                  title={s.poster_url ? undefined : "TMDB has no poster for this candidate either — try another match or enter one manually below"}
                  className="flex items-start gap-2 w-full border border-border rounded px-2 py-1.5 hover:bg-accent text-left disabled:opacity-50 disabled:hover:bg-transparent"
                  onClick={() => resolve.mutate({
                    poster_url: s.poster_url!,
                    tmdb_id: s.tmdb_id,
                    name: s.name !== item.name ? s.name : undefined,
                    year: s.year ?? undefined,
                  })}
                >
                  <PosterThumb
                    url={s.poster_url}
                    className="w-10 h-14 object-cover rounded shrink-0"
                    fallback={<div className="w-10 h-14 rounded bg-muted shrink-0 flex items-center justify-center"><ImageOff size={14} className="text-muted-foreground" /></div>}
                  />
                  <div className="min-w-0 space-y-0.5">
                    <div className="flex items-center gap-2">
                      <span className="font-medium">{s.name} {s.year ? `(${s.year})` : ''}</span>
                      {s.vote_average != null && <span className="text-muted-foreground">★ {s.vote_average.toFixed(1)}</span>}
                    </div>
                    {!!s.cast.length && <p className="text-muted-foreground">Cast: {s.cast.join(', ')}</p>}
                    {s.overview && <p className="text-muted-foreground line-clamp-2">{s.overview}</p>}
                  </div>
                </button>
              ))}
            </div>
          )}
          {suggestionsQuery.data && suggestionsQuery.data.length === 0 && (
            <p className="text-muted-foreground">No TMDB matches found for this name.</p>
          )}

          <div className="flex items-center gap-1.5">
            <span className="text-muted-foreground">or paste a poster URL manually:</span>
            <input
              className={inputCls('flex-1')}
              placeholder="https://..."
              value={manualPosterUrl}
              onChange={(e) => setManualPosterUrl(e.target.value)}
            />
            <Button
              size="sm"
              disabled={!manualPosterUrl.trim() || resolve.isPending}
              onClick={() => resolve.mutate({ poster_url: manualPosterUrl.trim() })}
            >
              Apply
            </Button>
          </div>
        </div>
      )}
    </li>
  )
}

// Non-modal preview, deliberately -- the point of this one (unlike the
// single-item VodPlayer) is that two candidates can be open side by side at
// once for real visual/audio comparison before merging. Same Direct/
// Transcoded/HLS fallback modes as VodPlayer, reusing the same URL builders
// (buildPreviewUrl/buildTranscodedPreviewSourceUrl/buildHlsPreviewSourceUrl)
// -- resolved client-side from item id + XC credentials, no extra backend
// round-trip needed.
function DuplicateInlinePreview({ kind, itemId, xcCredentials }: {
  kind: 'movie' | 'series'
  itemId: number
  xcCredentials?: XcCredentials
}) {
  const [mode, setMode] = useState<'direct' | 'transcode' | 'hls'>('direct')
  const [error, setError] = useState<string | null>(null)
  const videoRef = useRef<HTMLVideoElement>(null)
  const hlsRef = useRef<Hls | null>(null)

  const directUrl = buildPreviewUrl(kind, itemId, 'mp4', xcCredentials)
  const transcodedUrl = buildTranscodedPreviewSourceUrl(kind, itemId, xcCredentials)
  const hlsUrl = buildHlsPreviewSourceUrl(kind, itemId, xcCredentials)
  const activeUrl = mode === 'transcode' ? transcodedUrl : mode === 'hls' ? null : directUrl

  useEffect(() => {
    const video = videoRef.current
    if (!video || mode !== 'hls' || !hlsUrl) return
    setError(null)
    if (Hls.isSupported()) {
      const hls = new Hls({ enableWorker: false })
      hlsRef.current = hls
      hls.loadSource(hlsUrl)
      hls.attachMedia(video)
      hls.on(Hls.Events.MANIFEST_PARSED, () => { video.play().catch(() => {}) })
      hls.on(Hls.Events.ERROR, (_evt, data) => {
        if (data.fatal) setError('HLS playback failed — the transcode may have failed to start or the source is unreachable.')
      })
      return () => { hls.destroy(); hlsRef.current = null }
    } else if (video.canPlayType('application/vnd.apple.mpegurl')) {
      video.src = hlsUrl
    } else {
      setError('This browser has no HLS support.')
    }
  }, [mode, hlsUrl])

  return (
    <div className="mt-1 space-y-1">
      <div className="relative aspect-video bg-black rounded overflow-hidden">
        {mode === 'hls' ? (
          <video ref={videoRef} controls playsInline className="w-full h-full" />
        ) : (
          <video
            ref={videoRef} src={activeUrl ?? undefined} controls autoPlay playsInline className="w-full h-full"
            onError={() => setError(mode === 'direct' ? 'Playback failed — try Transcoded or HLS below.' : 'Playback failed.')}
          />
        )}
      </div>
      {!directUrl && <p className="text-[10px] text-destructive">Could not build a preview URL (no XC client configured yet).</p>}
      {error && <p className="text-[10px] text-destructive">{error}</p>}
      <div className="flex items-center gap-1">
        {(['direct', 'transcode', 'hls'] as const).map((m) => (
          <button
            key={m}
            className={`px-1.5 py-0.5 rounded text-[10px] border ${mode === m ? 'border-primary bg-primary/10 text-primary' : 'border-border text-muted-foreground hover:text-foreground'}`}
            onClick={() => { setMode(m); setError(null) }}
          >
            {m === 'direct' ? 'Direct' : m === 'transcode' ? 'Transcoded' : 'HLS'}
          </button>
        ))}
      </div>
    </div>
  )
}

function DuplicateIdentityPicker({ contentType, item, onSaved }: {
  contentType: 'movie' | 'series'
  item: Pick<DuplicateGroupItem, 'id' | 'name' | 'year' | 'tmdb_id'>
  onSaved: () => void
}) {
  const qc = useQueryClient()
  const [open, setOpen] = useState(false)
  const [searchText, setSearchText] = useState('')
  const [searchOverride, setSearchOverride] = useState('')
  const [manualYear, setManualYear] = useState(item.year == null ? '' : String(item.year))
  const [manualTmdbId, setManualTmdbId] = useState(item.tmdb_id ?? '')

  const suggestionsQuery = useQuery<TmdbSuggestion[]>({
    queryKey: ['vod-duplicate-identity-suggestions', contentType, item.id, searchOverride],
    queryFn: () => api.get(`/vod/needs-review/${contentType}/${item.id}/suggestions/`, {
      params: searchOverride ? { q: searchOverride } : {},
    }).then((r) => r.data),
    enabled: open,
    retry: false,
  })

  const saveIdentity = useMutation({
    mutationFn: (value: { year?: number; tmdb_id?: string }) => {
      if (value.year != null) {
        return api.post(`/vod/needs-review/${contentType}/${item.id}/resolve/`, value)
      }
      return api.post(`/vod/${contentType === 'movie' ? 'movies' : 'series'}/${item.id}/tmdb-id/set/`, {
        tmdb_id: Number(value.tmdb_id),
      })
    },
    onSuccess: () => {
      setOpen(false)
      onSaved()
      qc.invalidateQueries({ queryKey: ['vod-duplicates'] })
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
      qc.invalidateQueries({ queryKey: ['vod-series'] })
      qc.invalidateQueries({ queryKey: ['vod-needs-review'] })
    },
  })

  const apply = (tmdbId: string, year: number | null) => {
    const effectiveYear = year ?? (manualYear ? Number(manualYear) : null)
    saveIdentity.mutate(effectiveYear != null ? { tmdb_id: tmdbId, year: effectiveYear } : { tmdb_id: tmdbId })
  }

  if (!(!item.tmdb_id || item.year == null) && !open) return null

  return (
    <div className="mt-1">
      <button
        className="text-[11px] text-primary hover:underline"
        onClick={() => setOpen((value) => !value)}
      >
        {open ? 'Hide TMDB/year fixer' : item.tmdb_id ? 'Fix missing year' : 'Find TMDB match'}
      </button>
      {open && (
        <div className="mt-1.5 rounded border border-primary/30 bg-primary/5 p-2 space-y-1.5">
          <div className="flex items-center gap-1.5 flex-wrap">
            <input
              autoFocus
              className={inputCls('flex-1 min-w-36')}
              placeholder={item.name}
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter') setSearchOverride(searchText.trim()) }}
              onBlur={() => setSearchOverride(searchText.trim())}
            />
            <span className="text-[11px] text-muted-foreground">local first, then TMDB</span>
          </div>
          {suggestionsQuery.isLoading && <p className="text-muted-foreground">Searching TMDB…</p>}
          {suggestionsQuery.isError && <p className="text-destructive">TMDB search failed: {(suggestionsQuery.error as any)?.response?.data?.detail ?? 'check the API key or local TMDB store.'}</p>}
          {!!suggestionsQuery.data?.length && (
            <div className="space-y-1.5">
              {suggestionsQuery.data.map((suggestion) => (
                <button
                  key={suggestion.tmdb_id}
                  className="flex items-start gap-2 w-full rounded border border-border bg-background px-2 py-1.5 text-left hover:bg-accent disabled:opacity-50"
                  disabled={saveIdentity.isPending}
                  onClick={() => apply(suggestion.tmdb_id, suggestion.year)}
                >
                  <PosterThumb url={suggestion.poster_url} className="w-8 h-12 object-cover rounded shrink-0" fallback={<div className="w-8 h-12 rounded bg-muted shrink-0" />} />
                  <span className="min-w-0 space-y-0.5">
                    <span className="block font-medium">{suggestion.name}{suggestion.year != null && ` (${suggestion.year})`}</span>
                    <span className="block text-muted-foreground">TMDB #{suggestion.tmdb_id}{suggestion.vote_average != null && ` · ★ ${suggestion.vote_average.toFixed(1)}`}</span>
                    {suggestion.overview && <span className="block text-muted-foreground line-clamp-2">{suggestion.overview}</span>}
                  </span>
                </button>
              ))}
            </div>
          )}
          {suggestionsQuery.data && suggestionsQuery.data.length === 0 && <p className="text-muted-foreground">No matches found.</p>}
          <div className="flex items-center gap-1.5 flex-wrap border-t border-border/60 pt-1.5">
            <span className="text-[11px] text-muted-foreground">or enter manually:</span>
            <input className={inputCls('w-16')} type="number" placeholder="year" value={manualYear} onChange={(e) => setManualYear(e.target.value)} />
            <input className={inputCls('w-24')} type="number" placeholder="TMDB ID" value={manualTmdbId} onChange={(e) => setManualTmdbId(e.target.value)} />
            <Button
              size="sm"
              disabled={!manualTmdbId && !manualYear || saveIdentity.isPending}
              onClick={() => {
                if (manualTmdbId) apply(manualTmdbId, manualYear ? Number(manualYear) : null)
                else if (manualYear) saveIdentity.mutate({ year: Number(manualYear) })
              }}
            >
              {saveIdentity.isPending ? <Loader2 size={12} className="animate-spin" /> : 'Save'}
            </Button>
          </div>
          {saveIdentity.isError && <p className="text-destructive">Could not save this identity: {(saveIdentity.error as any)?.response?.data?.detail ?? 'unknown error'}</p>}
          <p className="text-[10px] text-muted-foreground">Selecting a result saves its TMDB ID and year when TMDB provides one. A matching ID may merge this card into the existing catalog card.</p>
        </div>
      )}
    </div>
  )
}

// Shown above the Movies / TV Shows list while the "No TMDB ID" filter is on:
// says why these titles are still unmatched and what to do about them.
function NoTmdbIdHint({ contentType, onOpenTmdb, onOpenReview }: {
  contentType: 'movie' | 'series'
  onOpenTmdb: () => void
  onOpenReview: () => void
}) {
  const statusQuery = useQuery<{ has_api_key: boolean; active: boolean; settings: { auto_match_batch: number; bursts_per_day: number } }>({
    queryKey: ['tmdb-store-status'],
    queryFn: () => api.get('/tmdb-store/status').then((r) => r.data),
    staleTime: 30000,
    retry: false,
  })
  const status = statusQuery.data
  if (!status) return null
  const noun = contentType === 'movie' ? 'movie' : 'show'
  let message: string
  let action: { label: string; onClick: () => void }
  if (!status.has_api_key) {
    message = 'No TMDB API key is saved, so these titles cannot be matched automatically. Save a TMDB API key in Configuration, then turn on the TMDB Library and they are matched by name and year.'
    action = { label: 'Open TMDB Library', onClick: onOpenTmdb }
  } else if (!status.active) {
    message = 'Automatic matching by name and year is off. Turn on the TMDB Library and click Match titles without a TMDB ID, and these titles are matched for you.'
    action = { label: 'Open TMDB Library', onClick: onOpenTmdb }
  } else if (!status.settings.auto_match_batch) {
    message = 'The TMDB Library is on, but automatic matching of titles without a TMDB ID is set to 0 titles per run. Raise it on the TMDB Library page to have these matched for you.'
    action = { label: 'Open TMDB Library', onClick: onOpenTmdb }
  } else {
    message = `Automatic matching is on: up to ${status.settings.auto_match_batch.toLocaleString()} titles per run, ${status.settings.bursts_per_day} runs a day, series first. Titles it cannot settle are listed in Metadata Review.`
    action = { label: 'Open Metadata Review', onClick: onOpenReview }
  }
  return (
    <div className="flex flex-wrap items-center gap-2 rounded border border-primary/30 bg-primary/5 px-2 py-1.5 text-xs">
      <span className="flex-1 min-w-48 text-muted-foreground">
        {message} Or open a {noun} and use <strong className="text-foreground">Find TMDB match</strong> to pick one yourself.
      </span>
      <Button size="sm" variant="outline" onClick={action.onClick}>{action.label}</Button>
    </div>
  )
}

function DuplicateGroupRow({ group, contentType, xcCredentials, onMerge, isPending, onIgnore, isIgnorePending, tmdbDetails, onIdentitySaved }: {
  group: DuplicateGroup
  contentType: 'movie' | 'series'
  xcCredentials?: XcCredentials
  onMerge: (keepId: number, mergeIds: number[]) => void
  isPending: boolean
  onIgnore: (itemIds: number[]) => void
  isIgnorePending: boolean
  tmdbDetails?: Record<string, { year: number | null; title: string | null }>
  onIdentitySaved: () => void
}) {
  // A shared tmdb_id across 2+ candidates means TMDB itself confirms
  // they're the same real title. A CONFLICTING (different) tmdb_id never
  // reaches this component at all -- that's positive proof they're
  // different content, so the backend splits it into separate groups
  // before this ever renders (see vod_db._split_by_tmdb_conflict).
  //
  // Declared before rankTmdbTier/bestDefaultId below, not after -- GH#10:
  // rankTmdbTier's closure reads tmdbIdCounts, and having this declaration
  // AFTER that reduce() call was invoked used to throw "Cannot access
  // 'tmdbIdCounts' before initialization" (a const's temporal dead zone)
  // the moment any item in the group actually had a tmdb_id, since that's
  // the only path that touches tmdbIdCounts at all -- silent with no
  // matches (nothing ever enriched yet), reproducible once enrichment
  // populates real ids, and fatal with no error boundary to catch it,
  // which is what made the whole Duplicate Finder scan go blank.
  const tmdbIdCounts = new Map<string, number>()
  for (const item of group.items) {
    if (item.tmdb_id) tmdbIdCounts.set(item.tmdb_id, (tmdbIdCounts.get(item.tmdb_id) ?? 0) + 1)
  }
  const sameTmdbMatch = [...tmdbIdCounts.values()].some((c) => c > 1)

  // Real gap found live 2026-09-17: "Merge into selected" always merged
  // EVERY other item in the group into the keep pick, with no way to act on
  // a subset -- a real problem the moment a group has 3+ items and only
  // some of them are true matches (found live: a base-name-only pass 5
  // candidate mixing a genuine pair with an unrelated third title). All
  // items start checked (so a normal 2-item group behaves exactly like
  // before, zero extra clicks), and both Merge and Ignore below now act on
  // only the checked subset -- an unchecked item is left completely
  // untouched (not merged, not dismissed), free to resurface however the
  // next scan groups it.
  const [checkedIds, setCheckedIds] = useState<Set<number>>(() => new Set(group.items.map((i) => i.id)))
  const toggleChecked = (id: number) => setCheckedIds((prev) => {
    const next = new Set(prev)
    if (next.has(id)) next.delete(id); else next.add(id)
    return next
  })
  const checkedItems = group.items.filter((i) => checkedIds.has(i.id))

  // Backend sorts most-sourced/most-placed first, but that ignores TMDB
  // confirmation entirely -- an unconfirmed candidate with more sources used
  // to beat a TMDB-confirmed one for the default "keep" pick. Rank by TMDB
  // signal first (corroborated match > uncorroborated match > no signal
  // either way > year mismatch > confirmed-wrong while a sibling matches),
  // falling back to the backend's source/category order within a tier.
  // Corroboration (tmdbIdCounts) is deliberately still read from the WHOLE
  // group, not just the checked subset -- unchecking a sibling doesn't
  // un-corroborate a shared id, that's still real evidence either way.
  const rankTmdbTier = (item: DuplicateGroup['items'][number]) => {
    const trueYear = item.tmdb_id ? tmdbDetails?.[item.tmdb_id]?.year : undefined
    const corroborated = item.tmdb_id != null && (tmdbIdCounts.get(item.tmdb_id) ?? 0) > 1
    const yearMatch = trueYear != null && item.year === trueYear
    const yearMismatch = trueYear != null && item.year !== trueYear
    const noMatchWhileSiblingHas = !item.tmdb_id && group.items.some((o) => o.id !== item.id && o.tmdb_id != null)
    if (yearMatch && corroborated) return 3
    if (yearMatch && !corroborated) return 2
    if (yearMismatch) return 0
    if (noMatchWhileSiblingHas) return -1
    return 1 // no tmdb signal either way -- neutral, defer to source/category order
  }
  // "Keep" is scoped to the checked subset -- an unchecked item can never be
  // the default (or a stale manual) keep pick. Falls back to the full group
  // only in the (unreachable via UI, since unchecking below the last two
  // items disables the checkbox) edge case of zero checked items.
  const keepCandidates = checkedItems.length ? checkedItems : group.items
  const bestDefaultId = keepCandidates.reduce(
    (best, item) => (rankTmdbTier(item) > rankTmdbTier(best) ? item : best),
    keepCandidates[0],
  ).id
  const [keepId, setKeepId] = useState(bestDefaultId)
  const [userPickedKeep, setUserPickedKeep] = useState(false)
  useEffect(() => {
    // Current keep just got unchecked -- it can't stay keep, and a
    // reviewer's earlier manual pick no longer applies to this new subset,
    // so fall back to the best remaining checked candidate and let
    // auto-ranking resume.
    if (!checkedIds.has(keepId)) {
      setKeepId(bestDefaultId)
      setUserPickedKeep(false)
      return
    }
    // tmdbDetails resolves asynchronously after this group first renders;
    // re-rank once it lands, but never override a reviewer's manual pick.
    if (!userPickedKeep) setKeepId(bestDefaultId)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bestDefaultId, userPickedKeep, checkedIds])
  const [previewIds, setPreviewIds] = useState<Set<number>>(new Set())
  const togglePreview = (id: number) => setPreviewIds((prev) => {
    const next = new Set(prev)
    if (next.has(id)) next.delete(id); else next.add(id)
    return next
  })

  // "Flag as wrong content" directly on a duplicate candidate -- real gap:
  // the flag action only lived in the item's full detail view, not
  // reachable from Duplicate Finder itself, exactly where a reviewer
  // actually notices a title doesn't match its content. Local-only
  // "flagged" tracking (this scan's own lightweight item shape doesn't
  // carry flagged_mismatch) -- a full page reload/re-scan will correctly
  // reflect the real server state either way, this is just this-session
  // visual confirmation that the flag went through.
  const [locallyFlaggedIds, setLocallyFlaggedIds] = useState<Set<number>>(new Set())
  const flagDuplicateMismatch = useMutation({
    mutationFn: (v: { item_id: number; reason: string }) =>
      api.post('/vod/flag-mismatch/', { level: contentType, item_id: v.item_id, reason: v.reason }),
    onSuccess: (_data, v) => setLocallyFlaggedIds((prev) => new Set(prev).add(v.item_id)),
  })

  // Identical (non-null) poster art across 2+ candidates is strong
  // confirming evidence they're the same real release, not just a title
  // collision -- a known limitation: same image hosted on two different
  // source servers won't match by URL even if the pixels are identical.
  const posterCounts = new Map<string, number>()
  for (const item of group.items) {
    if (item.poster_url) posterCounts.set(item.poster_url, (posterCounts.get(item.poster_url) ?? 0) + 1)
  }
  const artworkMatches = group.items.some((item) => item.poster_url && (posterCounts.get(item.poster_url) ?? 0) > 1)

  return (
    // bg-card + shadow-sm (both absent before) give each group its own
    // clearly-bounded card against the page background, on top of the
    // wider inter-group gap at the call site -- see that comment for why
    // (two adjacent correct-but-separate groups misread as one, live
    // 2026-09-17). User feedback the same day, after seeing this live: the
    // card boundary alone is unambiguous enough now -- a "Group N of M"
    // text label on top of it was redundant, not a needed fallback.
    <div className="border border-border rounded-lg bg-card shadow-sm px-2.5 py-2 space-y-1.5">
      <div className="flex items-center gap-1.5 flex-wrap">
        {sameTmdbMatch && (
          <span className="text-[10px] font-normal px-1.5 py-0.5 rounded-full bg-blue-500/15 text-blue-400 border border-blue-500/30">
            same TMDB match
          </span>
        )}
        {artworkMatches && (
          <span className="text-[10px] font-normal px-1.5 py-0.5 rounded-full bg-green-500/15 text-green-400 border border-green-500/30">
            matching artwork
          </span>
        )}
      </div>
      {group.items.map((item) => {
        // trueYear is TMDB's own canonical release year for this item's
        // tmdb_id -- undefined while loading, null if the lookup failed, a
        // real year once resolved. Only a real year that equals this
        // item's OWN year field is the "true" match -- sharing the
        // tmdb_id alone just means the TITLE was matched correctly, not
        // that this row's year is.
        const trueYear = item.tmdb_id ? tmdbDetails?.[item.tmdb_id]?.year : undefined
        const isTrueYearMatch = trueYear != null && item.year === trueYear
        const isYearMismatch = trueYear != null && item.year !== trueYear
        // isTrueYearMatch on its own only says THIS candidate's own tmdb_id
        // is self-consistent -- it says nothing about whether any other
        // candidate in the group actually corroborates it. A lone
        // self-consistent id next to a sibling with no id at all (or the
        // sibling just hasn't loaded a poster/other evidence) used to render
        // an unqualified green "true match" that read as a confirmed pairing
        // when it's actually the weakest signal available -- split into
        // three real tiers instead: shared-and-confirmed (green),
        // self-consistent-but-uncorroborated (amber), and no-id-at-all-while-
        // a-sibling-has-one (red, the strongest negative signal short of an
        // actual conflicting id, which never reaches this component at all --
        // see _split_by_tmdb_conflict).
        const isCorroborated = item.tmdb_id != null && (tmdbIdCounts.get(item.tmdb_id) ?? 0) > 1
        const otherHasTmdbId = group.items.some((other) => other.id !== item.id && other.tmdb_id != null)
        const isChecked = checkedIds.has(item.id)
        return (
          <div key={item.id} className={`flex gap-2 ${isChecked ? '' : 'opacity-50'}`}>
            <input
              type="checkbox"
              className="mt-1.5 shrink-0"
              checked={isChecked}
              onChange={() => toggleChecked(item.id)}
              title="Include this candidate in Merge selected / Ignore selected below -- uncheck it to leave it completely untouched instead"
            />
            <PosterThumb url={item.poster_url} item={{ kind: contentType, id: item.id }} className="w-12 h-[72px] object-cover rounded shrink-0" fallback={null} />
            <div className="flex-1 min-w-0">
              <label className={`flex items-center gap-2 ${isChecked ? 'cursor-pointer' : 'cursor-not-allowed'}`}>
                <input
                  type="radio"
                  checked={keepId === item.id}
                  disabled={!isChecked}
                  onChange={() => { setKeepId(item.id); setUserPickedKeep(true) }}
                  title={isChecked ? undefined : 'Unchecked candidates can\'t be the keep pick'}
                />
                <span className={keepId === item.id ? 'font-medium' : ''}>{item.name}{item.year && !item.name.trim().endsWith(`(${item.year})`) ? ` (${item.year})` : ''}</span>
                <span className="text-muted-foreground">
                  {item.source_count} source{item.source_count === 1 ? '' : 's'} · {item.category_count} categor{item.category_count === 1 ? 'y' : 'ies'}
                  {!!item.provider_names.length && <> ({item.provider_names.join(', ')})</>}
                </span>
              </label>
              {!!item.tmdb_id ? (
                <div className="flex items-center gap-1 flex-wrap mt-0.5">
                  <span className="inline-block text-[10px] font-mono px-1.5 py-0.5 rounded-full bg-muted text-muted-foreground border border-border" title={`TMDB id ${item.tmdb_id}`}>
                    TMDB #{item.tmdb_id}
                  </span>
                  {isTrueYearMatch && isCorroborated && (
                    <span className="inline-block text-[10px] font-medium px-1.5 py-0.5 rounded-full bg-green-500/15 text-green-400 border border-green-500/30">
                      true match — TMDB confirms {trueYear}
                    </span>
                  )}
                  {isTrueYearMatch && !isCorroborated && (
                    <span
                      className="inline-block text-[10px] font-medium px-1.5 py-0.5 rounded-full bg-amber-500/15 text-amber-400 border border-amber-500/30"
                      title="This candidate's own TMDB id checks out, but no other candidate in this group shares it -- not cross-confirmed, verify manually"
                    >
                      unconfirmed — TMDB confirms only this candidate ({trueYear})
                    </span>
                  )}
                  {isYearMismatch && (
                    <span className="inline-block text-[10px] font-medium px-1.5 py-0.5 rounded-full bg-red-500/15 text-red-400 border border-red-500/30">
                      year mismatch — TMDB says {trueYear}
                    </span>
                  )}
                </div>
              ) : otherHasTmdbId && (
                <div className="flex items-center gap-1 flex-wrap mt-0.5">
                  <span
                    className="inline-block text-[10px] font-medium px-1.5 py-0.5 rounded-full bg-red-500/15 text-red-400 border border-red-500/30"
                    title="Another candidate in this group has a confirmed TMDB id; this one has none at all -- a real duplicate almost always both match, so this is the biggest reason to doubt the pairing"
                  >
                    no TMDB match — unconfirmed
                  </span>
                </div>
              )}
              <span className="flex items-center gap-2 mt-0.5">
                <button className="text-[11px] text-primary hover:underline" onClick={() => togglePreview(item.id)}>
                  {previewIds.has(item.id) ? 'Hide preview' : 'Preview'}
                </button>
                {locallyFlaggedIds.has(item.id) ? (
                  <span className="text-[11px] text-warning flex items-center gap-0.5"><Flag size={10} fill="currentColor" /> Flagged</span>
                ) : (
                  <FlagMismatchControl
                    isFlagged={false}
                    pending={flagDuplicateMismatch.isPending}
                    onFlag={(reason) => flagDuplicateMismatch.mutate({ item_id: item.id, reason })}
                    onResolve={() => {}}
                  />
                )}
              </span>
              <DuplicateIdentityPicker contentType={contentType} item={item} onSaved={onIdentitySaved} />
              {previewIds.has(item.id) && <DuplicateInlinePreview kind={contentType} itemId={item.id} xcCredentials={xcCredentials} />}
            </div>
          </div>
        )
      })}
      <div className="flex items-center gap-1.5">
        <Button
          size="sm"
          disabled={isPending || checkedItems.length < 2}
          title={checkedItems.length < 2 ? 'Check at least 2 candidates to merge' : undefined}
          onClick={() => onMerge(keepId, checkedItems.filter((i) => i.id !== keepId).map((i) => i.id))}
        >
          {isPending ? <Loader2 size={12} className="animate-spin mr-1" /> : null}
          Merge selected{checkedItems.length < group.items.length ? ` (${checkedItems.length})` : ''}
        </Button>
        <Button
          size="sm"
          variant="outline"
          disabled={isIgnorePending || checkedItems.length < 2}
          title={
            checkedItems.length < 2
              ? 'Check at least 2 candidates to dismiss as not-duplicates'
              : 'Not actually duplicates of each other -- dismiss the checked candidates so this exact pairing stops resurfacing (any unchecked candidate is left untouched)'
          }
          onClick={() => onIgnore(checkedItems.map((i) => i.id))}
        >
          {isIgnorePending ? <Loader2 size={12} className="animate-spin mr-1" /> : null}
          Ignore selected{checkedItems.length < group.items.length ? ` (${checkedItems.length})` : ''}
        </Button>
      </div>
    </div>
  )
}

function MoveMoviePicker({ onPick, onCancel }: { onPick: (movieId: number) => void; onCancel: () => void }) {
  const [q, setQ] = useState('')
  const searchQuery = useQuery<Page<Movie>>({
    queryKey: ['move-movie-search', q],
    queryFn: () => api.get('/vod/movies/', { params: { search: q, limit: 8 } }).then((r) => r.data),
    enabled: q.trim().length > 1,
  })
  return (
    <div className="pl-2 pt-1 space-y-1 border-l-2 border-border">
      <div className="flex items-center gap-1.5">
        <input
          autoFocus
          className={inputCls('flex-1 min-w-32')}
          placeholder="Search movies to move this source to…"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
        <Button size="sm" variant="outline" onClick={onCancel}>Cancel</Button>
      </div>
      {searchQuery.isFetching && <p className="text-muted-foreground">Searching…</p>}
      {searchQuery.data?.items.map((m) => (
        <button key={m.id} className="block w-full text-left hover:text-foreground" onClick={() => onPick(m.id)}>
          {m.name}{m.year ? ` (${m.year})` : ''}
        </button>
      ))}
      {q.trim().length > 1 && searchQuery.data?.items.length === 0 && <p className="text-muted-foreground">No matches.</p>}
    </div>
  )
}

function MoveEpisodePicker({ initialSeason, initialEpisode, initialName, onPick, onCancel }: {
  initialSeason: number
  initialEpisode: number
  initialName: string
  onPick: (v: { targetSeriesId: number; seasonNumber: number; episodeNumber: number; name: string }) => void
  onCancel: () => void
}) {
  const [q, setQ] = useState('')
  const [picked, setPicked] = useState<{ id: number; name: string } | null>(null)
  const [season, setSeason] = useState(String(initialSeason))
  const [episode, setEpisode] = useState(String(initialEpisode))
  const [name, setName] = useState(initialName)
  const searchQuery = useQuery<Page<Series>>({
    queryKey: ['move-series-search', q],
    queryFn: () => api.get('/vod/series/', { params: { search: q, limit: 8 } }).then((r) => r.data),
    enabled: !picked && q.trim().length > 1,
  })
  if (!picked) {
    return (
      <div className="pl-2 pt-1 space-y-1 border-l-2 border-border">
        <div className="flex items-center gap-1.5">
          <input
            autoFocus
            className={inputCls('flex-1 min-w-32')}
            placeholder="Search series to move this episode to…"
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
          <Button size="sm" variant="outline" onClick={onCancel}>Cancel</Button>
        </div>
        {searchQuery.isFetching && <p className="text-muted-foreground">Searching…</p>}
        {searchQuery.data?.items.map((s) => (
          <button key={s.id} className="block w-full text-left hover:text-foreground" onClick={() => setPicked({ id: s.id, name: s.name })}>
            {s.name}{s.year ? ` (${s.year})` : ''}
          </button>
        ))}
        {q.trim().length > 1 && searchQuery.data?.items.length === 0 && <p className="text-muted-foreground">No matches.</p>}
      </div>
    )
  }
  return (
    <div className="pl-2 pt-1 space-y-1 border-l-2 border-border">
      <p>Move to <span className="font-medium text-foreground">{picked.name}</span>:</p>
      <div className="flex items-center gap-1.5 flex-wrap">
        <input className={inputCls('w-16')} type="number" placeholder="Season" value={season} onChange={(e) => setSeason(e.target.value)} />
        <input className={inputCls('w-16')} type="number" placeholder="Episode" value={episode} onChange={(e) => setEpisode(e.target.value)} />
        <input className={inputCls('flex-1 min-w-32')} placeholder="Episode name" value={name} onChange={(e) => setName(e.target.value)} />
        <Button
          size="sm"
          disabled={!season || !episode || !name.trim()}
          onClick={() => onPick({ targetSeriesId: picked.id, seasonNumber: Number(season), episodeNumber: Number(episode), name: name.trim() })}
        >
          Move
        </Button>
        <Button size="sm" variant="outline" onClick={onCancel}>Cancel</Button>
      </div>
    </div>
  )
}

// ── Opt-in downloads (vod_downloader.py) ─────────────────────────────────────
interface DownloadJob {
  id: number; kind: 'movie' | 'episode'; title: string; preset: string
  status: 'queued' | 'running' | 'done' | 'failed' | 'cancelled'
  note: string | null; error: string | null; bytes_done: number; total_bytes: number | null; progress: number
  provider_name: string | null; final_path: string | null; final_size: number | null
  import_status?: 'add' | 'ready' | 'needs_manual' | 'waiting' | 'importing' | 'imported' | 'failed' | 'timed_out' | null
  import_note?: string | null
}
interface DownloadSettings {
  enabled: boolean; output_dir: string; movies_dir: string; shows_dir: string; work_dir: string; audio_languages: string; keep_subtitles: boolean; tmdb_id_in_folder: boolean; reconnect_slow: boolean; default_preset: string; max_concurrent: number; min_free_gb: number
  encoder: string; hw_device: string; encode_threads: number; min_saving_percent: number
  speed_limit_mbps: number; provider_concurrent: number; pause_seconds: number
  window_enabled: boolean; window_start: number; window_end: number
}
interface DownloadStatus {
  settings: DownloadSettings; problem: string | null; ffmpeg: boolean; in_window: boolean
  hardware?: { render_devices: string[]; nvidia: boolean }
  free: { movies: number | null; shows: number | null; movies_path: string; shows_path: string } | null
  counts: Record<string, number>; jobs: DownloadJob[]; presets: { id: string; label: string }[]
}

function dlBytes(n: number | null | undefined): string {
  if (!n) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let i = 0
  let v = n
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++ }
  return `${v.toFixed(v >= 100 || i === 0 ? 0 : 1)} ${units[i]}`
}

function useDownloadStatus(poll = false) {
  return useQuery<DownloadStatus>({
    queryKey: ['vod-downloads'],
    queryFn: () => api.get('/vod/downloads/').then((r) => r.data),
    staleTime: 30000,
    refetchInterval: poll ? (q) => ((q.state.data?.counts.running || q.state.data?.counts.queued) ? 2000 : 15000) : false,
  })
}

function queueResultText(r: { queued: number; already_queued: number; no_source: number; missing: number; truncated: boolean }): string {
  const parts: string[] = []
  if (r.queued) parts.push(`${r.queued} queued`)
  if (r.already_queued) parts.push(`${r.already_queued} already in the queue`)
  if (r.no_source) parts.push(`${r.no_source} skipped (no playable source)`)
  if (r.missing) parts.push(`${r.missing} no longer exist`)
  if (r.truncated) parts.push('stopped at 2,000 for one request, so narrow the selection and queue the rest')
  return (parts.join(', ') || 'Nothing to queue') + '. Progress is under Download Configuration.'
}

// the queue asks first when the user's media server already has some of it
function alreadyInLibraryText(present: { title: string; where: string }[]): string {
  if (present.length === 1) return `Already in your library (${present[0].where}):\n${present[0].title}`
  const lines = present.slice(0, 15).map((p) => `• ${p.title} (${p.where})`)
  if (present.length > 15) lines.push(`…and ${present.length - 15} more`)
  return `${present.length} of these are already in your library:\n${lines.join('\n')}`
}

function useQueueDownload() {
  const qc = useQueryClient()
  const mutation = useMutation({
    mutationFn: (body: Record<string, unknown>) => api.post('/vod/downloads/queue/', body).then((r) => r.data),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ['vod-downloads'] }); notify(queueResultText(r)) },
    onError: (e: any) => notify(e?.response?.data?.detail ?? e?.message ?? 'Could not queue the download.'),
  })
  const mutate = (body: Record<string, unknown>) => {
    api.post('/vod/downloads/library-check/', body)
      .then((r) => {
        const present = (r.data?.present ?? []) as { title: string; where: string }[]
        if (!present.length) mutation.mutate(body)
        else askConfirm(alreadyInLibraryText(present), () => mutation.mutate(body), 'Download anyway')
      })
      .catch(() => mutation.mutate(body))   // the check is a courtesy; never block a download on it
  }
  return { ...mutation, mutate }
}

// One small icon: downloads exactly this movie / episode / source. Hidden while downloads are off.
function DownloadIconButton({ body, title, size = 12 }: { body: Record<string, unknown>; title: string; size?: number }) {
  const status = useDownloadStatus()
  const queue = useQueueDownload()
  if (!status.data?.settings.enabled) return null
  return (
    <button title={title} className="hover:text-foreground disabled:opacity-50" disabled={queue.isPending} onClick={() => queue.mutate(body)}>
      <Download size={size} />
    </button>
  )
}

// Download a whole movie, or a series (all seasons or one), with a re-encode preset and an optional provider preference.
function DownloadMenu({ target, label, providers, seasons }: {
  target: { movie_ids?: number[]; series_ids?: number[] }
  label: string
  providers?: { id: number; name: string }[]
  seasons?: number[]
}) {
  const status = useDownloadStatus()
  const queue = useQueueDownload()
  const [preset, setPreset] = useState('')
  const [providerId, setProviderId] = useState('')
  const [season, setSeason] = useState('')
  const [langs, setLangs] = useState('')
  if (!status.data?.settings.enabled) return null
  const effectivePreset = preset || status.data.settings.default_preset
  return (
    <span className="inline-flex flex-wrap items-center gap-1.5 text-[11px] font-normal">
      <select className={inputCls('text-[11px]')} value={effectivePreset} onChange={(e) => setPreset(e.target.value)} title="Keep the original file, or re-encode it smaller while downloading">
        {status.data.presets.map((p) => (
          <option key={p.id} value={p.id} disabled={p.id !== 'original' && !status.data!.ffmpeg}>{p.label}</option>
        ))}
      </select>
      {providers && providers.length > 1 && (
        <select className={inputCls('text-[11px]')} value={providerId} onChange={(e) => setProviderId(e.target.value)} title="Which provider's copy to prefer. Falls back to the others when it doesn't have a title.">
          <option value="">Any provider (normal order)</option>
          {providers.map((p) => <option key={p.id} value={p.id}>Prefer {p.name}</option>)}
        </select>
      )}
      {seasons && seasons.length > 1 && (
        <select className={inputCls('text-[11px]')} value={season} onChange={(e) => setSeason(e.target.value)}>
          <option value="">All seasons</option>
          {seasons.map((n) => <option key={n} value={n}>Season {n}</option>)}
        </select>
      )}
      <input
        className={inputCls('w-24 text-[11px]')} value={langs} onChange={(e) => setLangs(e.target.value)}
        placeholder={status.data.settings.audio_languages ? `audio: ${status.data.settings.audio_languages}` : 'audio: all'}
        title="Audio languages to keep for this download, for example eng or eng, jpn. Blank follows the setting; 'all' keeps every track."
      />
      <Button
        size="sm" variant="outline" disabled={queue.isPending}
        onClick={() => queue.mutate({
          ...target, preset: effectivePreset, audio_languages: langs.trim() || undefined,
          prefer_provider_id: providerId ? Number(providerId) : undefined,
          season: season ? Number(season) : undefined,
        })}
      >
        {queue.isPending ? <Loader2 size={12} className="animate-spin mr-1" /> : <Download size={12} className="mr-1" />}{label}
      </Button>
    </span>
  )
}

// Download Configuration -> Downloads: settings, the legal note, and the live queue.
// KNM: 2026-11-19 -- one-time, user-started fill of missing episode air dates. The server keeps
// the state (pending / running / done) so the Start button and the prompt never come back.
type AirDateBackfillStatus = {
  state: 'pending' | 'running' | 'done'
  running: boolean
  total: number
  processed: number
  filled: number
  stills_filled?: number
  skipped_no_tmdb_id: number
  errors: number
  started_at: number | null
  finished_at: number | null
}

function useAirDateBackfill() {
  return useQuery<AirDateBackfillStatus>({
    queryKey: ['vod-air-date-backfill'],
    queryFn: () => api.get('/vod/air-date-backfill/').then((r) => r.data),
    refetchInterval: (q) => ((q.state.data as AirDateBackfillStatus | undefined)?.state === 'running' ? 3000 : false),
  })
}

function AirDateBackfillCard() {
  const qc = useQueryClient()
  const q = useAirDateBackfill()
  const start = useMutation({
    mutationFn: () => api.post('/vod/air-date-backfill/start/').then((r) => r.data as AirDateBackfillStatus),
    onSuccess: (data) => qc.setQueryData(['vod-air-date-backfill'], data),
    onError: (e: any) => toast.error(e?.response?.data?.detail ?? e?.message ?? 'Could not start.'),
  })
  const st = q.data
  const pct = st && st.total > 0 ? Math.min(100, Math.round((st.processed / st.total) * 100)) : 0
  const when = (t: number | null) => (t ? new Date(t * 1000).toLocaleString() : '')
  // Running on disk but no live task means the app stopped mid-run; Start simply continues it.
  const interrupted = st?.state === 'running' && !st.running
  return (
    <div id="air-date-backfill-card">
    <SectionCard title="Fill missing episode air dates and images" description="One-time job: add the date and the picture for each episode." icon={<CalendarDays size={14} />}>
      <p className="text-sm text-foreground">
        Apps like Dispatcharr only show when an episode aired, or a picture for it, if we have them. Most of your episodes do not
        have either yet. This job fills them in from the local TMDB library first, and from TMDB only for what is still missing.
        It never contacts your providers, never changes a date or picture that is already saved, and runs in the background, so
        you can keep using the app. You only need to run it once.
      </p>
      {!st && <p className="text-sm text-foreground">Loading...</p>}
      {st && (st.state === 'pending' || interrupted) && (
        <div className="space-y-1.5">
          {interrupted && (
            <p className="text-sm text-foreground">
              This job was interrupted (for example by a restart). Press the button to carry on where it stopped.
              {' '}{st.processed} of {st.total} shows done so far.
            </p>
          )}
          <Button size="sm" disabled={start.isPending} onClick={() => start.mutate()}>
            {start.isPending ? <Loader2 size={12} className="animate-spin" /> : interrupted ? 'Continue' : 'Start'}
          </Button>
        </div>
      )}
      {st && st.state === 'running' && !interrupted && (
        <div className="space-y-1.5">
          <p className="text-sm text-foreground flex items-center gap-1.5">
            <Loader2 size={12} className="animate-spin" /> Running: {st.processed} of {st.total} shows checked, {st.filled} episode dates and {st.stills_filled ?? 0} images added so far ({pct}%).
          </p>
          <div className="h-2 w-full rounded bg-secondary overflow-hidden">
            <div className="h-full bg-primary" style={{ width: `${pct}%` }} />
          </div>
          <p className="text-sm text-foreground">You can leave this page. If the app restarts, it carries on by itself.</p>
        </div>
      )}
      {st && st.state === 'done' && (
        <div className="space-y-1">
          <p className="text-sm text-foreground flex items-center gap-1.5"><CheckCircle2 size={12} /> Finished{st.finished_at ? ` ${when(st.finished_at)}` : ''}.</p>
          <ul className="text-sm text-foreground list-disc pl-5">
            <li>{st.processed} shows checked</li>
            <li>{st.filled} episode air dates added</li>
            <li>{st.stills_filled ?? 0} episode images added</li>
            <li>{st.skipped_no_tmdb_id} shows skipped (no TMDB match, so no date or image source)</li>
            <li>{st.errors} shows had an error and were skipped</li>
          </ul>
        </div>
      )}
    </SectionCard>
    </div>
  )
}

function AirDateBackfillPrompt({ onGo }: { onGo: () => void }) {
  const q = useAirDateBackfill()
  const [dismissed, setDismissed] = useState(false)
  // Only while the job has never been started; "Not now" hides it for this visit only.
  if (dismissed || q.data?.state !== 'pending') return null
  return (
    <div className="rounded-md border border-primary/60 bg-card p-3 flex flex-wrap items-center gap-3">
      <p className="text-sm text-foreground flex-1 min-w-[16rem]">
        New: most episodes have no air date or picture yet, so Dispatcharr and other apps cannot show them. You can fill them in once, in the background,
        from the Configuration page.
      </p>
      <Button size="sm" onClick={onGo}>Go to Configuration</Button>
      <Button size="sm" variant="outline" onClick={() => setDismissed(true)}>Not now</Button>
    </div>
  )
}

function DownloadsCard() {
  const qc = useQueryClient()
  const status = useDownloadStatus(true)
  const [draft, setDraft] = useState<DownloadSettings | null>(null)
  const [ack, setAck] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [encTest, setEncTest] = useState<{ ok: boolean; message: string } | null>(null)
  useEffect(() => { if (status.data && !draft) setDraft(status.data.settings) }, [status.data, draft])
  const errText = (e: any) => e?.response?.data?.detail ?? e?.message ?? 'Request failed.'
  const refresh = () => qc.invalidateQueries({ queryKey: ['vod-downloads'] })
  const save = useMutation({
    mutationFn: (d: DownloadSettings) => api.post('/vod/downloads/settings/', d),
    onSuccess: () => { setError(null); refresh() },
    onError: (e: any) => setError(errText(e)),
  })
  const testEncoder = useMutation({
    mutationFn: (d: DownloadSettings) => api.post('/vod/downloads/test-encoder/', { encoder: d.encoder, hw_device: d.hw_device }).then((r) => r.data as { ok: boolean; message: string }),
    onMutate: () => setEncTest(null),
    onSuccess: (r) => setEncTest(r),
    onError: (e: any) => setEncTest({ ok: false, message: errText(e) }),
  })
  const cancelJobs = useMutation({ mutationFn: (ids: number[] | null) => api.post('/vod/downloads/cancel/', { job_ids: ids }), onSuccess: refresh })
  const retryJob = useMutation({ mutationFn: (id: number) => api.post(`/vod/downloads/${id}/retry/`), onSuccess: refresh })
  const clearJobs = useMutation({
    mutationFn: (body?: { job_ids?: number[]; failed_only?: boolean; force?: boolean }) => api.post('/vod/downloads/clear/', body ?? {}).then((r) => r.data as { cleared: number; kept: number }),
    onSuccess: (r) => { refresh(); if (r.kept) toast.info(`${r.kept} kept: library import still pending`) },
  })
  const retryImport = useMutation({ mutationFn: (id: number) => api.post(`/vod/downloads/${id}/retry-import/`), onSuccess: refresh, onError: (e: any) => toast.error(errText(e)) })
  // hands the finished file to the browser you are using (a phone, say) through a short-lived link
  const saveToDevice = useMutation({
    mutationFn: (id: number) => api.post(`/vod/downloads/${id}/link/`).then((r) => r.data.url as string),
    onSuccess: (url) => { window.location.assign(url) },
    onError: (e: any) => notify(errText(e)),
  })

  const data = status.data
  const wasEnabled = !!data?.settings.enabled
  const needsAck = !!draft?.enabled && !wasEnabled && !ack
  const counts = data?.counts ?? {}
  const active = (counts.running ?? 0) + (counts.queued ?? 0)
  const statusColor: Record<string, string> = { running: 'text-primary', queued: 'text-muted-foreground', done: 'text-emerald-500', failed: 'text-destructive', cancelled: 'text-muted-foreground' }

  return (
    <SectionCard title="Downloads (save files to your library)" description="Manage downloads and save completed files to your library." icon={<Download size={14} />}>
      <p className="text-xs text-muted-foreground">
        Off by default. Turn this on to save movies and episodes from your providers as real files in a folder, named the way
        Emby, Jellyfin and Plex expect (<code>Movies/Title (Year) [tmdbid-N]/…</code>, <code>Shows/Show (Year) [tmdbid-N]/Season NN/…</code>; the TMDB id tag can be turned off).
        You pick the source (or let failover choose) and can re-encode to a smaller file while downloading. Downloads respect each
        provider's connection limit and wait their turn behind live viewers.
      </p>
      <p className="text-xs text-muted-foreground">
        Only keep copies of content you have the right to keep. Your provider's terms, and the law where you live, may limit
        saving streams, and that is your responsibility. This feature never runs unless you turn it on here.
      </p>
      {draft && (
        <div className="space-y-2 text-xs">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5">
            <label className="flex items-center gap-1 font-medium">
              <input type="checkbox" checked={draft.enabled} onChange={(e) => setDraft({ ...draft, enabled: e.target.checked })} />
              Enable downloads
            </label>
            <input className={inputCls('w-72')} placeholder="Download folder inside this container, e.g. /downloads" title="Files go in Movies/ and Shows/ inside this folder, unless you set separate folders below." value={draft.output_dir} onChange={(e) => setDraft({ ...draft, output_dir: e.target.value })} />
            <label className="flex items-center gap-1">Default
              <select className={inputCls()} value={draft.default_preset} onChange={(e) => setDraft({ ...draft, default_preset: e.target.value })}>
                {(data?.presets ?? []).map((p) => <option key={p.id} value={p.id} disabled={p.id !== 'original' && !data?.ffmpeg}>{p.label}</option>)}
              </select>
            </label>
            <label className="flex items-center gap-1" title="How many downloads run at once. Each provider still only gets one at a time, and re-encoding uses a lot of CPU.">
              At once
              <input className={inputCls('w-12')} type="number" min={1} max={4} value={draft.max_concurrent} onChange={(e) => setDraft({ ...draft, max_concurrent: Math.min(4, Math.max(1, Number(e.target.value) || 1)) })} />
            </label>
            <label className="flex items-center gap-1" title="A download stops, and none start, when the folder would drop below this much free space.">
              Keep free
              <input className={inputCls('w-14')} type="number" min={0} value={draft.min_free_gb} onChange={(e) => setDraft({ ...draft, min_free_gb: Math.max(0, Number(e.target.value) || 0) })} />
              GB
            </label>
          </div>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
            <span className="font-medium">Separate folders (optional)</span>
            <input className={inputCls('w-60')} placeholder="Movies folder, e.g. /downloads/movies" title="Movies are saved straight into this folder (Title (Year)/Title (Year).ext), instead of the download folder's Movies subfolder." value={draft.movies_dir} onChange={(e) => setDraft({ ...draft, movies_dir: e.target.value })} />
            <input className={inputCls('w-60')} placeholder="TV shows folder, e.g. /downloads/tv" title="Episodes are saved straight into this folder (Show (Year)/Season NN/…), instead of the download folder's Shows subfolder." value={draft.shows_dir} onChange={(e) => setDraft({ ...draft, shows_dir: e.target.value })} />
            <label className="flex items-center gap-1" title="Adds the TMDB id to movie and show folder names, e.g. Title (Year) [tmdbid-603]. Emby, Jellyfin and Plex use it to match the right title. Off = just Title (Year). File names never include it.">
              <input type="checkbox" checked={draft.tmdb_id_in_folder} onChange={(e) => setDraft({ ...draft, tmdb_id_in_folder: e.target.checked })} />
              TMDB id in folder names
            </label>
            <span className="basis-full text-muted-foreground">Leave these blank to use <code>Movies/</code> and <code>Shows/</code> inside the download folder. Set both and the download folder becomes optional.</span>
          </div>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
            <span className="font-medium">Processing folder (optional)</span>
            <input className={inputCls('w-72')} placeholder="e.g. /downloads/processing (a fast local disk is best)" title="Downloads and re-encodes happen here; only the finished, checked file is moved into the library." value={draft.work_dir} onChange={(e) => setDraft({ ...draft, work_dir: e.target.value })} />
            <span className="basis-full text-muted-foreground">Unfinished files live here and move into the library only when complete and verified, so a media server or Tdarr never sees a partial file. Blank = a hidden <code>.processing</code> folder inside each library folder. A re-encode needs room here for the original plus the new file.</span>
          </div>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
            <span className="font-medium">Languages</span>
            <label className="flex items-center gap-1" title="Audio languages to keep, e.g. eng or eng, jpn. Blank keeps every track as it is. Tracks with no language tag are always kept, and if nothing matches all audio is kept so a file is never silent.">
              Keep audio
              <input className={inputCls('w-40')} placeholder="all (or eng, jpn)" value={draft.audio_languages} onChange={(e) => setDraft({ ...draft, audio_languages: e.target.value })} />
            </label>
            <label className="flex items-center gap-1" title="Keep subtitles (in the same languages when a language is set). Off drops them whenever a file is re-encoded or trimmed.">
              <input type="checkbox" checked={draft.keep_subtitles} onChange={(e) => setDraft({ ...draft, keep_subtitles: e.target.checked })} />
              Keep subtitles
            </label>
            <span className="basis-full text-muted-foreground">A language list also trims <b>Original file</b> downloads (other audio tracks are removed without re-encoding; the file is saved as .mkv). With the list blank, originals are saved untouched. Each download can override it.</span>
          </div>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
            <span className="font-medium">Re-encoding</span>
            <label className="flex items-center gap-1" title="Software uses the CPU and works everywhere. The GPU options need the GPU shared with the container (see the User Guide). If a GPU encode fails the download falls back to the CPU.">
              Encoder
              <select className={inputCls('w-56')} value={draft.encoder} onChange={(e) => { setDraft({ ...draft, encoder: e.target.value }); setEncTest(null) }}>
                <option value="software">Software (CPU)</option>
                <option value="auto">Automatic (GPU if present)</option>
                <option value="vaapi">VAAPI (Intel / AMD GPU)</option>
                <option value="qsv">Intel Quick Sync (QSV)</option>
                <option value="nvenc">NVIDIA NVENC</option>
              </select>
            </label>
            {(draft.encoder === 'vaapi' || draft.encoder === 'qsv' || draft.encoder === 'auto') && (
              <label className="flex items-center gap-1" title="The GPU's render device inside the container. Blank = the first /dev/dri/renderD* found.">
                GPU device
                <input className={inputCls('w-48')} placeholder="/dev/dri/renderD128 (auto)" value={draft.hw_device} onChange={(e) => setDraft({ ...draft, hw_device: e.target.value })} />
              </label>
            )}
            {draft.encoder === 'software' && (
              <label className="flex items-center gap-1" title="Limit how many CPU threads one re-encode may use so the rest of the server stays responsive. 0 = let ffmpeg decide.">
                CPU threads
                <input className={inputCls('w-14')} type="number" min={0} max={64} value={draft.encode_threads} onChange={(e) => setDraft({ ...draft, encode_threads: Math.max(0, Number(e.target.value) || 0) })} />
                (0 = all)
              </label>
            )}
            {draft.encoder !== 'software' && (
              <button className="px-2 py-0.5 rounded border border-border hover:bg-accent disabled:opacity-50" disabled={testEncoder.isPending} onClick={() => testEncoder.mutate(draft)}>
                {testEncoder.isPending ? 'Testing…' : 'Test encoder'}
              </button>
            )}
            {encTest && <span className={encTest.ok ? 'text-emerald-500' : 'text-destructive'}>{encTest.message}</span>}
            <label className="flex items-center gap-1" title="After a re-encode, if the new file is not at least this much smaller than the downloaded original, the original is kept instead. Not used when other-language tracks were removed. 0 = always keep the re-encode.">
              Keep the original unless it shrinks by
              <input className={inputCls('w-14')} type="number" min={0} max={90} value={draft.min_saving_percent} onChange={(e) => setDraft({ ...draft, min_saving_percent: Math.min(90, Math.max(0, Number(e.target.value) || 0)) })} />
              % (0 = off)
            </label>
            <span className="basis-full text-muted-foreground">
              {data?.hardware && (data.hardware.render_devices.length || data.hardware.nvidia)
                ? `GPU access found in this container: ${[...data.hardware.render_devices, ...(data.hardware.nvidia ? ['NVIDIA'] : [])].join(', ')}. `
                : 'No GPU is shared with this container, so re-encoding uses the CPU. '}
              The test uses what you chose above; remember to save.
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 border-t border-border/50 pt-2">
            <span className="font-medium">Pacing defaults</span>
            <label className="flex items-center gap-1" title="Caps how fast one download pulls from a provider. 0 = no cap. Some providers flag accounts that pull at full speed; others don't mind.">
              Speed cap
              <input className={inputCls('w-14')} type="number" min={0} value={draft.speed_limit_mbps} onChange={(e) => setDraft({ ...draft, speed_limit_mbps: Math.max(0, Number(e.target.value) || 0) })} />
              Mbit/s (0 = none)
            </label>
            <label className="flex items-center gap-1" title="How many downloads may run at once from the same provider. Needs the provider's own connection limit to allow it.">
              At once per provider
              <input className={inputCls('w-12')} type="number" min={1} max={4} value={draft.provider_concurrent} onChange={(e) => setDraft({ ...draft, provider_concurrent: Math.min(4, Math.max(1, Number(e.target.value) || 1)) })} />
            </label>
            <label className="flex items-center gap-1" title="Provider speeds can swing 10x from one connection to the next. When a large download has crawled for about 30 seconds, drop it and carry on from the same byte on a fresh connection (up to 4 times per file). Never done when you set a speed cap, or if the provider cannot resume.">
              <input type="checkbox" checked={draft.reconnect_slow} onChange={(e) => setDraft({ ...draft, reconnect_slow: e.target.checked })} />
              Reconnect when slow
            </label>
            <label className="flex items-center gap-1" title="Rest between two downloads from the same provider.">
              Pause between
              <input className={inputCls('w-14')} type="number" min={0} value={draft.pause_seconds} onChange={(e) => setDraft({ ...draft, pause_seconds: Math.max(0, Number(e.target.value) || 0) })} />
              sec
            </label>
            <label className="flex items-center gap-1" title="Only START downloads inside this window (this server's local time). Running ones finish.">
              <input type="checkbox" checked={draft.window_enabled} onChange={(e) => setDraft({ ...draft, window_enabled: e.target.checked })} />
              Only between
              <input className={inputCls('w-12')} type="number" min={0} max={23} disabled={!draft.window_enabled} value={draft.window_start} onChange={(e) => setDraft({ ...draft, window_start: Math.min(23, Math.max(0, Number(e.target.value) || 0)) })} />
              and
              <input className={inputCls('w-12')} type="number" min={0} max={23} disabled={!draft.window_enabled} value={draft.window_end} onChange={(e) => setDraft({ ...draft, window_end: Math.min(23, Math.max(0, Number(e.target.value) || 0)) })} />
              o'clock
            </label>
            <span className="basis-full text-muted-foreground">
              Each provider can override these (Providers → Downloads). If a provider answers "slow down" (HTTP 429, 458, 509, 403) the download waits and retries with a growing delay on its own.
            </span>
          </div>
          {draft.enabled && !wasEnabled && (
            <label className="flex items-start gap-1.5 text-muted-foreground">
              <input type="checkbox" className="mt-0.5" checked={ack} onChange={(e) => setAck(e.target.checked)} />
              I understand I'm responsible for having the right to keep copies of what I download.
            </label>
          )}
          <div className="flex flex-wrap items-center gap-1.5">
            <Button size="sm" disabled={save.isPending || needsAck} onClick={() => save.mutate(draft)}>
              {save.isPending ? <Loader2 size={12} className="animate-spin" /> : 'Save settings'}
            </Button>
            {data?.free && (data.free.movies_path === data.free.shows_path || data.free.movies === data.free.shows
              ? <span className="text-muted-foreground">{dlBytes(data.free.movies)} free</span>
              : <span className="text-muted-foreground">{dlBytes(data.free.movies)} free for movies, {dlBytes(data.free.shows)} free for TV shows</span>)}
            {data && !data.ffmpeg && <span className="text-destructive">ffmpeg isn't available here, so only "Original file" downloads work.</span>}
          </div>
          {error && <p className="text-destructive">{error}</p>}
          {!error && data?.problem && <p className="text-destructive">{data.problem}</p>}
        </div>
      )}

      {wasEnabled && data && (
        <div className="space-y-1.5 text-xs">
          <div className="flex flex-wrap items-center gap-2 pt-1">
            <p className="font-medium">Queue</p>
            <span className="text-muted-foreground">
              {counts.running ?? 0} running, {counts.queued ?? 0} waiting, {counts.done ?? 0} done{counts.failed ? `, ${counts.failed} failed` : ''}
            </span>
            {active > 0 && <Button size="sm" variant="outline" disabled={cancelJobs.isPending} onClick={() => askConfirm(`Cancel all ${active} queued and running downloads? Partial files are removed.`, () => cancelJobs.mutate(null))}>Cancel all</Button>}
            {data.jobs.some((j) => ['done', 'failed', 'cancelled'].includes(j.status)) && <Button size="sm" variant="outline" disabled={clearJobs.isPending} onClick={() => clearJobs.mutate(undefined)}>Clear finished</Button>}
            {data.jobs.some((j) => j.status === 'failed' || j.status === 'cancelled') && <Button size="sm" variant="outline" disabled={clearJobs.isPending} onClick={() => clearJobs.mutate({ failed_only: true })}>Clear failed</Button>}
          </div>
          {!data.in_window && <p className="text-muted-foreground">Outside the download window: queued items start at {data.settings.window_start}:00.</p>}
          {data.jobs.length === 0 && <p className="text-muted-foreground">Nothing queued yet. Use the download button on a movie, an episode, or a source, or select titles and choose Download selected.</p>}
          {data.jobs.length > 0 && (
            <table className="w-full">
              <tbody>
                {data.jobs.map((j) => (
                  <tr key={j.id} className="border-t border-border/50 align-top">
                    <td className="py-1 pr-2">
                      <div className="break-words">{j.title}</div>
                      {(j.error || j.note) && <div className={j.error ? 'text-destructive text-[11px]' : 'text-muted-foreground text-[11px]'}>{j.error ?? j.note}</div>}
                    </td>
                    <td className="py-1 pr-2 whitespace-nowrap text-muted-foreground">{j.preset === 'original' ? 'original' : j.preset.replace('_', ' ')}</td>
                    <td className={`py-1 pr-2 ${j.import_status ? 'min-w-36' : 'w-36'}`}>
                      {j.status === 'running' && (
                        <div className="h-1.5 rounded bg-border overflow-hidden"><div className={`h-full bg-primary ${j.total_bytes ? '' : 'animate-pulse opacity-50'}`} style={{ width: j.total_bytes ? `${Math.round(j.progress * 100)}%` : '100%' }} /></div>
                      )}
                      <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                      <span className={statusColor[j.status]}>
                        {j.status === 'running' ? `${j.total_bytes ? `${Math.round(j.progress * 100)}%` : 'size unknown'} · ${dlBytes(j.bytes_done)}${j.provider_name ? ` · ${j.provider_name}` : ''}` : j.status === 'done' ? `done · ${dlBytes(j.final_size)}` : j.status}
                      </span>
                      <ImportChip job={j} />
                      </div>
                    </td>
                    <td className="py-1 whitespace-nowrap text-right">
                      {(j.status === 'queued' || j.status === 'running') && <button className="text-muted-foreground hover:text-destructive" title="Cancel" onClick={() => cancelJobs.mutate([j.id])}><X size={12} /></button>}
                      {j.status === 'done' && <button className="text-muted-foreground hover:text-foreground disabled:opacity-50" title="Save this file to the device you are using" disabled={saveToDevice.isPending} onClick={() => saveToDevice.mutate(j.id)}><Download size={12} /></button>}
                      {(j.status === 'failed' || j.status === 'cancelled') && <button className="text-muted-foreground hover:text-foreground" title="Try again" onClick={() => retryJob.mutate(j.id)}><RotateCcw size={12} /></button>}
                      {(j.import_status === 'failed' || j.import_status === 'timed_out') && <button className="ml-1.5 px-1 rounded border border-border text-[10px] hover:bg-accent disabled:opacity-50" title="Look for the finished file again and re-run the import" disabled={retryImport.isPending} onClick={() => retryImport.mutate(j.id)}>Retry import</button>}
                      {['done', 'failed', 'cancelled'].includes(j.status) && (importPending(j)
                        ? <button className="ml-1.5 text-muted-foreground hover:text-destructive disabled:opacity-50" title="Remove anyway: Radarr/Sonarr stop being watched for this file (the downloaded file is kept)" disabled={clearJobs.isPending} onClick={() => askConfirm(`"${j.title}" is still waiting on its library import. Remove it from the list anyway? The downloaded file is kept, but VOD Manager stops tracking the import.`, () => clearJobs.mutate({ job_ids: [j.id], force: true }), 'Remove anyway')}><Trash2 size={12} /></button>
                        : <button className="ml-1.5 text-muted-foreground hover:text-destructive disabled:opacity-50" title="Remove from the list (the downloaded file is kept)" disabled={clearJobs.isPending} onClick={() => clearJobs.mutate({ job_ids: [j.id] })}><Trash2 size={12} /></button>)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <p className="text-muted-foreground">
            Mount the download folder(s) into this container and into your media server, then add the movies and TV shows folders as
            libraries. Use a different folder from the .strm export so titles don't appear twice.
          </p>
        </div>
      )}
    </SectionCard>
  )
}

// ── Library handoff: finished downloads go to Radarr/Sonarr (arr_handoff.py) ──
type ArrKind = 'radarr' | 'sonarr'
interface HandoffSettings {
  radarr_url: string; sonarr_url: string; radarr_has_key: boolean; sonarr_has_key: boolean
  movies_finished_dir: string; shows_finished_dir: string; movies_arr_dir: string; shows_arr_dir: string
  radarr_root: string; radarr_profile_id: number; sonarr_root: string; sonarr_profile_id: number
  new_show_monitor: 'future' | 'none'; new_movie_monitor: 'unmonitored' | 'monitored'
  stall_hours: number[]; fail_hours: number
}
interface ArrProbe { version: string | null; root_folders: { id: number; path: string }[]; profiles: { id: number; name: string }[] }

// same lime as the queue's "In library" chip; label says which server/library has it
const IN_LIBRARY_CLS = 'border-lime-500/40 bg-lime-500/15 text-lime-500'
function InLibraryBadge({ where }: { where?: string | null }) {
  if (!where) return null
  return <span title={`Already in your library (${where})`} className={`inline-flex items-center rounded border px-1.5 py-px text-[10px] font-semibold leading-tight whitespace-nowrap ${IN_LIBRARY_CLS}`}>In Library</span>
}

// trailer_key (from the provider catalog or TMDB, a YouTube id) was only served to XC clients;
// a red ▶ on the card plays it in an embedded YouTube player.
function TrailerBadge({ trailerKey, title, className = '' }: { trailerKey?: string | null; title: string; className?: string }) {
  const [open, setOpen] = useState(false)
  if (!trailerKey) return null
  return (
    <>
      <button
        title="Watch trailer"
        className={`z-10 rounded bg-black/75 px-[7px] py-[3px] text-[0.85rem] leading-none text-red-500 hover:bg-black/90 ${className}`}
        onClick={(e) => { e.stopPropagation(); setOpen(true) }}
      >
        &#9654;
      </button>
      {open && (
        <Modal onClose={() => setOpen(false)} maxWidth="max-w-4xl">
          <div className="px-4 py-2.5 border-b border-border text-sm font-bold truncate pr-10">{title} — Trailer</div>
          <iframe
            src={`https://www.youtube.com/embed/${encodeURIComponent(trailerKey)}?autoplay=1`}
            title={`${title} trailer`}
            className="w-full aspect-video bg-black"
            allow="autoplay; encrypted-media; picture-in-picture"
            allowFullScreen
          />
        </Modal>
      )}
    </>
  )
}

// import still in progress: the row stays so the watcher can finish (vod_db.PENDING_IMPORT_STATUSES);
// a failed/cancelled download never reaches the library, so its handoff state doesn't count
const PENDING_IMPORT = ['add', 'ready', 'waiting', 'importing']
const importPending = (j: DownloadJob) => j.status === 'done' && PENDING_IMPORT.includes(j.import_status ?? '')

function ImportChip({ job }: { job: DownloadJob }) {
  const app = job.kind === 'movie' ? 'Radarr' : 'Sonarr'
  const chip: Record<string, [string, string]> = {
    needs_manual: [`Add to ${app} manually`, 'border-amber-500/40 bg-amber-500/10 text-amber-500'],
    waiting: ['Waiting for encoder', 'border-sky-500/50 bg-sky-500/15 text-sky-600 dark:text-sky-300'],
    importing: [`Importing into ${app}`, 'border-primary/40 bg-primary/10 text-primary'],
    imported: ['In library', 'border-lime-500/40 bg-lime-500/15 text-lime-500'],
    failed: ['Import failed', 'border-destructive/40 bg-destructive/10 text-destructive'],
    timed_out: ['Import timed out', 'border-destructive/40 bg-destructive/10 text-destructive'],
  }
  const hit = job.import_status && job.status !== 'failed' && job.status !== 'cancelled' ? chip[job.import_status] : undefined
  if (!hit) return null
  return <span className={`inline-block whitespace-nowrap rounded border px-1.5 py-px text-[11px] font-medium ${hit[1]}`} title={job.import_note ?? undefined}>{hit[0]}</span>
}

// hover/focus help for the handoff folder rows -- native title tips were too terse and the
// arr-folder row got filled with library root folders
function HelpTip({ children, label }: { children: React.ReactNode; label: string }) {
  return (
    <span className="group relative inline-flex align-middle" tabIndex={0} aria-label={label}>
      <Info size={13} className="text-muted-foreground group-hover:text-foreground cursor-help" />
      <span role="tooltip" className="pointer-events-none absolute left-0 top-5 z-50 hidden w-80 space-y-1.5 rounded-md border border-border bg-card p-2.5 text-xs font-normal leading-snug text-foreground shadow-lg group-hover:block group-focus:block">
        {children}
      </span>
    </span>
  )
}

const trimSlash = (p: string) => p.trim().replace(/[/\\]+$/, '')

function HandoffCard() {
  const qc = useQueryClient()
  const query = useQuery<HandoffSettings>({ queryKey: ['vod-handoff'], queryFn: () => api.get('/vod/handoff/settings/').then((r) => r.data) })
  const [draft, setDraft] = useState<HandoffSettings | null>(null)
  const [keys, setKeys] = useState<Record<ArrKind, string>>({ radarr: '', sonarr: '' })
  const [probe, setProbe] = useState<Partial<Record<ArrKind, ArrProbe>>>({})
  const [testMsg, setTestMsg] = useState<Partial<Record<ArrKind, { ok: boolean; text: string }>>>({})
  const [error, setError] = useState<string | null>(null)
  useEffect(() => { if (query.data && !draft) setDraft(query.data) }, [query.data, draft])
  const errText = (e: any) => e?.response?.data?.detail ?? e?.message ?? 'Request failed.'
  const save = useMutation({
    mutationFn: (d: HandoffSettings) => api.post('/vod/handoff/settings/', { ...d, radarr_api_key: keys.radarr, sonarr_api_key: keys.sonarr }).then((r) => r.data as HandoffSettings),
    onSuccess: (saved) => { setError(null); setDraft(saved); setKeys({ radarr: '', sonarr: '' }); qc.setQueryData(['vod-handoff'], saved); toast.success('Library handoff saved') },
    onError: (e: any) => setError(errText(e)),
  })
  const test = useMutation({
    mutationFn: (kind: ArrKind) => api.post(`/vod/handoff/test/${kind}`, { url: draft?.[`${kind}_url`] ?? '', api_key: keys[kind] }).then((r) => ({ kind, data: r.data as ArrProbe })),
    onSuccess: ({ kind, data }) => {
      setProbe((p) => ({ ...p, [kind]: data }))
      setTestMsg((m) => ({ ...m, [kind]: { ok: true, text: `Connected${data.version ? ` (v${data.version})` : ''}` } }))
    },
    onError: (e: any, kind) => setTestMsg((m) => ({ ...m, [kind]: { ok: false, text: errText(e) } })),
  })
  if (!draft) return null
  const set = (patch: Partial<HandoffSettings>) => setDraft({ ...draft, ...patch })
  // catch the "library root folder in the arr-folder box" mistake before saving; the server rejects it too
  const onSave = () => {
    for (const [dir, root, app] of [[draft.movies_arr_dir, draft.radarr_root, 'Radarr'], [draft.shows_arr_dir, draft.sonarr_root, 'Sonarr']]) {
      const d = trimSlash(dir)
      if (d && d === trimSlash(root)) {
        const text = `"${d}" is the ${app} root folder (where your library lives), not the finished folder. Enter the folder where finished files appear, as ${app} sees it, or leave it blank if ${app} sees the same path.`
        setError(text)
        toast.error(text)
        return
      }
    }
    save.mutate(draft)
  }

  const appBlock = (kind: ArrKind) => {
    const name = kind === 'radarr' ? 'Radarr' : 'Sonarr'
    const p = probe[kind]
    const root = draft[`${kind}_root`]
    const profileId = draft[`${kind}_profile_id`]
    const roots = p?.root_folders.map((r) => r.path) ?? (root ? [root] : [])
    const profiles = p?.profiles ?? (profileId ? [{ id: profileId, name: `Profile #${profileId}` }] : [])
    const msg = testMsg[kind]
    return (
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <span className="font-medium w-14">{name}</span>
        <input className={inputCls('w-56')} placeholder={`http://host:${kind === 'radarr' ? 7878 : 8989}`} value={draft[`${kind}_url`]} onChange={(e) => set({ [`${kind}_url`]: e.target.value } as Partial<HandoffSettings>)} />
        <input className={inputCls('w-56')} type="password" autoComplete="off" placeholder={draft[`${kind}_has_key`] ? 'API key (saved)' : 'API key'} title={`Settings → General → API Key in ${name}. Leave blank to keep the saved key.`} value={keys[kind]} onChange={(e) => setKeys({ ...keys, [kind]: e.target.value })} />
        <button className="px-2 py-0.5 rounded border border-border hover:bg-accent disabled:opacity-50" disabled={test.isPending} onClick={() => test.mutate(kind)}>
          {test.isPending && test.variables === kind ? 'Testing…' : 'Test'}
        </button>
        {msg && <span className={msg.ok ? 'text-emerald-500' : 'text-destructive'}>{msg.text}</span>}
        <label className="flex items-center gap-1" title={`The ${name} root folder new ${kind === 'radarr' ? 'movies' : 'shows'} are added under. Press Test to load the list.`}>
          Root folder
          <select className={inputCls('w-48')} value={root} onChange={(e) => set({ [`${kind}_root`]: e.target.value } as Partial<HandoffSettings>)}>
            <option value="">{roots.length ? 'Choose…' : 'Press Test first'}</option>
            {roots.map((r) => <option key={r} value={r}>{r}</option>)}
          </select>
        </label>
        <label className="flex items-center gap-1" title={`The quality profile ${name} gives titles it adds.`}>
          Profile
          <select className={inputCls('w-40')} value={profileId || ''} onChange={(e) => set({ [`${kind}_profile_id`]: Number(e.target.value) || 0 } as Partial<HandoffSettings>)}>
            <option value="">{profiles.length ? 'Choose…' : 'Press Test first'}</option>
            {profiles.map((pr) => <option key={pr.id} value={pr.id}>{pr.name}</option>)}
          </select>
        </label>
      </div>
    )
  }

  const hour = (value: number, onChange: (v: number) => void, title: string) => (
    <input className={inputCls('w-14')} type="number" min={0.5} step={0.5} title={title} value={value} onChange={(e) => onChange(Number(e.target.value) || 0)} />
  )

  return (
    <SectionCard title="Library handoff (Radarr / Sonarr)" description="Send completed downloads to Radarr or Sonarr." icon={<ArrowRightLeft size={14} />}>
      <p className="text-xs text-muted-foreground">
        Optional. When a download finishes, vod-manager waits for the file to appear in the finished folder (straight away, or after an
        encoder such as Tdarr is done with it) and asks Radarr or Sonarr to import it, so it lands in your library with their naming and
        your media server is told. Titles they don't have yet are added when you queue the download. Nothing is ever searched for:
        new movies are added unmonitored, new shows watch future episodes only.
      </p>
      <div className="space-y-2 text-xs">
        {appBlock('radarr')}
        {appBlock('sonarr')}
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 border-t border-border/50 pt-2">
          <span className="font-medium inline-flex items-center gap-1">
            Finished folders
            <HelpTip label="About finished folders">
              <p>Where a finished download shows up <b>as vod-manager sees it</b>. vod-manager watches this folder and, once the file is there, asks Radarr/Sonarr to import it.</p>
              <p>If an encoder such as Tdarr writes its output somewhere else, enter that output folder. Leave blank if there's no encoder: the download folder is used.</p>
              <p>Example: <code>/media/finished/movies</code></p>
              <p>This is <b>not</b> your library (root) folder like <code>/media/Movies</code>. Radarr/Sonarr move the file there themselves.</p>
            </HelpTip>
          </span>
          <input className={inputCls('w-60')} placeholder="Movies (blank = download folder)" title="Where finished movies appear, with the same Title (Year)/ folders as the download. Blank = the download folder (no encoder in between)." value={draft.movies_finished_dir} onChange={(e) => set({ movies_finished_dir: e.target.value })} />
          <input className={inputCls('w-60')} placeholder="TV shows (blank = download folder)" title="Where finished episodes appear. Blank = the download folder." value={draft.shows_finished_dir} onChange={(e) => set({ shows_finished_dir: e.target.value })} />
        </div>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
          <span className="font-medium inline-flex items-center gap-1">
            Finished folders as Radarr/Sonarr see them
            <HelpTip label="About finished folders as Radarr/Sonarr see them">
              <p>The <b>same finished folders as the row above</b>, written the way the Radarr and Sonarr containers see them. vod-manager uses this path when it tells them where to import from.</p>
              <p>Only needed when Radarr/Sonarr mount the share at a different path than vod-manager. <b>Leave blank if the paths are the same</b> (most setups).</p>
              <p>Example: vod-manager sees <code>/downloads/finished/movies</code> but Radarr sees it as <code>/media/finished/movies</code>, so enter <code>/media/finished/movies</code>.</p>
              <p>This is <b>not</b> the Radarr/Sonarr library or root folder (for example <code>/media/Movies</code>). Pointing it there makes the import fail.</p>
            </HelpTip>
          </span>
          <input className={inputCls('w-60')} placeholder="Movies (blank = same as above)" title="Only needed when Radarr mounts the finished movies folder at a different path. Blank = same path. Not the Radarr root folder." value={draft.movies_arr_dir} onChange={(e) => set({ movies_arr_dir: e.target.value })} />
          <input className={inputCls('w-60')} placeholder="TV shows (blank = same as above)" title="Only needed when Sonarr mounts the finished shows folder at a different path. Blank = same path. Not the Sonarr root folder." value={draft.shows_arr_dir} onChange={(e) => set({ shows_arr_dir: e.target.value })} />
        </div>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5">
          <label className="flex items-center gap-1">New shows
            <select className={inputCls()} value={draft.new_show_monitor} onChange={(e) => set({ new_show_monitor: e.target.value as HandoffSettings['new_show_monitor'] })}>
              <option value="future">Monitor future episodes</option>
              <option value="none">Don't monitor</option>
            </select>
          </label>
          <label className="flex items-center gap-1">New movies
            <select className={inputCls()} value={draft.new_movie_monitor} onChange={(e) => set({ new_movie_monitor: e.target.value as HandoffSettings['new_movie_monitor'] })}>
              <option value="unmonitored">Unmonitored</option>
              <option value="monitored">Monitored</option>
            </select>
          </label>
        </div>
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
          <span className="font-medium">Waiting too long</span>
          <span>notify after</span>
          {draft.stall_hours.map((h, i) => (
            <Fragment key={i}>
              {hour(h, (v) => set({ stall_hours: draft.stall_hours.map((x, k) => (k === i ? v : x)) }), 'Hours after the download finished. Each one sends a notice you must acknowledge.')}
              {i < draft.stall_hours.length - 1 && <span>,</span>}
            </Fragment>
          ))}
          <span>hours, give up after</span>
          {hour(draft.fail_hours, (v) => set({ fail_hours: v }), 'After this many hours without the finished file the import is marked failed.')}
          <span>hours</span>
          <span className="basis-full text-muted-foreground">Counted per download from when it finished. Each notice shows in the bell at the top and stays until you acknowledge it.</span>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <Button size="sm" disabled={save.isPending} onClick={onSave}>
            {save.isPending ? <Loader2 size={12} className="animate-spin" /> : 'Save handoff'}
          </Button>
        </div>
        {error && <p className="text-destructive">{error}</p>}
      </div>
    </SectionCard>
  )
}

// In Library badge settings -- the user's own Plex / Jellyfin / Emby servers.
// A server is a ticked Plex / Jellyfin / Emby provider (linked by id; the backend reads its URL and
// token from the provider each time) or, as a fallback, one typed in here. The media servers are
// called only by Test and Scan; cards read the local table.
type LibraryServerType = 'plex' | 'jellyfin' | 'emby'
interface LibraryRef { key: string; title: string; kind: string }
interface LibraryServer {
  id: string | null
  source: 'provider' | 'manual'
  provider_id?: number | null
  type: LibraryServerType
  name: string
  url: string
  has_key?: boolean
  libraries: LibraryRef[]
}
interface LibraryScanResult { id: string; name: string; ok: boolean; count: number; error?: string | null }
interface LibraryPresenceSettings {
  servers: LibraryServer[]
  scan_hours: number
  status?: { last_scan_at: number | null; last_results: LibraryScanResult[]; rows: Record<string, { count: number; seen_at: string }> }
}
const LIBRARY_SERVER_LABEL: Record<LibraryServerType, string> = { plex: 'Plex', jellyfin: 'Jellyfin', emby: 'Emby' }
const isLibraryServerType = (t: string | undefined): t is LibraryServerType => t === 'plex' || t === 'jellyfin' || t === 'emby'
const blankManualServer = (): LibraryServer => ({ id: null, source: 'manual', type: 'plex', name: '', url: '', libraries: [] })

function LibraryPresenceCard({ providers }: { providers: Provider[] }) {
  const qc = useQueryClient()
  const query = useQuery<LibraryPresenceSettings>({ queryKey: ['vod-library-presence'], queryFn: () => api.get('/vod/library-presence/settings/').then((r) => r.data) })
  const mediaProviders = providers.filter((p) => isLibraryServerType(p.provider_type))
  const [draft, setDraft] = useState<LibraryPresenceSettings | null>(null)
  const [keys, setKeys] = useState<Record<number, string>>({})
  const [found, setFound] = useState<Record<number, LibraryRef[]>>({})
  const [testMsg, setTestMsg] = useState<Record<number, { ok: boolean; text: string }>>({})
  const [error, setError] = useState<string | null>(null)
  // A blank typed-in server is only a form to fill in: it isn't saved and doesn't make the card dirty.
  const isBlank = (s: LibraryServer, i: number, k: Record<number, string> = keys) => s.source === 'manual' && !s.id && !s.url.trim() && !s.name.trim() && !k[i]
  const withForm = (d: LibraryPresenceSettings) =>
    // No Plex / Jellyfin / Emby provider to tick: open the typed-in form straight away.
    mediaProviders.length === 0 && !d.servers.some((s) => s.source === 'manual') ? { ...d, servers: [...d.servers, blankManualServer()] } : d
  useEffect(() => { if (query.data && !draft) setDraft(withForm(query.data)) }, [query.data, draft])
  const errText = (e: any) => e?.response?.data?.detail ?? e?.message ?? 'Request failed.'
  const loaded = (saved: LibraryPresenceSettings) => {
    setError(null); setDraft(withForm(saved)); setKeys({}); setFound({}); setTestMsg({})
    qc.setQueryData(['vod-library-presence'], saved)
  }
  const refreshLists = () => { qc.invalidateQueries({ queryKey: ['vod-movies'] }); qc.invalidateQueries({ queryKey: ['vod-series'] }) }
  const payload = (d: LibraryPresenceSettings, k: Record<number, string> = keys) => d.servers.flatMap((s, i): Record<string, unknown>[] => {
    if (s.source === 'provider') return [{ source: 'provider', provider_id: s.provider_id, libraries: s.libraries }]
    if (isBlank(s, i, k)) return []
    return [{ source: 'manual', id: s.id, type: s.type, name: s.name, url: s.url, api_key: k[i] ?? '', libraries: s.libraries }]
  })
  const save = useMutation({
    mutationFn: (d: LibraryPresenceSettings) => api.post('/vod/library-presence/settings/', { scan_hours: d.scan_hours, servers: payload(d) })
      .then((r) => r.data as LibraryPresenceSettings),
    onSuccess: (saved) => { loaded(saved); refreshLists(); toast.success('In Library settings saved') },
    onError: (e: any) => setError(errText(e)),
  })
  const test = useMutation({
    mutationFn: (i: number) => {
      const s = draft!.servers[i]
      const body = s.source === 'provider' ? { provider_id: s.provider_id } : { id: s.id, type: s.type, url: s.url, api_key: keys[i] ?? '' }
      return api.post('/vod/library-presence/test/', body).then((r) => ({ i, data: r.data as { version?: string | null; libraries: LibraryRef[] } }))
    },
    onSuccess: ({ i, data }) => {
      setFound((f) => ({ ...f, [i]: data.libraries }))
      setTestMsg((m) => ({ ...m, [i]: { ok: true, text: `Connected${data.version ? ` (v${data.version})` : ''}. Tick the libraries to check.` } }))
    },
    onError: (e: any, i) => setTestMsg((m) => ({ ...m, [i]: { ok: false, text: errText(e) } })),
  })
  const scan = useMutation({
    mutationFn: () => api.post('/vod/library-presence/scan/').then((r) => r.data as { servers: LibraryScanResult[]; matched: number }),
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ['vod-library-presence'] }); refreshLists()
      const bad = r.servers.filter((s) => !s.ok)
      if (bad.length) notify(`Scan finished with errors:\n${bad.map((s) => `${s.name}: ${s.error ?? 'failed'}`).join('\n')}`)
      else toast.success(`Scan done: ${r.matched} title${r.matched === 1 ? '' : 's'} in your library`)
    },
    onError: (e: any) => notify(errText(e)),
  })
  if (!draft) return null
  const setServer = (i: number, patch: Partial<LibraryServer>) =>
    setDraft({ ...draft, servers: draft.servers.map((s, k) => (k === i ? { ...s, ...patch } : s)) })
  // Per-row state (keys, Test results) is by position, so it's cleared when a row is removed.
  const removeServers = (servers: LibraryServer[]) => { setDraft({ ...draft, servers }); setKeys({}); setFound({}); setTestMsg({}) }
  const toggleLibrary = (i: number, lib: LibraryRef, on: boolean) => {
    const cur = draft.servers[i].libraries.filter((l) => l.key !== lib.key)
    setServer(i, { libraries: on ? [...cur, lib] : cur })
  }
  const addServer = (s: LibraryServer) => setDraft({ ...draft, servers: [...draft.servers, s] })
  const toggleProvider = (p: Provider, on: boolean) => (on
    ? addServer( { id: `provider:${p.id}`, source: 'provider', provider_id: p.id, type: p.provider_type as LibraryServerType, name: p.name, url: p.base_url, libraries: [] })
    : removeServers(draft.servers.filter((s) => !(s.source === 'provider' && s.provider_id === p.id))))
  const status = query.data?.status
  const comparable = (d: LibraryPresenceSettings, k: Record<number, string>) => JSON.stringify({ scan_hours: d.scan_hours, servers: payload(d, k) })
  const dirty = comparable(draft, keys) !== comparable(query.data ?? { servers: [], scan_hours: 6 }, {})
  const manual = draft.servers.map((s, i) => ({ s, i })).filter(({ s }) => s.source === 'manual')
  const anyServer = draft.servers.some((s, i) => !isBlank(s, i))

  const testButton = (i: number) => (
    <button className="px-2 py-0.5 rounded border border-border hover:bg-accent disabled:opacity-50" disabled={test.isPending} onClick={() => test.mutate(i)}>
      {test.isPending && test.variables === i ? 'Testing…' : 'Test'}
    </button>
  )
  const statusBits = (s: LibraryServer, i: number) => {
    const msg = testMsg[i]
    const rows = s.id ? status?.rows[s.id] : undefined
    return (
      <>
        {msg && <span className={msg.ok ? 'text-emerald-500' : 'text-destructive'}>{msg.text}</span>}
        {rows && <span className="text-muted-foreground">{rows.count} title{rows.count === 1 ? '' : 's'} found</span>}
      </>
    )
  }
  const libraryPicker = (s: LibraryServer, i: number) => {
    const libs = found[i] ?? s.libraries
    return (
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="font-medium">Libraries</span>
        {libs.length === 0 && <span className="text-muted-foreground">Press Test to list them</span>}
        {libs.map((lib) => (
          <label key={lib.key} className="flex items-center gap-1">
            <input type="checkbox" checked={s.libraries.some((l) => l.key === lib.key)} onChange={(e) => toggleLibrary(i, lib, e.target.checked)} />
            {lib.title}<span className="text-muted-foreground">({lib.kind === 'show' ? 'TV' : 'movies'})</span>
          </label>
        ))}
      </div>
    )
  }

  return (
    <SectionCard title="In Library (your Plex / Jellyfin / Emby)" description="Review items already present in connected libraries." icon={<CheckCircle2 size={14} />}>
      <p className="text-xs text-muted-foreground">
        Optional. Marks movies, shows and episodes your own media server already has with a lime "In Library" badge, and asks before
        downloading them again. vod-manager reads the libraries you tick below on a schedule and keeps a local list; cards never call
        the server. With more than one server, a title counts when any of them has it.
      </p>
      <div className="space-y-2 text-xs">
        {mediaProviders.length > 0 && (
          <div className="space-y-1.5">
            <p className="text-muted-foreground">
              Tick the providers that are your own library. Their URL and token come from the Providers page, so a change there applies here too.
            </p>
            {mediaProviders.map((p) => {
              const i = draft.servers.findIndex((s) => s.source === 'provider' && s.provider_id === p.id)
              const s = i >= 0 ? draft.servers[i] : null
              return (
                <div key={p.id} className="rounded border border-border/60 p-2 space-y-1.5">
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
                    <label className="flex items-center gap-1.5 font-medium">
                      <input type="checkbox" checked={!!s} onChange={(e) => toggleProvider(p, e.target.checked)} />
                      {p.name}<span className="font-normal text-muted-foreground">({LIBRARY_SERVER_LABEL[p.provider_type as LibraryServerType]})</span>
                    </label>
                    {s && testButton(i)}
                    {s && statusBits(s, i)}
                  </div>
                  {s && libraryPicker(s, i)}
                </div>
              )
            })}
          </div>
        )}
        {manual.length > 0 && (
          <div className="space-y-1.5">
            {mediaProviders.length > 0 && <p className="font-medium pt-1">Servers that aren't providers</p>}
            {mediaProviders.length === 0 && (
              <p className="text-muted-foreground">
                No Plex, Jellyfin or Emby provider yet, so enter your server here. (Adding it on the Providers page would also import its titles
                into the catalog; entering it here only checks what it has.)
              </p>
            )}
            {manual.map(({ s, i }) => {
              const keyWord = s.type === 'plex' ? 'Token' : 'API key'
              return (
                <div key={s.id ?? `new-${i}`} className="rounded border border-border/60 p-2 space-y-1.5">
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
                    <select className={inputCls()} value={s.type} onChange={(e) => setServer(i, { type: e.target.value as LibraryServerType, libraries: [] })}>
                      {(Object.keys(LIBRARY_SERVER_LABEL) as LibraryServerType[]).map((t) => <option key={t} value={t}>{LIBRARY_SERVER_LABEL[t]}</option>)}
                    </select>
                    <input className={inputCls('w-36')} placeholder="Name" value={s.name} onChange={(e) => setServer(i, { name: e.target.value })} />
                    <input className={inputCls('w-56')} placeholder={s.type === 'plex' ? 'http://host:32400' : 'http://host:8096'} value={s.url} onChange={(e) => setServer(i, { url: e.target.value })} />
                    <input className={inputCls('w-48')} type="password" autoComplete="off" placeholder={s.has_key ? `${keyWord} (saved)` : keyWord} title="Leave blank to keep the saved one." value={keys[i] ?? ''} onChange={(e) => setKeys({ ...keys, [i]: e.target.value })} />
                    {testButton(i)}
                    <button className="text-muted-foreground hover:text-destructive" title="Remove this server (its titles stop counting when you save)" onClick={() => removeServers(draft.servers.filter((_, k) => k !== i))}><Trash2 size={12} /></button>
                    {statusBits(s, i)}
                  </div>
                  {libraryPicker(s, i)}
                </div>
              )
            })}
          </div>
        )}
        <button className="text-muted-foreground underline-offset-2 hover:underline hover:text-foreground" title="For a server you don't want as a provider (a provider's titles are imported into the catalog)." onClick={() => addServer(blankManualServer())}>
          <Plus size={12} className="inline mr-1" />{manual.length ? 'Add another server' : "Add a server that isn't a provider"}
        </button>
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5 border-t border-border/50 pt-2">
          <span className="font-medium">Scan every</span>
          <input className={inputCls('w-14')} type="number" min={1} step={1} title="Hours between scans. A scan also runs right after Radarr / Sonarr import a download." value={draft.scan_hours} onChange={(e) => setDraft({ ...draft, scan_hours: Math.max(1, Math.round(Number(e.target.value) || 1)) })} />
          <span>hours</span>
          <span className="text-muted-foreground">
            {status?.last_scan_at ? `Last scan ${new Date(status.last_scan_at * 1000).toLocaleString()}` : 'Not scanned since the app started'}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <Button size="sm" disabled={save.isPending} onClick={() => save.mutate(draft)}>
            {save.isPending ? <Loader2 size={12} className="animate-spin" /> : 'Save'}
          </Button>
          <Button size="sm" variant="outline" disabled={scan.isPending || dirty || !anyServer} title={dirty ? 'Save first' : 'Read the ticked libraries now'} onClick={() => scan.mutate()}>
            {scan.isPending ? <Loader2 size={12} className="animate-spin mr-1" /> : <RefreshCw size={12} className="mr-1" />}Scan now
          </Button>
        </div>
        {error && <p className="text-destructive">{error}</p>}
      </div>
    </SectionCard>
  )
}

// Per-provider download pacing. Blank = follow the global default; 0 speed = explicitly no cap for this provider.
function ProviderDownloadLimits({ provider }: { provider: Provider }) {
  const qc = useQueryClient()
  const status = useDownloadStatus()
  const [speed, setSpeed] = useState(provider.download_speed_limit_mbps == null ? '' : String(provider.download_speed_limit_mbps))
  const [conc, setConc] = useState(provider.download_max_concurrent == null ? '' : String(provider.download_max_concurrent))
  const [pause, setPause] = useState(provider.download_pause_seconds == null ? '' : String(provider.download_pause_seconds))
  const save = useMutation({
    mutationFn: () => api.post(`/vod/providers/${provider.id}/download-limits/`, {
      speed_limit_mbps: speed === '' ? null : Number(speed),
      max_concurrent: conc === '' ? null : Number(conc),
      pause_seconds: pause === '' ? null : Number(pause),
    }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-providers'] }),
  })
  const g = status.data?.settings
  if (!g?.enabled || ['library', 'dispatcharr_dvr'].includes(provider.provider_type)) return null
  const field = (label: string, value: string, set: (v: string) => void, placeholder: string, title: string) => (
    <label className="flex items-center gap-1" title={title}>
      {label}
      <input className={inputCls('w-16 text-[11px]')} type="number" min={0} value={value} placeholder={placeholder}
        onChange={(e) => set(e.target.value)} onBlur={() => save.mutate()} />
    </label>
  )
  return (
    <div className="mt-1 text-[11px] text-muted-foreground space-y-0.5">
      <p className="font-medium">Downloads (blank = global default)</p>
      <div className="flex flex-wrap gap-x-2 gap-y-0.5">
        {field('Mbit/s', speed, setSpeed, g.speed_limit_mbps ? String(g.speed_limit_mbps) : 'none', 'Speed cap for downloads from this provider. 0 = no cap even if the global default has one.')}
        {field('at once', conc, setConc, String(g.provider_concurrent), 'Downloads at once from this provider. Above 1 only works if the provider\'s max streams allows it.')}
        {field('pause s', pause, setPause, String(g.pause_seconds), 'Rest between downloads from this provider.')}
      </div>
    </div>
  )
}

function MovieRow({ movie, movieCategories, providers, qc, xcCredentials, selected, onToggleSelect, mode = 'list', onToggleArchived, onRemoveFromCategory }: {
  movie: Movie
  movieCategories: Category[]
  providers: Provider[]
  qc: ReturnType<typeof useQueryClient>
  xcCredentials?: XcCredentials
  selected: boolean
  onToggleSelect: (shiftKey: boolean) => void
  mode?: 'list' | 'grid'
  onToggleArchived: () => void
  // set only while a category filter is on: takes this title out of that one category (stays in the pool)
  onRemoveFromCategory?: () => void
}) {
  const [open, setOpen] = useState(false)
  const [sourceForm, setSourceForm] = useState({ provider_id: '', provider_stream_id: '', container_extension: 'mp4' })
  const [categoryPick, setCategoryPick] = useState('')
  const [renameForm, setRenameForm] = useState<{ name: string; year: string } | null>(null)

  const rename = useMutation({
    mutationFn: () => api.post(`/vod/movies/${movie.id}/rename/`, {
      name: renameForm!.name, year: renameForm!.year ? Number(renameForm!.year) : undefined,
    }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
      setRenameForm(null)
    },
  })

  // Restores the movie's name to exactly what a given source's provider
  // originally called it, before parse_name_year/Title & Metadata Rules
  // touched it (see MovieSource.raw_name). Year is left untouched -- this
  // is a name-only revert, not a full undo of everything a rule might
  // have changed. A separate mutation (not reusing `rename` above) so
  // there's no stale-closure risk from setting renameForm and firing the
  // mutation in the same click handler.
  const revertToRawName = useMutation({
    mutationFn: (name: string) => api.post(`/vod/movies/${movie.id}/rename/`, { name, year: movie.year ?? undefined }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-movies'] }),
  })

  // Real user request 2026-07-31: fetch TMDB's own canonical title (and
  // release year, so the two never end up mismatched) for this movie's
  // already-confirmed tmdb_id and rename to it. Manual/one-click only --
  // never runs automatically, so it can't fight a Title & Metadata Rule or
  // a manual rename with no way to opt out.
  const useTmdbTitle = useMutation({
    mutationFn: () => api.post(`/vod/movies/${movie.id}/tmdb-title/`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-movies'] }),
  })

  // Manual undo for a wrong tmdb_id (GH issue #6: TMDB Lists sync's
  // title/year fallback match attached the wrong id, with no way in the UI
  // to see or break it short of Needs Review/Missing Artwork). Only clears
  // the id -- name/year/sources/poster untouched -- so the item drops back
  // to unmatched and can pick up a correct id on the next enrichment pass.
  const clearTmdbId = useMutation({
    mutationFn: () => api.post(`/vod/movies/${movie.id}/tmdb-id/clear/`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-movies'] }),
  })

  // Manual correction when a reviewer already knows the right tmdb_id --
  // clearTmdbId above can only break a wrong match, not point it at the
  // correct one, which meant "wrong tmdb_id, right one already known" had
  // no faster fix than clear-then-wait-for-a-later-enrichment-pass.
  const [tmdbIdForm, setTmdbIdForm] = useState<string | null>(null)
  const setTmdbId = useMutation({
    mutationFn: () => api.post(`/vod/movies/${movie.id}/tmdb-id/set/`, { tmdb_id: Number(tmdbIdForm) }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['vod-movies'] }); setTmdbIdForm(null) },
  })

  const addSource = useMutation({
    mutationFn: () => api.post(`/vod/movies/${movie.id}/sources/`, {
      provider_id: Number(sourceForm.provider_id), provider_stream_id: sourceForm.provider_stream_id,
      container_extension: sourceForm.container_extension,
    }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
      setSourceForm({ provider_id: '', provider_stream_id: '', container_extension: 'mp4' })
    },
  })

  // Content-mismatch flagging (movie + per-source granularity) -- see
  // FlagMismatchControl's own docstring.
  const flagMismatch = useMutation({
    mutationFn: (v: { level: 'movie' | 'movie_source'; item_id: number; reason: string }) =>
      api.post('/vod/flag-mismatch/', v),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-movies'] }),
  })
  const resolveMismatch = useMutation({
    mutationFn: (v: { level: 'movie' | 'movie_source'; item_id: number }) =>
      api.post('/vod/flag-mismatch/resolve/', v),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-movies'] }),
  })
  const addPlacement = useMutation({
    mutationFn: () => api.post(`/vod/movies/${movie.id}/categories/`, { category_id: Number(categoryPick) }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
      setCategoryPick('')
    },
  })
  const enrich = useMutation({
    mutationFn: () => api.post(`/vod/movies/${movie.id}/enrich/`),
    onSuccess:  () => qc.invalidateQueries({ queryKey: ['vod-movies'] }),
  })
  const deleteMovie = useMutation({
    mutationFn: () => api.delete(`/vod/movies/${movie.id}/`),
    onSuccess:  () => qc.invalidateQueries({ queryKey: ['vod-movies'] }),
    onError:    (e: any) => notify(e?.response?.data?.detail ?? 'Delete failed.'),
  })
  const toggleAdult = useMutation({
    mutationFn: (is_adult: boolean) => api.post(`/vod/movies/${movie.id}/adult/`, null, { params: { is_adult } }),
    onSuccess:  () => qc.invalidateQueries({ queryKey: ['vod-movies'] }),
  })
  const deleteSource = useMutation({
    mutationFn: (sourceId: number) => api.delete(`/vod/movies/${movie.id}/sources/${sourceId}/`),
    onSuccess:  () => qc.invalidateQueries({ queryKey: ['vod-movies'] }),
    onError:    (e: any) => notify(e?.response?.data?.detail ?? 'Delete failed.'),
  })
  const [movingSourceId, setMovingSourceId] = useState<number | null>(null)
  const moveSource = useMutation({
    mutationFn: (v: { sourceId: number; target_movie_id: number }) =>
      api.post(`/vod/movies/${movie.id}/sources/${v.sourceId}/move/`, { target_movie_id: v.target_movie_id }),
    onSuccess:  () => { qc.invalidateQueries({ queryKey: ['vod-movies'] }); setMovingSourceId(null) },
    onError:    (e: any) => notify(e?.response?.data?.detail ?? 'Move failed.'),
  })
  const removePlacement = useMutation({
    mutationFn: (categoryId: number) => api.delete(`/vod/movies/${movie.id}/categories/${categoryId}/`),
    onSuccess:  () => qc.invalidateQueries({ queryKey: ['vod-movies'] }),
  })

  const detailContent = (
    <>
      {mode === 'list' && <PosterThumb url={movie.poster_url} item={{ kind: 'movie', id: movie.id }} className="w-24 rounded" fallback={null} />}
      <div>
        {renameForm ? (
          <div className="flex items-center gap-1.5 flex-wrap">
            <input
              className={inputCls('flex-1 min-w-32')}
              placeholder="Name"
              value={renameForm.name}
              onChange={(e) => setRenameForm({ ...renameForm, name: e.target.value })}
            />
            <input
              className={inputCls('w-20')}
              type="number"
              placeholder="Year"
              value={renameForm.year}
              onChange={(e) => setRenameForm({ ...renameForm, year: e.target.value })}
            />
            <Button size="sm" disabled={!renameForm.name.trim() || rename.isPending} onClick={() => rename.mutate()}>
              {rename.isPending ? <Loader2 size={12} className="animate-spin" /> : 'Save'}
            </Button>
            <Button size="sm" variant="outline" onClick={() => setRenameForm(null)}>Cancel</Button>
          </div>
        ) : (
          <span className="flex items-center gap-2">
            <button
              className="text-muted-foreground hover:text-foreground underline decoration-dotted"
              onClick={() => setRenameForm({ name: movie.name, year: movie.year ? String(movie.year) : '' })}
            >
              Rename / fix year
            </button>
            {movie.content_rating && (
              <span className="text-[10px] font-mono px-1.5 py-0.5 rounded-full bg-muted text-muted-foreground border border-border" title="US MPAA content rating, from TMDB">
                {movie.content_rating}
              </span>
            )}
            {movie.tmdb_id && (
              <>
                <span className="text-[10px] font-mono px-1.5 py-0.5 rounded-full bg-muted text-muted-foreground border border-border" title={`TMDB id ${movie.tmdb_id}`}>
                  TMDB #{movie.tmdb_id}
                </span>
                <button
                  className="text-muted-foreground hover:text-foreground underline decoration-dotted disabled:opacity-50"
                  title="Fetch TMDB's own canonical title (and release year) for this movie's confirmed TMDB match and rename to it"
                  disabled={useTmdbTitle.isPending}
                  onClick={() => useTmdbTitle.mutate()}
                >
                  {useTmdbTitle.isPending ? <Loader2 size={11} className="animate-spin inline" /> : 'Use TMDB title'}
                </button>
                <button
                  className="text-muted-foreground hover:text-destructive underline decoration-dotted disabled:opacity-50"
                  title="Clear this movie's TMDB match if it's wrong -- leaves name/year/sources/poster untouched"
                  disabled={clearTmdbId.isPending}
                  onClick={() => { askConfirm(`Clear the TMDB match (#${movie.tmdb_id}) for "${movie.name}"? This only removes the match itself.`, () => clearTmdbId.mutate()) }}
                >
                  {clearTmdbId.isPending ? <Loader2 size={11} className="animate-spin inline" /> : 'Clear TMDB match'}
                </button>
              </>
            )}
            {tmdbIdForm !== null ? (
              <span className="flex items-center gap-1">
                <input
                  autoFocus
                  className={inputCls('w-24')}
                  placeholder="TMDB id"
                  value={tmdbIdForm}
                  onChange={(e) => setTmdbIdForm(e.target.value)}
                  onKeyDown={(e) => { if (e.key === 'Enter' && tmdbIdForm.trim()) setTmdbId.mutate(); if (e.key === 'Escape') setTmdbIdForm(null) }}
                />
                <Button size="sm" disabled={!tmdbIdForm.trim() || setTmdbId.isPending} onClick={() => setTmdbId.mutate()}>
                  {setTmdbId.isPending ? <Loader2 size={11} className="animate-spin" /> : 'Save'}
                </Button>
                <Button size="sm" variant="outline" onClick={() => setTmdbIdForm(null)}>Cancel</Button>
              </span>
            ) : (
              <button
                className="text-muted-foreground hover:text-foreground underline decoration-dotted"
                title="Enter the correct TMDB id directly, when you already know it"
                onClick={() => setTmdbIdForm(movie.tmdb_id ? String(movie.tmdb_id) : '')}
              >
                {movie.tmdb_id ? 'Fix TMDB id' : 'Set TMDB id'}
              </button>
            )}
          </span>
        )}
        {rename.isError && <p className="text-destructive">{(rename.error as any)?.response?.data?.detail ?? 'Rename failed'}</p>}
        {useTmdbTitle.isError && <p className="text-destructive">{(useTmdbTitle.error as any)?.response?.data?.detail ?? 'TMDB title fetch failed'}</p>}
        {clearTmdbId.isError && <p className="text-destructive">{(clearTmdbId.error as any)?.response?.data?.detail ?? 'Clear TMDB match failed'}</p>}
        {setTmdbId.isError && <p className="text-destructive">{(setTmdbId.error as any)?.response?.data?.detail ?? 'Set TMDB id failed'}</p>}
        {!movie.tmdb_id && <DuplicateIdentityPicker contentType="movie" item={movie} onSaved={() => undefined} />}
        <div className="flex items-center gap-1.5 mt-1">
          <span className="text-muted-foreground">Wrong content?</span>
          <FlagMismatchControl
            isFlagged={!!movie.flagged_mismatch}
            reason={movie.flagged_reason}
            pending={flagMismatch.isPending || resolveMismatch.isPending}
            onFlag={(reason) => flagMismatch.mutate({ level: 'movie', item_id: movie.id, reason })}
            onResolve={() => resolveMismatch.mutate({ level: 'movie', item_id: movie.id })}
          />
        </div>
      </div>
      {movie.description && <p className="text-muted-foreground">{movie.description}</p>}

      <div>
        <div className="flex flex-wrap items-center gap-2 mb-1">
          <p className="font-medium">Sources</p>
          <DownloadMenu target={{ movie_ids: [movie.id] }} label="Download" providers={movie.sources.map((s) => ({ id: s.provider_id, name: s.provider_name }))} />
        </div>
        {movie.sources.map((s) => (
          <div key={s.id} className="text-muted-foreground">
            <div className="flex items-center justify-between">
              <span>{s.provider_name} → {s.provider_stream_id} ({s.container_extension}){s.provider_category_name ? ` · ${s.provider_category_name}` : ''}</span>
              <span className="flex items-center gap-1.5">
                <QualityCheck kind="movie" source={s} size={12} />
                <LanguageProbe kind="movie" source={s} size={12} />
                <DownloadIconButton body={{ movie_ids: [movie.id], source_id: s.id }} title={`Download this copy (${s.provider_name})`} />
                <PlayButton
                  url={buildPreviewSourceUrl('movie', s.id, s.container_extension, xcCredentials)}
                  transcodedUrl={buildTranscodedPreviewSourceUrl('movie', s.id, xcCredentials)}
                  hlsUrl={buildHlsPreviewSourceUrl('movie', s.id, xcCredentials)}
                  title={`${movie.name}${movie.year ? ` (${movie.year})` : ''} — ${s.provider_name}`}
                />
                <CopyUrlButton url={buildPreviewSourceUrl('movie', s.id, s.container_extension, xcCredentials)} />
                <FlagMismatchControl
                  isFlagged={!!s.flagged_mismatch}
                  reason={s.flagged_reason}
                  pending={flagMismatch.isPending || resolveMismatch.isPending}
                  onFlag={(reason) => flagMismatch.mutate({ level: 'movie_source', item_id: s.id, reason })}
                  onResolve={() => resolveMismatch.mutate({ level: 'movie_source', item_id: s.id })}
                />
                <button
                  title="Move to a different movie (fixes a wrong match)"
                  className="hover:text-foreground"
                  onClick={() => setMovingSourceId(movingSourceId === s.id ? null : s.id)}
                >
                  <ArrowRightLeft size={12} />
                </button>
                <button
                  title="Remove source"
                  className="hover:text-destructive"
                  onClick={() => {
                    const msg = movie.sources.length === 1
                      ? `Remove the only source (${s.provider_name}) from "${movie.name}"? This deletes the movie itself (and its file, if local) -- it has no other source to fall back on. Can't be undone.`
                      : `Remove the ${s.provider_name} source from "${movie.name}"? The movie stays available from its other source(s). Can't be undone.`
                    askConfirm(msg, () => deleteSource.mutate(s.id))
                  }}
                >
                  <X size={12} />
                </button>
              </span>
            </div>
            {!!s.consecutive_failures && s.consecutive_failures > 0 && (
              <div className="text-[11px] pl-2 text-destructive flex items-center gap-1">
                <AlertCircle size={11} />
                <span>
                  Failed {s.consecutive_failures}x in a row{s.last_failed_at ? `, last ${new Date(Number(s.last_failed_at) * 1000).toLocaleString()}` : ''} — likely dead, consider removing
                </span>
              </div>
            )}
            {s.raw_name && s.raw_name !== movie.name && (
              <div className="text-[11px] pl-2 flex items-center gap-1.5">
                <span>Provider's original name: "{s.raw_name}"</span>
                <button
                  className="underline decoration-dotted hover:text-foreground disabled:opacity-50"
                  disabled={revertToRawName.isPending}
                  onClick={() => revertToRawName.mutate(s.raw_name!)}
                >
                  Revert to this
                </button>
              </div>
            )}
            {movingSourceId === s.id && (
              <MoveMoviePicker
                onCancel={() => setMovingSourceId(null)}
                onPick={(targetMovieId) => moveSource.mutate({ sourceId: s.id, target_movie_id: targetMovieId })}
              />
            )}
          </div>
        ))}
        <div className="flex items-center gap-1.5 pt-1">
          <select className={inputCls()} value={sourceForm.provider_id} onChange={(e) => setSourceForm({ ...sourceForm, provider_id: e.target.value })}>
            <option value="">Provider…</option>
            {providers.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
          <input className={inputCls()} placeholder="Provider stream ID" value={sourceForm.provider_stream_id} onChange={(e) => setSourceForm({ ...sourceForm, provider_stream_id: e.target.value })} />
          <input className={inputCls('w-16')} placeholder="ext" value={sourceForm.container_extension} onChange={(e) => setSourceForm({ ...sourceForm, container_extension: e.target.value })} />
          <Button size="sm" disabled={!sourceForm.provider_id || !sourceForm.provider_stream_id || addSource.isPending} onClick={() => addSource.mutate()}>
            <Plus size={12} className="mr-1" /> Add source
          </Button>
        </div>
      </div>

      <div>
        <p className="font-medium mb-1">Categories</p>
        {movie.placements.map((p) => (
          <div key={p.id} className="flex items-center justify-between text-muted-foreground">
            <span>{p.category_name}</span>
            <button title="Remove from category" className="hover:text-destructive" onClick={() => removePlacement.mutate(p.category_id)}>
              <X size={12} />
            </button>
          </div>
        ))}
        <div className="flex items-center gap-1.5 pt-1">
          <select className={inputCls()} value={categoryPick} onChange={(e) => setCategoryPick(e.target.value)}>
            <option value="">Category…</option>
            {movieCategories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
          <Button size="sm" disabled={!categoryPick || addPlacement.isPending} onClick={() => addPlacement.mutate()}>
            <Plus size={12} className="mr-1" /> Place in category
          </Button>
        </div>
      </div>

      <Button size="sm" variant="outline" disabled={enrich.isPending} onClick={() => enrich.mutate()}>
        {enrich.isPending ? <Loader2 size={12} className="animate-spin mr-1" /> : <Sparkles size={12} className="mr-1" />}
        Fetch full detail
      </Button>
    </>
  )

  if (mode === 'grid') {
    return (
      <div className="rounded-xl border border-border bg-card overflow-hidden shadow-sm hover:shadow-lg hover:-translate-y-0.5 hover:border-primary/40 transition-all relative group">
        <div className="absolute top-1.5 left-1.5 z-10" onClick={(e) => e.stopPropagation()}>
          <input type="checkbox" checked={selected} onChange={() => {}} onClick={(e) => onToggleSelect(e.shiftKey)} title="Select for bulk placement (shift-click to select a range)" className="w-3.5 h-3.5" />
        </div>
        <button
          title={movie.review_excluded ? 'Restore from archive' : 'Archive (removes from every category and hides from the pool)'}
          className="absolute top-1.5 left-7 z-10 bg-background/85 rounded p-0.5 text-muted-foreground hover:text-foreground"
          onClick={(e) => { e.stopPropagation(); onToggleArchived() }}
        >
          {movie.review_excluded ? <ArchiveRestore size={12} /> : <Archive size={12} />}
        </button>
        {onRemoveFromCategory && (
          <button
            title="Remove from the selected category (keeps it in the pool)"
            className="absolute top-1.5 left-12 z-10 bg-background/85 rounded p-0.5 text-muted-foreground hover:text-foreground"
            onClick={(e) => { e.stopPropagation(); onRemoveFromCategory() }}
          >
            <FolderMinus size={12} />
          </button>
        )}
        <button className="block w-full text-left relative" onClick={() => setOpen(true)}>
          <PosterThumb
            url={movie.poster_url}
            item={{ kind: 'movie', id: movie.id }}
            className="w-full aspect-[2/3] object-cover"
            fallback={<div className="w-full aspect-[2/3] bg-secondary flex items-center justify-center"><Film size={24} className="text-muted-foreground" /></div>}
          />
          {/* Poster-overlay title treatment (vod_manager-8fi) -- gradient
              scrim + name/year over the image, matching the approved
              redesign concept's card language, instead of plain text in a
              separate strip below the poster. */}
          <div className="absolute inset-x-0 bottom-0 h-2/3 bg-gradient-to-t from-black/85 via-black/35 to-transparent pointer-events-none" />
          {!!movie.is_adult && (
            <span className={`absolute ${movie.trailer_key ? 'top-8' : 'top-1.5'} right-1.5 z-10 text-white text-[10px] font-bold bg-destructive/90 rounded px-1.5 py-0.5`}>18+</span>
          )}
          <div className="absolute inset-x-0 bottom-0 p-2.5 text-white">
            <p className="font-bold text-[13px] leading-tight line-clamp-2 drop-shadow">{movie.name}</p>
            <p className="text-[11px] text-white/70 mt-0.5 flex items-center gap-1.5">{movie.year ?? ''}<InLibraryBadge where={movie.in_library} /></p>
          </div>
        </button>
        <TrailerBadge trailerKey={movie.trailer_key} title={`${movie.name}${movie.year ? ` (${movie.year})` : ''}`} className="absolute top-1.5 right-1.5" />
        {movie.sources.length > 0 && (
          <div className="absolute bottom-14 right-1.5 z-10 opacity-0 group-hover:opacity-100 transition-opacity bg-background/85 rounded" onClick={(e) => e.stopPropagation()}>
            <PlayButton
              url={buildPreviewUrl('movie', movie.id, movie.sources[0]?.container_extension || 'mp4', xcCredentials)}
              transcodedUrl={movie.sources[0] ? buildTranscodedPreviewSourceUrl('movie', movie.sources[0].id, xcCredentials) : null}
              hlsUrl={movie.sources[0] ? buildHlsPreviewSourceUrl('movie', movie.sources[0].id, xcCredentials) : null}
              title={`${movie.name}${movie.year ? ` (${movie.year})` : ''}`}
            />
          </div>
        )}
        <div className="px-2.5 py-1.5 flex items-center justify-between text-[10.5px] text-muted-foreground border-t border-border/60">
          <span>{movie.sources.length} source{movie.sources.length === 1 ? '' : 's'}</span>
          <span>{movie.placements.length} categor{movie.placements.length === 1 ? 'y' : 'ies'}</span>
        </div>
        {open && (
          <Modal onClose={() => setOpen(false)} maxWidth="max-w-lg">
            <div className="relative px-4 py-3.5 border-b border-border bg-gradient-to-br from-brand3/25 via-card to-card overflow-hidden">
              <div aria-hidden className="absolute -right-3 -bottom-6 text-[90px] font-extrabold opacity-[0.08] leading-none select-none">
                {movie.name.slice(0, 1).toUpperCase()}
              </div>
              <span className="relative text-sm font-bold truncate pr-6 block">{movie.name}{movie.year ? ` (${movie.year})` : ''}</span>
              <span className="relative text-[11px] text-muted-foreground mt-0.5 block">
                {movie.sources.length} source{movie.sources.length === 1 ? '' : 's'} · {movie.placements.length} categor{movie.placements.length === 1 ? 'y' : 'ies'}
              </span>
            </div>
            <div className="p-4 text-xs space-y-2 overflow-y-auto">
              {detailContent}
            </div>
          </Modal>
        )}
      </div>
    )
  }

  return (
    <div className="rounded-lg border border-border bg-card p-2.5 text-xs flex gap-3 shadow-sm hover:border-primary/30 transition-colors">
      <input type="checkbox" className="mt-1 shrink-0" checked={selected} onChange={() => {}} onClick={(e) => onToggleSelect(e.shiftKey)} title="Select for bulk placement (shift-click to select a range)" />
      <PosterThumb
        url={movie.poster_url}
        item={{ kind: 'movie', id: movie.id }}
        className="w-10 h-14 object-cover rounded-md shrink-0"
        fallback={<div className="w-10 h-14 rounded-md shrink-0 bg-secondary flex items-center justify-center"><Film size={14} className="text-muted-foreground" /></div>}
      />
      <div className="flex-1 min-w-0">
      <div className="flex items-center justify-between">
        <span className="font-semibold text-[13px] flex items-center gap-1.5 cursor-pointer" onClick={() => setOpen(!open)}>
          {open ? <ChevronUp size={12} className="text-muted-foreground" /> : <ChevronDown size={12} className="text-muted-foreground" />}
          {movie.name}{movie.year ? <span className="text-muted-foreground font-normal"> ({movie.year})</span> : ''}
          {!!movie.is_adult && <Chip tone="rec">18+</Chip>}
          <InLibraryBadge where={movie.in_library} />
        </span>
        <span className="flex items-center gap-2 text-muted-foreground">
          {movie.sources.length} source{movie.sources.length === 1 ? '' : 's'} · {movie.placements.length} categor{movie.placements.length === 1 ? 'y' : 'ies'}
          {movie.sources.length > 0 && (
            <>
              <PlayButton
                url={buildPreviewUrl('movie', movie.id, movie.sources[0]?.container_extension || 'mp4', xcCredentials)}
                transcodedUrl={movie.sources[0] ? buildTranscodedPreviewSourceUrl('movie', movie.sources[0].id, xcCredentials) : null}
                hlsUrl={movie.sources[0] ? buildHlsPreviewSourceUrl('movie', movie.sources[0].id, xcCredentials) : null}
                title={`${movie.name}${movie.year ? ` (${movie.year})` : ''}`}
              />
              <CopyUrlButton url={buildPreviewUrl('movie', movie.id, movie.sources[0]?.container_extension || 'mp4', xcCredentials)} />
            </>
          )}
          <button
            title={movie.is_adult ? 'Unmark as adult content' : 'Mark as adult content'}
            className={movie.is_adult ? 'text-destructive' : 'text-muted-foreground hover:text-destructive'}
            onClick={() => toggleAdult.mutate(!movie.is_adult)}
          >
            18+
          </button>
          {onRemoveFromCategory && (
            <button
              title="Remove from the selected category (keeps it in the pool)"
              className="text-muted-foreground hover:text-foreground"
              onClick={onRemoveFromCategory}
            >
              <FolderMinus size={12} />
            </button>
          )}
          <button
            title={movie.review_excluded ? 'Restore from archive' : 'Archive (removes from every category and hides from the pool)'}
            className="text-muted-foreground hover:text-foreground"
            onClick={onToggleArchived}
          >
            {movie.review_excluded ? <ArchiveRestore size={12} /> : <Archive size={12} />}
          </button>
          <button
            title={movie.sources.length > 0
              ? `Has ${movie.sources.length} active source(s) — the next catalog sync would just re-import it fresh. Archive instead; only sourceless orphans can be deleted.`
              : 'Delete movie (sourceless orphan)'}
            className={movie.sources.length > 0 ? 'text-muted-foreground/40 cursor-not-allowed' : 'text-muted-foreground hover:text-destructive'}
            disabled={movie.sources.length > 0}
            onClick={() => { askConfirm(`Delete "${movie.name}"? This removes all its category placements. It has no sources, so nothing will bring it back on the next sync.`, () => deleteMovie.mutate()) }}
          >
            <Trash2 size={12} />
          </button>
        </span>
      </div>
      {movie.placements.length > 0 && (
        <div className="flex flex-wrap items-center gap-1 mt-1.5">
          {movie.placements.map((p) => <Chip key={p.id}>{p.category_name}</Chip>)}
        </div>
      )}
      {movie.genre && <div className="text-muted-foreground mt-0.5">genre: {movie.genre}</div>}
      {(() => {
        const cats = [...new Set(movie.sources.map((s) => s.provider_category_name).filter(Boolean))]
        return cats.length > 0 ? <div className="text-muted-foreground mt-0.5">provider category: {cats.join(', ')}</div> : null
      })()}

      {open && (
        <div className="mt-2 pt-2 border-t border-border/50 space-y-2">
          {detailContent}
        </div>
      )}
      </div>
    </div>
  )
}

function SeriesRow({ series, seriesCategories, qc, xcCredentials, selected, onToggleSelect, mode = 'list', onToggleArchived, onRemoveFromCategory }: {
  series: Series
  seriesCategories: Category[]
  qc: ReturnType<typeof useQueryClient>
  xcCredentials?: XcCredentials
  selected: boolean
  onToggleSelect: (shiftKey: boolean) => void
  mode?: 'list' | 'grid'
  onToggleArchived: () => void
  // set only while a category filter is on: takes this title out of that one category (stays in the pool)
  onRemoveFromCategory?: () => void
}) {
  const [open, setOpen] = useState(false)
  const [categoryPick, setCategoryPick] = useState('')
  const [renameForm, setRenameForm] = useState<{ name: string; year: string } | null>(null)

  const rename = useMutation({
    mutationFn: () => api.post(`/vod/series/${series.id}/rename/`, {
      name: renameForm!.name, year: renameForm!.year ? Number(renameForm!.year) : undefined,
    }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-series'] })
      setRenameForm(null)
    },
  })

  // See Movie's identical revertToRawName -- series only ever have one
  // raw_name (not one per source, since XC series don't carry a per-source
  // stream_id -- see bulk_import_series's docstring), so no source picker
  // is needed here.
  const revertToRawName = useMutation({
    mutationFn: (name: string) => api.post(`/vod/series/${series.id}/rename/`, { name, year: series.year ?? undefined }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-series'] }),
  })

  // See Movie's identical useTmdbTitle -- same reasoning.
  const useTmdbTitle = useMutation({
    mutationFn: () => api.post(`/vod/series/${series.id}/tmdb-title/`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-series'] }),
  })

  // Episode names from TMDB for just this one series. Always previews first
  // (dry_run) so the user sees the counts before anything is written.
  type EpisodeTitlesResult = { checked: number; renamed: number; no_change: number; skipped_existing: number; unmatched: number; examples: string[]; dry_run: boolean; mode: string }
  const [episodeTitlesPanel, setEpisodeTitlesPanel] = useState<{ replace: boolean; result: EpisodeTitlesResult | null; applied: boolean } | null>(null)
  const episodeTitlesRun = useMutation({
    mutationFn: (v: { replace: boolean; dryRun: boolean }) =>
      api.post(`/vod/series/${series.id}/tmdb-episode-titles/`, null, { params: { mode: v.replace ? 'replace' : 'fill', dry_run: v.dryRun } }).then((r) => r.data as EpisodeTitlesResult),
    onSuccess: (result, v) => {
      setEpisodeTitlesPanel({ replace: v.replace, result, applied: !v.dryRun })
      if (!v.dryRun) qc.invalidateQueries({ queryKey: ['vod-series'] })
    },
  })

  // See Movie's identical clearTmdbId -- same reasoning (GH issue #6).
  const clearTmdbId = useMutation({
    mutationFn: () => api.post(`/vod/series/${series.id}/tmdb-id/clear/`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-series'] }),
  })

  // See Movie's identical setTmdbId -- same reasoning.
  const [tmdbIdForm, setTmdbIdForm] = useState<string | null>(null)
  const setTmdbId = useMutation({
    mutationFn: () => api.post(`/vod/series/${series.id}/tmdb-id/set/`, { tmdb_id: Number(tmdbIdForm) }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['vod-series'] }); setTmdbIdForm(null) },
  })

  // See Movie's identical flagMismatch/resolveMismatch -- same reasoning,
  // covering the series/episode/episode_source granularities here.
  const flagMismatch = useMutation({
    mutationFn: (v: { level: 'series' | 'episode' | 'episode_source'; item_id: number; reason: string }) =>
      api.post('/vod/flag-mismatch/', v),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-series'] }),
  })
  const resolveMismatch = useMutation({
    mutationFn: (v: { level: 'series' | 'episode' | 'episode_source'; item_id: number }) =>
      api.post('/vod/flag-mismatch/resolve/', v),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-series'] }),
  })

  const addPlacement = useMutation({
    mutationFn: () => api.post(`/vod/series/${series.id}/categories/`, { category_id: Number(categoryPick) }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-series'] })
      setCategoryPick('')
    },
  })
  const enrich = useMutation({
    mutationFn: () => api.post(`/vod/series/${series.id}/enrich/`),
    onSuccess:  () => qc.invalidateQueries({ queryKey: ['vod-series'] }),
  })
  const deleteSeries = useMutation({
    mutationFn: () => api.delete(`/vod/series/${series.id}/`),
    onSuccess:  () => qc.invalidateQueries({ queryKey: ['vod-series'] }),
    onError:    (e: any) => notify(e?.response?.data?.detail ?? 'Delete failed.'),
  })
  const toggleAdult = useMutation({
    mutationFn: (is_adult: boolean) => api.post(`/vod/series/${series.id}/adult/`, null, { params: { is_adult } }),
    onSuccess:  () => qc.invalidateQueries({ queryKey: ['vod-series'] }),
  })
  const removePlacement = useMutation({
    mutationFn: (categoryId: number) => api.delete(`/vod/series/${series.id}/categories/${categoryId}/`),
    onSuccess:  () => qc.invalidateQueries({ queryKey: ['vod-series'] }),
  })
  const deleteEpisodeSource = useMutation({
    mutationFn: (v: { episodeId: number; sourceId: number }) => api.delete(`/vod/episodes/${v.episodeId}/sources/${v.sourceId}/`),
    onSuccess:  () => qc.invalidateQueries({ queryKey: ['vod-series'] }),
    onError:    (e: any) => notify(e?.response?.data?.detail ?? 'Delete failed.'),
  })
  // Manual correction for wrong provider-supplied episode metadata (an
  // off-by-one number, a placeholder/garbage name) -- previously the only
  // recourse was deleting the episode's sources and waiting on a re-fetch.
  const [editingEpisodeId, setEditingEpisodeId] = useState<number | null>(null)
  const [episodeForm, setEpisodeForm] = useState({ name: '', season: '', episode: '' })
  const updateEpisode = useMutation({
    mutationFn: (episodeId: number) => api.patch(`/vod/series/episodes/${episodeId}/`, {
      name: episodeForm.name, season_number: Number(episodeForm.season), episode_number: Number(episodeForm.episode),
    }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['vod-series'] }); setEditingEpisodeId(null) },
    onError: (e: any) => notify(e?.response?.data?.detail ?? 'Update episode failed.'),
  })
  const startEditEpisode = (e: Episode) => {
    setEditingEpisodeId(e.id)
    setEpisodeForm({ name: e.name ?? '', season: String(e.season_number), episode: String(e.episode_number) })
  }
  const [movingEpisodeSourceId, setMovingEpisodeSourceId] = useState<number | null>(null)
  const moveEpisodeSource = useMutation({
    mutationFn: (v: { episodeId: number; sourceId: number; targetSeriesId: number; seasonNumber: number; episodeNumber: number; name: string }) =>
      api.post(`/vod/episodes/${v.episodeId}/sources/${v.sourceId}/move/`, {
        target_series_id: v.targetSeriesId, season_number: v.seasonNumber, episode_number: v.episodeNumber, name: v.name,
      }),
    onSuccess:  () => { qc.invalidateQueries({ queryKey: ['vod-series'] }); setMovingEpisodeSourceId(null) },
    onError:    (e: any) => notify(e?.response?.data?.detail ?? 'Move failed.'),
  })
  // Grouped by provider so a provider whose copies of this series are
  // almost entirely broken shows up as one obvious pattern, not something
  // you'd only notice by scrolling every episode -- see
  // list_failing_episode_sources_for_series.
  const failingSourcesQuery = useQuery<{
    source_id: number; provider_id: number; provider_name: string
    episode_id: number; season_number: number; episode_number: number
    consecutive_failures: number; last_failed_at: string | null
  }[]>({
    queryKey: ['vod-series-failing-sources', series.id],
    queryFn: () => api.get(`/vod/series/${series.id}/failing-sources/`).then((r) => r.data),
    enabled: open,
  })
  const removeProviderSources = useMutation({
    mutationFn: (providerId: number) => api.delete(`/vod/series/${series.id}/sources/by-provider/${providerId}/`),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-series'] })
      qc.invalidateQueries({ queryKey: ['vod-series-failing-sources', series.id] })
    },
    onError: (e: any) => notify(e?.response?.data?.detail ?? 'Remove failed.'),
  })

  const detailContent = (
    <>
      {mode === 'list' && <PosterThumb url={series.poster_url} item={{ kind: 'series', id: series.id }} className="w-24 rounded" fallback={null} />}
      <div>
        {renameForm ? (
          <div className="flex items-center gap-1.5 flex-wrap">
            <input
              className={inputCls('flex-1 min-w-32')}
              placeholder="Name"
              value={renameForm.name}
              onChange={(e) => setRenameForm({ ...renameForm, name: e.target.value })}
            />
            <input
              className={inputCls('w-20')}
              type="number"
              placeholder="Year"
              value={renameForm.year}
              onChange={(e) => setRenameForm({ ...renameForm, year: e.target.value })}
            />
            <Button size="sm" disabled={!renameForm.name.trim() || rename.isPending} onClick={() => rename.mutate()}>
              {rename.isPending ? <Loader2 size={12} className="animate-spin" /> : 'Save'}
            </Button>
            <Button size="sm" variant="outline" onClick={() => setRenameForm(null)}>Cancel</Button>
          </div>
        ) : (
          <span className="flex items-center gap-2">
            <button
              className="text-muted-foreground hover:text-foreground underline decoration-dotted"
              onClick={() => setRenameForm({ name: series.name, year: series.year ? String(series.year) : '' })}
            >
              Rename / fix year
            </button>
            {series.content_rating && (
              <span className="text-[10px] font-mono px-1.5 py-0.5 rounded-full bg-muted text-muted-foreground border border-border" title="US TV content rating, from TMDB">
                {series.content_rating}
              </span>
            )}
            {series.tmdb_id && (
              <>
                <span className="text-[10px] font-mono px-1.5 py-0.5 rounded-full bg-muted text-muted-foreground border border-border" title={`TMDB id ${series.tmdb_id}`}>
                  TMDB #{series.tmdb_id}
                </span>
                <button
                  className="text-muted-foreground hover:text-foreground underline decoration-dotted disabled:opacity-50"
                  title="Fetch TMDB's own canonical title (and release year) for this series' confirmed TMDB match and rename to it"
                  disabled={useTmdbTitle.isPending}
                  onClick={() => useTmdbTitle.mutate()}
                >
                  {useTmdbTitle.isPending ? <Loader2 size={11} className="animate-spin inline" /> : 'Use TMDB title'}
                </button>
                <button
                  className="text-muted-foreground hover:text-foreground underline decoration-dotted disabled:opacity-50"
                  title="Preview, then set this series' episode names from TMDB (matched by season + episode number). Only this series is affected."
                  disabled={episodeTitlesRun.isPending}
                  onClick={() => { setEpisodeTitlesPanel({ replace: false, result: null, applied: false }); episodeTitlesRun.mutate({ replace: false, dryRun: true }) }}
                >
                  Use TMDB episode titles
                </button>
                <button
                  className="text-muted-foreground hover:text-destructive underline decoration-dotted disabled:opacity-50"
                  title="Clear this series' TMDB match if it's wrong -- leaves name/year/episodes/poster untouched"
                  disabled={clearTmdbId.isPending}
                  onClick={() => { askConfirm(`Clear the TMDB match (#${series.tmdb_id}) for "${series.name}"? This only removes the match itself.`, () => clearTmdbId.mutate()) }}
                >
                  {clearTmdbId.isPending ? <Loader2 size={11} className="animate-spin inline" /> : 'Clear TMDB match'}
                </button>
              </>
            )}
            {tmdbIdForm !== null ? (
              <span className="flex items-center gap-1">
                <input
                  autoFocus
                  className={inputCls('w-24')}
                  placeholder="TMDB id"
                  value={tmdbIdForm}
                  onChange={(e) => setTmdbIdForm(e.target.value)}
                  onKeyDown={(e) => { if (e.key === 'Enter' && tmdbIdForm.trim()) setTmdbId.mutate(); if (e.key === 'Escape') setTmdbIdForm(null) }}
                />
                <Button size="sm" disabled={!tmdbIdForm.trim() || setTmdbId.isPending} onClick={() => setTmdbId.mutate()}>
                  {setTmdbId.isPending ? <Loader2 size={11} className="animate-spin" /> : 'Save'}
                </Button>
                <Button size="sm" variant="outline" onClick={() => setTmdbIdForm(null)}>Cancel</Button>
              </span>
            ) : (
              <button
                className="text-muted-foreground hover:text-foreground underline decoration-dotted"
                title="Enter the correct TMDB id directly, when you already know it"
                onClick={() => setTmdbIdForm(series.tmdb_id ? String(series.tmdb_id) : '')}
              >
                {series.tmdb_id ? 'Fix TMDB id' : 'Set TMDB id'}
              </button>
            )}
          </span>
        )}
        {rename.isError && <p className="text-destructive">{(rename.error as any)?.response?.data?.detail ?? 'Rename failed'}</p>}
        {useTmdbTitle.isError && <p className="text-destructive">{(useTmdbTitle.error as any)?.response?.data?.detail ?? 'TMDB title fetch failed'}</p>}
        {episodeTitlesRun.isError && <p className="text-destructive">{(episodeTitlesRun.error as any)?.response?.data?.detail ?? 'TMDB episode titles failed'}</p>}
        {episodeTitlesPanel && (
          <div className="rounded border border-border/60 p-2 space-y-1.5">
            <p className="font-medium">TMDB episode titles — this series only</p>
            {episodeTitlesRun.isPending && !episodeTitlesPanel.result && <p className="text-muted-foreground"><Loader2 size={11} className="animate-spin inline mr-1" />Checking TMDB…</p>}
            {episodeTitlesPanel.result && (
              <>
                <p>
                  {episodeTitlesPanel.applied ? 'Renamed' : 'Would rename'} {episodeTitlesPanel.result.renamed} of {episodeTitlesPanel.result.checked} episode(s)
                  {' '}— {episodeTitlesPanel.result.no_change} already match
                  {episodeTitlesPanel.result.skipped_existing > 0 ? `, ${episodeTitlesPanel.result.skipped_existing} kept (already have a name)` : ''}
                  {episodeTitlesPanel.result.unmatched > 0 ? `, ${episodeTitlesPanel.result.unmatched} not on TMDB (left alone)` : ''}.
                </p>
                {episodeTitlesPanel.result.examples.length > 0 && (
                  <ul className="text-muted-foreground list-disc pl-4">
                    {episodeTitlesPanel.result.examples.map((ex) => <li key={ex}>{ex}</li>)}
                  </ul>
                )}
              </>
            )}
            {!episodeTitlesPanel.applied && (
              <label className="flex items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={episodeTitlesPanel.replace}
                  disabled={episodeTitlesRun.isPending}
                  onChange={(e) => episodeTitlesRun.mutate({ replace: e.target.checked, dryRun: true })}
                />
                Replace existing names too (default fills only blank / "Episode N" names)
              </label>
            )}
            <div className="flex items-center gap-1.5">
              {!episodeTitlesPanel.applied && (
                <Button size="sm" disabled={episodeTitlesRun.isPending || !episodeTitlesPanel.result || episodeTitlesPanel.result.renamed === 0}
                  onClick={() => episodeTitlesRun.mutate({ replace: episodeTitlesPanel.replace, dryRun: false })}>
                  {episodeTitlesRun.isPending && episodeTitlesPanel.result ? <Loader2 size={11} className="animate-spin" /> : 'Apply'}
                </Button>
              )}
              <Button size="sm" variant="outline" onClick={() => setEpisodeTitlesPanel(null)}>{episodeTitlesPanel.applied ? 'Done' : 'Cancel'}</Button>
            </div>
          </div>
        )}
        {clearTmdbId.isError && <p className="text-destructive">{(clearTmdbId.error as any)?.response?.data?.detail ?? 'Clear TMDB match failed'}</p>}
        {setTmdbId.isError && <p className="text-destructive">{(setTmdbId.error as any)?.response?.data?.detail ?? 'Set TMDB id failed'}</p>}
        {!series.tmdb_id && <DuplicateIdentityPicker contentType="series" item={series} onSaved={() => undefined} />}
        <div className="flex items-center gap-1.5 mt-1">
          <span className="text-muted-foreground">Wrong content?</span>
          <FlagMismatchControl
            isFlagged={!!series.flagged_mismatch}
            reason={series.flagged_reason}
            pending={flagMismatch.isPending || resolveMismatch.isPending}
            onFlag={(reason) => flagMismatch.mutate({ level: 'series', item_id: series.id, reason })}
            onResolve={() => resolveMismatch.mutate({ level: 'series', item_id: series.id })}
          />
        </div>
        {series.raw_name && series.raw_name !== series.name && (
          <div className="text-[11px] text-muted-foreground flex items-center gap-1.5">
            <span>Provider's original name: "{series.raw_name}"</span>
            <button
              className="underline decoration-dotted hover:text-foreground disabled:opacity-50"
              disabled={revertToRawName.isPending}
              onClick={() => revertToRawName.mutate(series.raw_name!)}
            >
              Revert to this
            </button>
          </div>
        )}
      </div>
      {series.description && <p className="text-muted-foreground">{series.description}</p>}

      {!!failingSourcesQuery.data?.length && (() => {
        const byProvider = new Map<number, { name: string; count: number }>()
        for (const f of failingSourcesQuery.data!) {
          const cur = byProvider.get(f.provider_id) ?? { name: f.provider_name, count: 0 }
          cur.count += 1
          byProvider.set(f.provider_id, cur)
        }
        return (
          <div className="rounded border border-destructive/40 bg-destructive/5 p-2 space-y-1">
            <p className="font-medium text-destructive flex items-center gap-1"><AlertCircle size={12} /> Failing sources</p>
            {[...byProvider.entries()].map(([providerId, info]) => (
              <div key={providerId} className="flex items-center justify-between text-muted-foreground">
                <span>{info.name} — {info.count} episode source{info.count === 1 ? '' : 's'} repeatedly failing</span>
                <Button
                  size="sm" variant="outline"
                  disabled={removeProviderSources.isPending}
                  onClick={() => { askConfirm(`Remove all ${info.count} failing ${info.name} source(s) from "${series.name}"? Can't be undone.`, () => removeProviderSources.mutate(providerId)) }}
                >
                  Remove all
                </Button>
              </div>
            ))}
          </div>
        )
      })()}

      <div>
        <div className="flex flex-wrap items-center gap-2 mb-1">
          <p className="font-medium">Episodes</p>
          {series.episodes.length > 0 && (
            <DownloadMenu
              target={{ series_ids: [series.id] }} label="Download episodes"
              providers={[...new Map(series.episodes.flatMap((e) => e.sources).map((s) => [s.provider_id, { id: s.provider_id, name: s.provider_name }])).values()]}
              seasons={[...new Set(series.episodes.map((e) => e.season_number))].sort((a, b) => a - b)}
            />
          )}
          {series.episodes.length > 0 && (
            <SeriesQualityBatch seriesId={series.id} seasons={[...new Set(series.episodes.map((e) => e.season_number))].sort((a, b) => a - b)} />
          )}
        </div>
        {series.episodes.length === 0 && (
          <p className="text-muted-foreground">No episodes yet — click "Fetch episodes &amp; detail" to pull them from the source provider.</p>
        )}
        {series.episodes.map((e) => (
          <div key={e.id} className="text-muted-foreground">
            {editingEpisodeId === e.id ? (
              <div className="flex items-center gap-1 flex-wrap py-0.5">
                <input className={inputCls('w-12')} placeholder="S" value={episodeForm.season} onChange={(ev) => setEpisodeForm({ ...episodeForm, season: ev.target.value })} />
                <input className={inputCls('w-12')} placeholder="E" value={episodeForm.episode} onChange={(ev) => setEpisodeForm({ ...episodeForm, episode: ev.target.value })} />
                <input
                  className={inputCls('flex-1 min-w-32')}
                  placeholder="Episode name"
                  value={episodeForm.name}
                  onChange={(ev) => setEpisodeForm({ ...episodeForm, name: ev.target.value })}
                  onKeyDown={(ev) => { if (ev.key === 'Enter') updateEpisode.mutate(e.id); if (ev.key === 'Escape') setEditingEpisodeId(null) }}
                />
                <Button size="sm" disabled={updateEpisode.isPending} onClick={() => updateEpisode.mutate(e.id)}>
                  {updateEpisode.isPending ? <Loader2 size={12} className="animate-spin" /> : 'Save'}
                </Button>
                <Button size="sm" variant="outline" onClick={() => setEditingEpisodeId(null)}>Cancel</Button>
              </div>
            ) : (
              <div className="flex items-center justify-between">
                <span>S{e.season_number}E{e.episode_number} — {e.name}{e.in_library && <span title="Already in your library" className="ml-1.5 text-[10px] font-semibold text-lime-500">✓ in library</span>}</span>
                <span className="flex items-center gap-1.5">
                  <button title="Edit episode number/name" className="hover:text-foreground text-[11px] underline decoration-dotted" onClick={() => startEditEpisode(e)}>edit</button>
                  <FlagMismatchControl
                    isFlagged={!!e.flagged_mismatch}
                    reason={e.flagged_reason}
                    pending={flagMismatch.isPending || resolveMismatch.isPending}
                    onFlag={(reason) => flagMismatch.mutate({ level: 'episode', item_id: e.id, reason })}
                    onResolve={() => resolveMismatch.mutate({ level: 'episode', item_id: e.id })}
                  />
                  <PlayButton
                    url={buildStreamUrl('series', e.export_episode_id, 'mp4', xcCredentials)}
                    transcodedUrl={e.sources[0] ? buildTranscodedPreviewSourceUrl('series', e.sources[0].id, xcCredentials) : null}
                    hlsUrl={e.sources[0] ? buildHlsPreviewSourceUrl('series', e.sources[0].id, xcCredentials) : null}
                    title={`${series.name} S${e.season_number}E${e.episode_number} — ${e.name}`}
                  />
                  <CopyUrlButton url={buildStreamUrl('series', e.export_episode_id, 'mp4', xcCredentials)} />
                  <DownloadIconButton body={{ episode_ids: [e.id] }} title="Download this episode" />
                </span>
              </div>
            )}
            {e.sources.map((s) => (
              <div key={s.id} className="pl-3 text-[11px] flex items-center justify-between">
                <span className="flex items-center gap-1">
                  {s.provider_name} → {s.provider_stream_id}
                  {s.provider_category_name && <span className="text-muted-foreground/70">· {s.provider_category_name}</span>}
                  {!!s.consecutive_failures && s.consecutive_failures > 0 && (
                    <span className="text-destructive flex items-center gap-0.5" title={s.last_failed_at ? `Last failed ${new Date(Number(s.last_failed_at) * 1000).toLocaleString()}` : undefined}>
                      <AlertCircle size={10} /> failed {s.consecutive_failures}x
                    </span>
                  )}
                </span>
                <span className="flex items-center gap-1">
                  <QualityCheck key={`${s.id}-${s.probed_at ?? ""}`} kind="episode" source={s} />
                  <LanguageProbe key={`${s.id}-${s.language_probed_at ?? ""}`} kind="episode" source={s} />
                  <DownloadIconButton size={11} body={{ episode_ids: [e.id], source_id: s.id }} title={`Download this copy (${s.provider_name})`} />
                  <FlagMismatchControl
                    isFlagged={!!s.flagged_mismatch}
                    reason={s.flagged_reason}
                    pending={flagMismatch.isPending || resolveMismatch.isPending}
                    onFlag={(reason) => flagMismatch.mutate({ level: 'episode_source', item_id: s.id, reason })}
                    onResolve={() => resolveMismatch.mutate({ level: 'episode_source', item_id: s.id })}
                  />
                  <button
                    title="Move to a different series/episode (fixes a wrong match)"
                    className="hover:text-foreground"
                    onClick={() => setMovingEpisodeSourceId(movingEpisodeSourceId === s.id ? null : s.id)}
                  >
                    <ArrowRightLeft size={11} />
                  </button>
                  <button
                    title="Remove source"
                    className="hover:text-destructive"
                    onClick={() => {
                      const msg = e.sources.length === 1
                        ? `Remove the only source (${s.provider_name}) from S${e.season_number}E${e.episode_number}? This deletes the episode itself -- it has no other source to fall back on. Can't be undone.`
                        : `Remove the ${s.provider_name} source from S${e.season_number}E${e.episode_number}? The episode stays available from its other source(s). Can't be undone.`
                      askConfirm(msg, () => deleteEpisodeSource.mutate({ episodeId: e.id, sourceId: s.id }))
                    }}
                  >
                    <X size={11} />
                  </button>
                </span>
              </div>
            ))}
            {movingEpisodeSourceId != null && e.sources.some((s) => s.id === movingEpisodeSourceId) && (
              <MoveEpisodePicker
                initialSeason={e.season_number}
                initialEpisode={e.episode_number}
                initialName={e.name}
                onCancel={() => setMovingEpisodeSourceId(null)}
                onPick={(v) => moveEpisodeSource.mutate({
                  episodeId: e.id, sourceId: movingEpisodeSourceId,
                  targetSeriesId: v.targetSeriesId, seasonNumber: v.seasonNumber, episodeNumber: v.episodeNumber, name: v.name,
                })}
              />
            )}
          </div>
        ))}
      </div>

      <div>
        <p className="font-medium mb-1">Categories</p>
        {series.placements.map((p) => (
          <div key={p.id} className="flex items-center justify-between text-muted-foreground">
            <span>{p.category_name}</span>
            <button title="Remove from category" className="hover:text-destructive" onClick={() => removePlacement.mutate(p.category_id)}>
              <X size={12} />
            </button>
          </div>
        ))}
        <div className="flex items-center gap-1.5">
          <select className={inputCls()} value={categoryPick} onChange={(e) => setCategoryPick(e.target.value)}>
            <option value="">Category…</option>
            {seriesCategories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
          <Button size="sm" disabled={!categoryPick || addPlacement.isPending} onClick={() => addPlacement.mutate()}>
            <Plus size={12} className="mr-1" /> Place in category
          </Button>
        </div>
      </div>

      <Button size="sm" variant="outline" disabled={enrich.isPending} onClick={() => enrich.mutate()}>
        {enrich.isPending ? <Loader2 size={12} className="animate-spin mr-1" /> : <Sparkles size={12} className="mr-1" />}
        Fetch episodes &amp; detail
      </Button>
    </>
  )

  if (mode === 'grid') {
    return (
      <div className="rounded-xl border border-border bg-card overflow-hidden shadow-sm hover:shadow-lg hover:-translate-y-0.5 hover:border-primary/40 transition-all relative">
        <div className="absolute top-1.5 left-1.5 z-10" onClick={(e) => e.stopPropagation()}>
          <input type="checkbox" checked={selected} onChange={() => {}} onClick={(e) => onToggleSelect(e.shiftKey)} title="Select for bulk placement (shift-click to select a range)" className="w-3.5 h-3.5" />
        </div>
        <button
          title={series.review_excluded ? 'Restore from archive' : 'Archive (removes from every category and hides from the pool)'}
          className="absolute top-1.5 left-7 z-10 bg-background/85 rounded p-0.5 text-muted-foreground hover:text-foreground"
          onClick={(e) => { e.stopPropagation(); onToggleArchived() }}
        >
          {series.review_excluded ? <ArchiveRestore size={12} /> : <Archive size={12} />}
        </button>
        {onRemoveFromCategory && (
          <button
            title="Remove from the selected category (keeps it in the pool)"
            className="absolute top-1.5 left-12 z-10 bg-background/85 rounded p-0.5 text-muted-foreground hover:text-foreground"
            onClick={(e) => { e.stopPropagation(); onRemoveFromCategory() }}
          >
            <FolderMinus size={12} />
          </button>
        )}
        <button className="block w-full text-left relative" onClick={() => setOpen(true)}>
          <PosterThumb
            url={series.poster_url}
            item={{ kind: 'series', id: series.id }}
            className="w-full aspect-[2/3] object-cover"
            fallback={<div className="w-full aspect-[2/3] bg-secondary flex items-center justify-center"><Tv size={24} className="text-muted-foreground" /></div>}
          />
          <div className="absolute inset-x-0 bottom-0 h-2/3 bg-gradient-to-t from-black/85 via-black/35 to-transparent pointer-events-none" />
          {!!series.is_adult && (
            <span className={`absolute ${series.trailer_key ? 'top-8' : 'top-1.5'} right-1.5 z-10 text-white text-[10px] font-bold bg-destructive/90 rounded px-1.5 py-0.5`}>18+</span>
          )}
          <div className="absolute inset-x-0 bottom-0 p-2.5 text-white">
            <p className="font-bold text-[13px] leading-tight line-clamp-2 drop-shadow">{series.name}</p>
            <p className="text-[11px] text-white/70 mt-0.5 flex items-center gap-1.5">{series.year ?? ''}<InLibraryBadge where={series.in_library} /></p>
          </div>
        </button>
        <TrailerBadge trailerKey={series.trailer_key} title={`${series.name}${series.year ? ` (${series.year})` : ''}`} className="absolute top-1.5 right-1.5" />
        <div className="px-2.5 py-1.5 flex items-center justify-between text-[10.5px] text-muted-foreground border-t border-border/60">
          <span>{series.episodes.length} episode{series.episodes.length === 1 ? '' : 's'}</span>
        </div>
        {open && (
          <Modal onClose={() => setOpen(false)} maxWidth="max-w-lg">
            <div className="relative px-4 py-3.5 border-b border-border bg-gradient-to-br from-brand2/25 via-card to-card overflow-hidden">
              <div aria-hidden className="absolute -right-3 -bottom-6 text-[90px] font-extrabold opacity-[0.08] leading-none select-none">
                {series.name.slice(0, 1).toUpperCase()}
              </div>
              <span className="relative text-sm font-bold truncate pr-6 block">{series.name}{series.year ? ` (${series.year})` : ''}</span>
              <span className="relative text-[11px] text-muted-foreground mt-0.5 block">
                {series.episodes.length} episode{series.episodes.length === 1 ? '' : 's'}
              </span>
            </div>
            <div className="p-4 text-xs space-y-2 overflow-y-auto">
              {detailContent}
            </div>
          </Modal>
        )}
      </div>
    )
  }

  return (
    <div className="rounded-lg border border-border bg-card p-2.5 text-xs flex gap-3 shadow-sm hover:border-primary/30 transition-colors">
      <input type="checkbox" className="mt-1 shrink-0" checked={selected} onChange={() => {}} onClick={(e) => onToggleSelect(e.shiftKey)} title="Select for bulk placement (shift-click to select a range)" />
      <PosterThumb
        url={series.poster_url}
        item={{ kind: 'series', id: series.id }}
        className="w-10 h-14 object-cover rounded-md shrink-0"
        fallback={<div className="w-10 h-14 rounded-md shrink-0 bg-secondary flex items-center justify-center"><Tv size={14} className="text-muted-foreground" /></div>}
      />
      <div className="flex-1 min-w-0">
      <div className="flex items-center justify-between">
        <span className="font-semibold text-[13px] flex items-center gap-1.5 cursor-pointer" onClick={() => setOpen(!open)}>
          {open ? <ChevronUp size={12} className="text-muted-foreground" /> : <ChevronDown size={12} className="text-muted-foreground" />}
          {series.name}{series.year ? <span className="text-muted-foreground font-normal"> ({series.year})</span> : ''}
          {!!series.is_adult && <Chip tone="rec">18+</Chip>}
          <InLibraryBadge where={series.in_library} />
        </span>
        <span className="flex items-center gap-2 text-muted-foreground">
          {series.episodes.length} episode{series.episodes.length === 1 ? '' : 's'}
          <button
            title={series.is_adult ? 'Unmark as adult content' : 'Mark as adult content'}
            className={series.is_adult ? 'text-destructive' : 'text-muted-foreground hover:text-destructive'}
            onClick={() => toggleAdult.mutate(!series.is_adult)}
          >
            18+
          </button>
          {onRemoveFromCategory && (
            <button
              title="Remove from the selected category (keeps it in the pool)"
              className="text-muted-foreground hover:text-foreground"
              onClick={onRemoveFromCategory}
            >
              <FolderMinus size={12} />
            </button>
          )}
          <button
            title={series.review_excluded ? 'Restore from archive' : 'Archive (removes from every category and hides from the pool)'}
            className="text-muted-foreground hover:text-foreground"
            onClick={onToggleArchived}
          >
            {series.review_excluded ? <ArchiveRestore size={12} /> : <Archive size={12} />}
          </button>
          {(() => {
            const seriesSourceCount = series.episodes.reduce((n, e) => n + e.sources.length, 0)
            return (
              <button
                title={seriesSourceCount > 0
                  ? `Has ${seriesSourceCount} active episode source(s) — the next catalog sync would just re-import it fresh. Archive instead; only sourceless orphans can be deleted.`
                  : 'Delete series (sourceless orphan)'}
                className={seriesSourceCount > 0 ? 'text-muted-foreground/40 cursor-not-allowed' : 'text-muted-foreground hover:text-destructive'}
                disabled={seriesSourceCount > 0}
                onClick={() => { askConfirm(`Delete "${series.name}"? This removes all its episodes and category placements. It has no sources, so nothing will bring it back on the next sync.`, () => deleteSeries.mutate()) }}
              >
                <Trash2 size={12} />
              </button>
            )
          })()}
        </span>
      </div>
      {series.import_provider_name && (
        <div className="flex flex-wrap items-center gap-1 mt-1.5">
          <Chip>matched: {series.import_provider_name}</Chip>
        </div>
      )}
      {series.genre && <div className="text-muted-foreground mt-0.5">genre: {series.genre}</div>}
      {(() => {
        const cats = [...new Set(series.episodes?.flatMap((e) => e.sources?.map((s) => s.provider_category_name) ?? []).filter(Boolean) ?? [])]
        return cats.length > 0 ? <div className="text-muted-foreground mt-0.5">provider category: {cats.join(', ')}</div> : null
      })()}

      {open && (
        <div className="mt-2 pt-2 border-t border-border/50 space-y-2">
          {detailContent}
        </div>
      )}
      </div>
    </div>
  )
}

// Category management scoped to one content type at a time -- opened from
// the Movies or TV Shows tab's own toolbar, so it always shows just the
// categories relevant to whatever you're already browsing (manual, smart,
// and TMDB-synced alike -- unlike the old unified card, TMDB-synced
// categories are included here too, so "View" works for them without a tab
// switch). Fully self-contained: declares its own copies of the category
// mutations (same endpoints as the ones vod_manager's "TMDB Lists" section
// still uses directly) rather than threading ~10 mutation objects down as
// props -- consistent with how every other row/item component in this file
// (MovieRow, SeriesRow, NeedsReviewRow) already owns its own mutations.
function CategoriesModal({ contentType, categories, qc, onView, onClose }: {
  contentType: 'movie' | 'series'
  categories: Category[]
  qc: ReturnType<typeof useQueryClient>
  onView: (categoryId: number) => void
  onClose: () => void
}) {
  const [categoryForm, setCategoryForm] = useState({
    name: '', is_smart: false,
    rule: newRuleForm(),
  })
  // editing a smart category's rule (one row open at a time)
  const [editRuleId, setEditRuleId] = useState<number | null>(null)
  const [editRule, setEditRule] = useState<RuleForm>(newRuleForm())
  const [pruneOnSave, setPruneOnSave] = useState(true)
  // The global List Sync interval lives in Configuration -> Refresh Schedule; show its current value here so
  // "global" on a category's schedule dropdown isn't a mystery.
  const refreshSettings = useQuery<RefreshSettings>({
    queryKey: ['vod-refresh-settings'],
    queryFn: () => api.get('/vod/refresh-settings/').then((r) => r.data),
    staleTime: 30000,
  })
  const globalSyncSecs = refreshSettings.data?.tmdb_sync_interval_seconds ?? null
  const globalSyncText = globalSyncSecs ? `every ${+(globalSyncSecs / 3600).toFixed(1)}h` : 'off'
  const addCategory = useMutation({
    mutationFn: () => api.post('/vod/categories/', {
      name: categoryForm.name,
      content_type: contentType,
      is_smart: categoryForm.is_smart,
      rule_json: categoryForm.is_smart ? buildRuleJson(categoryForm.rule) : null,
    }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-categories'] })
      setCategoryForm({ name: '', is_smart: false, rule: newRuleForm() })
    },
  })
  const deleteCategory = useMutation({
    mutationFn: (id: number) => api.delete(`/vod/categories/${id}/`),
    onSuccess:  () => qc.invalidateQueries({ queryKey: ['vod-categories'] }),
  })
  const setCategorySortOrder = useMutation({
    mutationFn: ({ id, sort_order }: { id: number; sort_order: number }) =>
      api.post(`/vod/categories/${id}/sort-order/`, null, { params: { sort_order } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-categories'] }),
  })
  const renameCategory = useMutation({
    mutationFn: ({ id, name }: { id: number; name: string }) =>
      api.post(`/vod/categories/${id}/name/`, null, { params: { name } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-categories'] }),
  })
  const [categoryActiveError, setCategoryActiveError] = useState<string | null>(null)
  const setCategoryActive = useMutation({
    mutationFn: ({ id, is_active }: { id: number; is_active: boolean }) =>
      api.post(`/vod/categories/${id}/active/`, null, { params: { is_active } }),
    onSuccess: () => {
      setCategoryActiveError(null)
      qc.invalidateQueries({ queryKey: ['vod-categories'] })
    },
    onError: (e: any) => setCategoryActiveError(e?.response?.data?.detail ?? e.message),
  })
  const [categoryScheduleError, setCategoryScheduleError] = useState<string | null>(null)
  const setCategorySchedule = useMutation({
    mutationFn: ({ id, start_mmdd, end_mmdd }: { id: number; start_mmdd: string | null; end_mmdd: string | null }) =>
      api.post(`/vod/categories/${id}/schedule/`, null, { params: { start_mmdd: start_mmdd ?? undefined, end_mmdd: end_mmdd ?? undefined } }),
    onSuccess: () => {
      setCategoryScheduleError(null)
      qc.invalidateQueries({ queryKey: ['vod-categories'] })
    },
    onError: (e: any) => setCategoryScheduleError(e?.response?.data?.detail ?? e.message),
  })
  function promptSchedule(c: Category) {
    const start = window.prompt(
      `Annual auto-enable date for "${c.name}" (MM-DD, e.g. 10-01 for Oct 1). Leave blank to clear the schedule entirely.`,
      c.schedule_start_mmdd ?? '',
    )
    if (start === null) return
    if (!start.trim()) {
      setCategorySchedule.mutate({ id: c.id, start_mmdd: null, end_mmdd: null })
      return
    }
    const end = window.prompt(
      `Annual auto-disable date for "${c.name}" (MM-DD, e.g. 11-01 for Nov 1):`,
      c.schedule_end_mmdd ?? '',
    )
    if (end === null) return
    setCategorySchedule.mutate({ id: c.id, start_mmdd: start.trim(), end_mmdd: end.trim() })
  }

  // ── Multi-select (search + Select/Deselect visible + shift-click) ──
  // Same Dispatcharr-style pattern as the provider Exclude Categories
  // modal -- a generic selection, with separate bulk-action buttons below
  // consuming whatever's currently selected (not tied to one single action).
  const [categorySearch, setCategorySearch] = useState('')
  const [categoryShowFilter, setCategoryShowFilter] = useState<'all' | 'selected' | 'unselected'>('all')
  const [selectedCategoryIds, setSelectedCategoryIds] = useState<Set<number>>(new Set())
  const [categoryLastClickedIndex, setCategoryLastClickedIndex] = useState<number | null>(null)
  const [categoryCountSort, setCategoryCountSort] = useState<'order' | 'most' | 'fewest'>('order')
  const [categoryEmptyOnly, setCategoryEmptyOnly] = useState(false)
  const emptyCategoryCount = categories.filter((c) => (c.item_count ?? 0) === 0).length
  const visibleCategories = categories.filter((c) => {
    if (categorySearch && !c.name.toLowerCase().includes(categorySearch.toLowerCase())) return false
    if (categoryShowFilter === 'selected' && !selectedCategoryIds.has(c.id)) return false
    if (categoryShowFilter === 'unselected' && selectedCategoryIds.has(c.id)) return false
    if (categoryEmptyOnly && (c.item_count ?? 0) !== 0) return false
    return true
  }).sort((a, b) => categoryCountSort === 'order' ? 0
    : categoryCountSort === 'most' ? (b.item_count ?? 0) - (a.item_count ?? 0)
    : (a.item_count ?? 0) - (b.item_count ?? 0))
  function toggleCategorySelected(id: number, index: number, shiftKey: boolean) {
    const willBeChecked = !selectedCategoryIds.has(id)
    const next = new Set(selectedCategoryIds)
    if (shiftKey && categoryLastClickedIndex != null) {
      const [start, end] = [categoryLastClickedIndex, index].sort((a, b) => a - b)
      for (let j = start; j <= end; j++) {
        const cid = visibleCategories[j]?.id
        if (cid == null) continue
        if (willBeChecked) next.add(cid); else next.delete(cid)
      }
    } else {
      if (willBeChecked) next.add(id); else next.delete(id)
    }
    setSelectedCategoryIds(next)
    setCategoryLastClickedIndex(index)
  }
  const [categoryBulkError, setCategoryBulkError] = useState<string | null>(null)
  const [categoryBulkResult, setCategoryBulkResult] = useState<string | null>(null)
  const bulkSetCategoriesActive = useMutation({
    mutationFn: (is_active: boolean) => api.post('/vod/categories/bulk-active/', { category_ids: [...selectedCategoryIds], is_active }),
    onSuccess: (r, is_active) => {
      setCategoryBulkError(null)
      setCategoryBulkResult(`${is_active ? 'Enabled' : 'Disabled'} ${r.data.changed} categor${r.data.changed === 1 ? 'y' : 'ies'}.`)
      setSelectedCategoryIds(new Set())
      qc.invalidateQueries({ queryKey: ['vod-categories'] })
    },
    onError: (e: any) => { setCategoryBulkResult(null); setCategoryBulkError(e?.response?.data?.detail ?? e.message) },
  })
  const bulkDeleteCategories = useMutation({
    mutationFn: () => api.post('/vod/categories/bulk-delete/', { category_ids: [...selectedCategoryIds] }),
    onSuccess: (r) => {
      setCategoryBulkError(null)
      setCategoryBulkResult(`Deleted ${r.data.deleted} categor${r.data.deleted === 1 ? 'y' : 'ies'}.`)
      setSelectedCategoryIds(new Set())
      qc.invalidateQueries({ queryKey: ['vod-categories'] })
    },
    onError: (e: any) => { setCategoryBulkResult(null); setCategoryBulkError(e?.response?.data?.detail ?? e.message) },
  })

  const [tmdbSyncResult, setTmdbSyncResult] = useState<string | null>(null)
  const syncCategoryNow = useMutation({
    mutationFn: (id: number) => api.post(`/vod/categories/${id}/sync-now/`),
    onSuccess: (r) => {
      const removedNote = r.data.removed ? `, ${r.data.removed} removed (mirror mode)` : ''
      const errorNote = r.data.source_errors ? ` — source error(s): ${Object.values(r.data.source_errors).join('; ')}` : ''
      setTmdbSyncResult(`List had ${r.data.list_total}: ${r.data.found_in_pool} in pool (${r.data.newly_placed} newly placed), ${r.data.not_in_pool} not in pool${removedNote}.${errorNote}`)
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
      qc.invalidateQueries({ queryKey: ['vod-series'] })
      qc.invalidateQueries({ queryKey: ['vod-categories'] })
    },
    onError: (e: any) => setTmdbSyncResult(`Sync failed: ${e?.response?.data?.detail ?? e.message}`),
  })

  // ── Multi-source list sync: attach any mix of TMDB List / MDBList
  // sources directly to any existing category (custom or smart), with an
  // add_only/mirror mode toggle -- see vod_list_sync.py's module docstring.
  const [listSyncOpenId, setListSyncOpenId] = useState<number | null>(null)
  const [newSourceKind, setNewSourceKind] = useState<'tmdb_list' | 'mdblist' | 'tmdb_chart'>('tmdb_list')
  // TMDB's built-in browse charts -- live, so a category linked to one stays
  // current on the normal list-sync schedule (see tmdb_sync.CHARTS).
  const TMDB_CHARTS: Record<string, string> = {
    'movie/top_rated': 'Top Rated Movies', 'movie/popular': 'Popular Movies',
    'movie/now_playing': 'Now Playing Movies', 'movie/upcoming': 'Upcoming Movies',
    'tv/top_rated': 'Top Rated TV Shows', 'tv/popular': 'Popular TV Shows',
    'tv/airing_today': 'TV Airing Today', 'tv/on_the_air': 'TV On The Air',
  }
  const sourceLabel = (s: string) => (s.startsWith('tmdb_chart:') ? `TMDB chart: ${TMDB_CHARTS[s.slice(11)] ?? s.slice(11)}` : s)
  const [newSourceRef, setNewSourceRef] = useState('')
  const setSyncSources = useMutation({
    mutationFn: ({ id, sources }: { id: number; sources: string[] }) =>
      api.post(`/vod/categories/${id}/sync-sources/`, { sources }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-categories'] }),
  })
  const setSyncMode = useMutation({
    mutationFn: ({ id, sync_mode }: { id: number; sync_mode: 'add_only' | 'mirror' }) =>
      api.post(`/vod/categories/${id}/sync-mode/`, null, { params: { sync_mode } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-categories'] }),
  })
  function parseCategorySources(c: Category): string[] {
    if (c.sync_sources) { try { return JSON.parse(c.sync_sources) } catch { /* fall through */ } }
    return c.sync_source ? [c.sync_source] : []
  }

  const [evaluateResult, setEvaluateResult] = useState<string | null>(null)
  const evaluateCategory = useMutation({
    mutationFn: (id: number) => api.post(`/vod/categories/${id}/evaluate/`),
    onSuccess: (r) => {
      setEvaluateResult(`Evaluated ${r.data.evaluated}: ${r.data.matched} matched, ${r.data.newly_placed} newly placed.`)
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
      qc.invalidateQueries({ queryKey: ['vod-series'] })
    },
  })
  const saveRule = useMutation({
    mutationFn: (v: { id: number; rule: RuleForm; prune: boolean }) =>
      api.post(`/vod/categories/${v.id}/rule/`, { rule_json: buildRuleJson(v.rule), prune: v.prune }).then((r) => r.data as { matched: number; newly_placed: number; pruned: number }),
    onSuccess: (r) => {
      setEvaluateResult(`Rule saved: ${r.matched} match, ${r.newly_placed} added${r.pruned ? `, ${r.pruned} removed` : ''}.`)
      setEditRuleId(null)
      qc.invalidateQueries({ queryKey: ['vod-categories'] })
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
      qc.invalidateQueries({ queryKey: ['vod-series'] })
    },
    onError: (e: any) => setEvaluateResult(e?.response?.data?.detail ?? e?.message ?? 'Request failed.'),
  })
  const setCategoryEvalSchedule = useMutation({
    mutationFn: ({ id, schedule_interval_seconds, use_ai_evaluation }: { id: number; schedule_interval_seconds: number | null; use_ai_evaluation: boolean }) =>
      api.post(`/vod/categories/${id}/eval-schedule/`, { schedule_interval_seconds, use_ai_evaluation }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-categories'] })
    },
  })
  const [aiRuleDescription, setAiRuleDescription] = useState('')
  const [aiRuleSuggestion, setAiRuleSuggestion] = useState<{ name: string; match: string; conditions: { field: string; op: string; value: string }[] } | null>(null)
  const suggestAiRule = useMutation({
    mutationFn: () => api.post('/vod/ai/suggest-category-rule/', { description: aiRuleDescription, content_type: contentType }),
    onSuccess: (r) => setAiRuleSuggestion(r.data),
  })
  const createCategoryFromAiRule = useMutation({
    mutationFn: () => api.post('/vod/categories/', {
      name: aiRuleSuggestion!.name,
      content_type: contentType,
      is_smart: true,
      rule_json: JSON.stringify({ match: aiRuleSuggestion!.match, conditions: aiRuleSuggestion!.conditions }),
    }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-categories'] })
      setAiRuleSuggestion(null)
      setAiRuleDescription('')
    },
  })
  const [aiEvaluateResult, setAiEvaluateResult] = useState<string | null>(null)
  const aiEvaluateCategory = useMutation({
    mutationFn: ({ id, description, search }: { id: number; description: string; search?: string }) =>
      api.post(`/vod/categories/${id}/ai-evaluate/`, { description, search }),
    onSuccess: (r) => {
      const capNote = r.data.capped ? ` (capped at ${r.data.considered} of ${r.data.total_before_cap} candidates — narrow it with a rule pre-filter or run again)` : ''
      setAiEvaluateResult(`AI reviewed ${r.data.considered} candidate(s): ${r.data.matched} matched, ${r.data.newly_placed} newly placed.${capNote}`)
      qc.invalidateQueries({ queryKey: ['vod-categories'] })
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
      qc.invalidateQueries({ queryKey: ['vod-series'] })
    },
    onError: (e: any) => setAiEvaluateResult(`AI evaluation failed: ${e?.response?.data?.detail ?? e.message}`),
  })
  function promptAiEvaluate(c: Category) {
    const description = window.prompt(
      `Describe what belongs in "${c.name}" in plain English (AI judges actual titles against this — good for criteria a field rule can't express, e.g. mood, plot, audience fit):`,
      c.ai_description ?? '',
    )
    if (!description || !description.trim()) return
    // Real bug found live 2026-09-06: the AI can only judge candidates it's
    // actually shown -- without this category's own rule_json (a real SQL
    // pre-filter) or a name-keyword search to narrow the field, the backend
    // has no way to build a meaningful candidate set and used to silently
    // fall back to an arbitrary "first N by id" slice, producing garbage
    // matches. A smart category with a saved rule already works with no
    // extra input; one without a rule needs a keyword here instead.
    let search: string | undefined
    if (!c.rule_json) {
      const kw = window.prompt(
        `"${c.name}" has no saved rule to narrow candidates by, so the AI needs a name keyword to search within first (e.g. "halloween"). It can only judge titles matching this keyword:`,
      )
      if (!kw || !kw.trim()) return
      search = kw.trim()
    }
    aiEvaluateCategory.mutate({ id: c.id, description: description.trim(), search })
  }

  return (
    <Modal onClose={onClose} maxWidth="max-w-xl">
      <div className="flex items-center justify-between px-4 py-2.5 border-b border-border">
        <span className="text-sm font-medium">{contentType === 'movie' ? 'Movie Categories' : 'TV Show Categories'}</span>
      </div>
      <div className="p-4 text-xs space-y-3 overflow-y-auto">
        {categories.some((c) => !c.is_smart && !!(c.sync_source || c.sync_sources)) && (
          <p className="text-muted-foreground">
            List-linked categories only update when you click Sync now, unless they have a schedule. The dropdown on each one picks hourly
            to weekly; <b>global</b> follows <b>List Sync (hrs)</b> under <b>Configuration → Refresh Schedule</b>, which is currently <b>{globalSyncText}</b>.
          </p>
        )}
        {categories.length > 1 && (
          <>
            <div className="flex items-center gap-1.5">
              <input
                className={inputCls('flex-1')}
                placeholder="Search categories…"
                value={categorySearch}
                onChange={(e) => setCategorySearch(e.target.value)}
              />
              <div className="flex items-center gap-0.5 rounded border border-border p-0.5">
                {(['all', 'selected', 'unselected'] as const).map((f) => (
                  <button
                    key={f}
                    className={`px-1.5 py-0.5 rounded text-[10px] transition-colors ${categoryShowFilter === f ? 'bg-accent text-foreground' : 'text-muted-foreground hover:text-foreground'}`}
                    onClick={() => setCategoryShowFilter(f)}
                  >
                    {f === 'all' ? 'All' : f === 'selected' ? 'Selected' : 'Unselected'}
                  </button>
                ))}
              </div>
            </div>
            <div className="flex items-center gap-1.5 text-[10px] text-muted-foreground">
              <span>{categories.length} categories · {emptyCategoryCount} empty</span>
              <label className="flex items-center gap-1 cursor-pointer">
                <input type="checkbox" checked={categoryEmptyOnly} onChange={(e) => setCategoryEmptyOnly(e.target.checked)} />
                Empty only
              </label>
              <select
                className={inputCls('w-28 text-[10px]')}
                value={categoryCountSort}
                onChange={(e) => setCategoryCountSort(e.target.value as 'order' | 'most' | 'fewest')}
                title="Sort categories by how many titles they contain"
              >
                <option value="order">Sort: default order</option>
                <option value="most">Sort: most titles</option>
                <option value="fewest">Sort: fewest titles</option>
              </select>
            </div>
            <div className="flex items-center gap-1.5">
              <button
                className="text-muted-foreground hover:text-foreground underline decoration-dotted"
                onClick={() => setSelectedCategoryIds(new Set([...selectedCategoryIds, ...visibleCategories.map((c) => c.id)]))}
              >
                Select visible ({visibleCategories.length})
              </button>
              <button
                className="text-muted-foreground hover:text-foreground underline decoration-dotted"
                onClick={() => { const next = new Set(selectedCategoryIds); visibleCategories.forEach((c) => next.delete(c.id)); setSelectedCategoryIds(next) }}
              >
                Deselect visible ({visibleCategories.filter((c) => selectedCategoryIds.has(c.id)).length})
              </button>
              <span className="text-muted-foreground ml-auto">{selectedCategoryIds.size} selected total · shift-click to select a range</span>
            </div>
          </>
        )}
        {selectedCategoryIds.size > 0 && (
          <div className="flex flex-wrap items-center gap-1.5 rounded border border-border/50 bg-muted/30 px-2 py-1.5">
            <Button size="sm" variant="outline" disabled={bulkSetCategoriesActive.isPending} onClick={() => bulkSetCategoriesActive.mutate(true)}>
              <Power size={12} className="mr-1" /> Enable selected
            </Button>
            <Button size="sm" variant="outline" disabled={bulkSetCategoriesActive.isPending} onClick={() => bulkSetCategoriesActive.mutate(false)}>
              <PowerOff size={12} className="mr-1" /> Disable selected
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={bulkDeleteCategories.isPending}
              onClick={() => { askConfirm(`Delete ${selectedCategoryIds.size} categor${selectedCategoryIds.size === 1 ? 'y' : 'ies'}? Items stay in the pool, just unplaced from these categories.`, () => bulkDeleteCategories.mutate()) }}
            >
              <Trash2 size={12} className="mr-1" /> Delete selected
            </Button>
            {categoryBulkError && <span className="text-destructive">{categoryBulkError}</span>}
            {categoryBulkResult && <span className="text-muted-foreground">{categoryBulkResult}</span>}
          </div>
        )}
        <ul className="space-y-0.5">
          {visibleCategories.map((c, i) => (
            <Fragment key={c.id}>
            <li className={`flex items-center justify-between gap-2 ${!c.is_active ? 'opacity-50' : ''}`}>
              <span className="flex items-center gap-1 min-w-0">
                <input
                  type="checkbox"
                  className="shrink-0"
                  checked={selectedCategoryIds.has(c.id)}
                  onChange={() => {}}
                  onClick={(e) => toggleCategorySelected(c.id, i, e.shiftKey)}
                />
                <input
                  className={inputCls('w-32')}
                  defaultValue={c.name}
                  key={c.name}
                  title="Rename category"
                  onBlur={(e) => {
                    const v = e.target.value.trim()
                    if (v && v !== c.name) renameCategory.mutate({ id: c.id, name: v })
                  }}
                />
                <span
                  className={`shrink-0 tabular-nums rounded px-1 text-[10px] ${(c.item_count ?? 0) === 0 ? 'bg-destructive/15 text-destructive' : 'bg-accent text-muted-foreground'}`}
                  title={`${c.item_count ?? 0} ${contentType === 'movie' ? 'movie' : 'series'} in this category`}
                >
                  {(c.item_count ?? 0).toLocaleString()}
                </span>
                {!!c.is_smart && <span className="text-muted-foreground"> (smart)</span>}
                {parseCategorySources(c).length > 0 && (
                  <span className="text-muted-foreground"> ({parseCategorySources(c).length} list source{parseCategorySources(c).length === 1 ? '' : 's'}{c.sync_mode === 'mirror' ? ', mirror' : ''})</span>
                )}
              </span>
              <span className="flex items-center gap-1.5">
                <input
                  className={inputCls('w-12')}
                  type="number"
                  title="Sort order (lower shows first in Dispatcharr)"
                  defaultValue={c.sort_order}
                  key={c.sort_order}
                  onBlur={(e) => {
                    const v = Number(e.target.value) || 0
                    if (v !== c.sort_order) setCategorySortOrder.mutate({ id: c.id, sort_order: v })
                  }}
                />
                {!c.is_smart && !!(c.sync_source || c.sync_sources) && (
                  <select
                    className={inputCls('w-28 text-[10px]')}
                    title={`How often this category re-syncs from its list. "global" follows List Sync (hrs) under Configuration → Refresh Schedule (currently ${globalSyncText}; off by default, which means only Sync now updates it).`}
                    value={c.schedule_interval_seconds ? String(c.schedule_interval_seconds) : ''}
                    onChange={(e) => {
                      const v = e.target.value
                      setCategoryEvalSchedule.mutate({ id: c.id, schedule_interval_seconds: v ? Number(v) : null, use_ai_evaluation: false })
                    }}
                  >
                    <option value="">{globalSyncSecs ? `global (${globalSyncText})` : 'global (off)'}</option>
                    <option value="3600">hourly</option>
                    <option value="21600">every 6h</option>
                    <option value="86400">daily</option>
                    <option value="604800">weekly</option>
                  </select>
                )}
                {!!c.is_smart && parseRuleForm(c.rule_json) && (
                  <button
                    title="Edit this rule"
                    className={editRuleId === c.id ? 'text-primary hover:text-foreground' : 'text-muted-foreground hover:text-foreground'}
                    onClick={() => {
                      if (editRuleId === c.id) { setEditRuleId(null); return }
                      setEditRule(parseRuleForm(c.rule_json)!); setPruneOnSave(true); setEditRuleId(c.id)
                    }}
                  >
                    <Pencil size={12} />
                  </button>
                )}
                {!!c.is_smart && (
                  <button title="Evaluate rule now" className="text-muted-foreground hover:text-foreground" disabled={evaluateCategory.isPending} onClick={() => evaluateCategory.mutate(c.id)}>
                    <Zap size={12} />
                  </button>
                )}
                {!!c.is_smart && (
                  <select
                    className={inputCls('w-20 text-[10px]')}
                    title="Recurring auto-evaluation schedule. AI-assisted scheduling only applies if this rule also has an AI Evaluate description saved (the Sparkles button) -- real recurring API cost, opt in deliberately."
                    value={c.schedule_interval_seconds ? `${c.schedule_interval_seconds}:${c.use_ai_evaluation ? 'ai' : 'rule'}` : ''}
                    onChange={(e) => {
                      const v = e.target.value
                      if (!v) { setCategoryEvalSchedule.mutate({ id: c.id, schedule_interval_seconds: null, use_ai_evaluation: false }); return }
                      const [secs, mode] = v.split(':')
                      setCategoryEvalSchedule.mutate({ id: c.id, schedule_interval_seconds: Number(secs), use_ai_evaluation: mode === 'ai' })
                    }}
                  >
                    <option value="">manual only</option>
                    <option value="3600:rule">hourly</option>
                    <option value="21600:rule">every 6h</option>
                    <option value="86400:rule">daily</option>
                    <option value="3600:ai">hourly (AI)</option>
                    <option value="21600:ai">every 6h (AI)</option>
                    <option value="86400:ai">daily (AI)</option>
                  </select>
                )}
                <button
                  title={c.ai_description ? `AI Evaluate — "${c.ai_description}"` : 'AI Evaluate (judges actual titles against a plain-English description)'}
                  className="text-muted-foreground hover:text-foreground"
                  disabled={aiEvaluateCategory.isPending}
                  onClick={() => promptAiEvaluate(c)}
                >
                  <Sparkles size={12} />
                </button>
                <button
                  title="Manage list sync sources (TMDB List / MDBList, any mix)"
                  className={parseCategorySources(c).length > 0 ? 'text-primary hover:text-foreground' : 'text-muted-foreground hover:text-foreground'}
                  onClick={() => { setListSyncOpenId(listSyncOpenId === c.id ? null : c.id); setNewSourceRef('') }}
                >
                  <List size={12} />
                </button>
                {parseCategorySources(c).length > 0 && (
                  <button title="Sync from its list source(s) now" className="text-muted-foreground hover:text-foreground" disabled={syncCategoryNow.isPending} onClick={() => syncCategoryNow.mutate(c.id)}>
                    <RefreshCw size={12} />
                  </button>
                )}
                <button
                  title={contentType === 'movie' ? 'View movies in this category' : 'View series in this category'}
                  className="text-muted-foreground hover:text-foreground"
                  onClick={() => onView(c.id)}
                >
                  <Eye size={12} />
                </button>
                <button
                  title={c.is_active ? 'Disable — stops exporting to Dispatcharr, keeps everything for later (e.g. a seasonal category)' : 'Enable — resumes exporting to Dispatcharr'}
                  className={c.is_active ? 'text-muted-foreground hover:text-foreground' : 'text-amber-500 hover:text-foreground'}
                  disabled={setCategoryActive.isPending}
                  onClick={() => setCategoryActive.mutate({ id: c.id, is_active: !c.is_active })}
                >
                  {c.is_active ? <Power size={12} /> : <PowerOff size={12} />}
                </button>
                <button
                  title={c.schedule_start_mmdd ? `Annual schedule: enable ${c.schedule_start_mmdd} → disable ${c.schedule_end_mmdd}` : 'Set an annual enable/disable schedule (e.g. a seasonal category)'}
                  className={c.schedule_start_mmdd ? 'text-primary hover:text-foreground' : 'text-muted-foreground hover:text-foreground'}
                  disabled={setCategorySchedule.isPending}
                  onClick={() => promptSchedule(c)}
                >
                  <CalendarClock size={12} />
                </button>
                <button title="Delete category" className="text-muted-foreground hover:text-destructive" onClick={() => { askConfirm(`Delete category "${c.name}"? Items stay in the pool, just unplaced from this category.`, () => deleteCategory.mutate(c.id)) }}>
                  <Trash2 size={12} />
                </button>
              </span>
            </li>
            {editRuleId === c.id && (
              <li className="rounded border border-border/50 bg-muted/20 p-2 space-y-1.5">
                <RuleFields form={editRule} onChange={setEditRule} />
                <label className="flex items-center gap-1 text-muted-foreground">
                  <input type="checkbox" checked={pruneOnSave} onChange={(e) => setPruneOnSave(e.target.checked)} />
                  Also remove titles that no longer match the new rule
                </label>
                <div className="flex items-center gap-1.5">
                  <Button size="sm" disabled={!ruleComplete(editRule) || saveRule.isPending} onClick={() => saveRule.mutate({ id: c.id, rule: editRule, prune: pruneOnSave })}>{saveRule.isPending ? 'Saving…' : 'Save rule'}</Button>
                  <Button size="sm" variant="outline" onClick={() => setEditRuleId(null)}>Cancel</Button>
                </div>
              </li>
            )}
            {listSyncOpenId === c.id && (
              <li className="rounded border border-border/50 bg-muted/20 p-2 space-y-1.5">
                {parseCategorySources(c).map((s) => (
                  <span key={s} className="inline-flex items-center gap-1 mr-1.5 rounded-full bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground border border-border">
                    {sourceLabel(s)}
                    <button
                      title="Remove this source"
                      className="hover:text-destructive"
                      onClick={() => setSyncSources.mutate({ id: c.id, sources: parseCategorySources(c).filter((x) => x !== s) })}
                    >
                      <X size={10} />
                    </button>
                  </span>
                ))}
                {parseCategorySources(c).length === 0 && <p className="text-muted-foreground">No list sources linked yet.</p>}
                <div className="flex items-center gap-1.5 flex-wrap">
                  <select className={inputCls('w-24')} value={newSourceKind} onChange={(e) => { setNewSourceKind(e.target.value as 'tmdb_list' | 'mdblist' | 'tmdb_chart'); setNewSourceRef('') }}>
                    <option value="tmdb_list">TMDB List</option>
                    <option value="tmdb_chart">TMDB Chart</option>
                    <option value="mdblist">MDBList</option>
                  </select>
                  {newSourceKind === 'tmdb_chart' ? (
                    <select className={inputCls('w-44')} value={newSourceRef} onChange={(e) => setNewSourceRef(e.target.value)}>
                      <option value="">Choose a chart…</option>
                      {Object.entries(TMDB_CHARTS).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
                    </select>
                  ) : (
                    <input
                      className={inputCls('w-28')}
                      placeholder={newSourceKind === 'tmdb_list' ? 'TMDB List ID' : 'MDBList List ID'}
                      value={newSourceRef}
                      onChange={(e) => setNewSourceRef(e.target.value)}
                    />
                  )}
                  {newSourceKind === 'tmdb_chart' && (
                    <p className="basis-full text-[10px] text-muted-foreground">
                      A chart only updates when you click Sync now, unless you set <b>List Sync (hrs)</b> under Configuration → Refresh Schedule.
                      Set the mode below to <b>Mirror</b> to also drop titles that fall off the chart.
                    </p>
                  )}
                  <Button
                    size="sm"
                    disabled={!newSourceRef.trim() || setSyncSources.isPending}
                    onClick={() => {
                      const source = `${newSourceKind}:${newSourceRef.trim()}`
                      setSyncSources.mutate({ id: c.id, sources: [...parseCategorySources(c), source] })
                      setNewSourceRef('')
                    }}
                  >
                    <Plus size={12} className="mr-1" /> Add source
                  </Button>
                  <span className="flex items-center gap-1 ml-2">
                    <span className="text-muted-foreground">On sync:</span>
                    <select
                      className={inputCls('w-32')}
                      value={c.sync_mode}
                      title="add_only: items are added but never removed for falling off a list. mirror: also removes items no longer in any linked list (for a category meant to track a list exactly)."
                      onChange={(e) => setSyncMode.mutate({ id: c.id, sync_mode: e.target.value as 'add_only' | 'mirror' })}
                    >
                      <option value="add_only">Add only</option>
                      <option value="mirror">Mirror (also removes)</option>
                    </select>
                  </span>
                </div>
              </li>
            )}
            </Fragment>
          ))}
          {categories.length === 0 && <p className="text-muted-foreground">No categories yet.</p>}
          {categories.length > 0 && visibleCategories.length === 0 && <p className="text-muted-foreground">No categories match.</p>}
        </ul>
        {categoryScheduleError && <p className="text-destructive">{categoryScheduleError}</p>}
        {categoryActiveError && <p className="text-destructive">{categoryActiveError}</p>}
        {evaluateResult && <p className="text-muted-foreground">{evaluateResult}</p>}
        {aiEvaluateResult && <p className="text-muted-foreground">{aiEvaluateResult}</p>}
        {tmdbSyncResult && <p className="text-muted-foreground">{tmdbSyncResult}</p>}

        <div className="border-t border-border/50 pt-2 flex flex-wrap items-center gap-1.5">
          <input
            className={inputCls()}
            placeholder="Category name"
            value={categoryForm.name}
            onChange={(e) => setCategoryForm({ ...categoryForm, name: e.target.value })}
          />
          <label className="flex items-center gap-1 text-muted-foreground">
            <input type="checkbox" checked={categoryForm.is_smart} onChange={(e) => setCategoryForm({ ...categoryForm, is_smart: e.target.checked })} />
            Smart (rule-based)
          </label>
          <Button size="sm" disabled={!categoryForm.name || (categoryForm.is_smart && !ruleComplete(categoryForm.rule)) || addCategory.isPending} onClick={() => addCategory.mutate()}>
            <Plus size={12} className="mr-1" /> Add
          </Button>
        </div>
        {categoryForm.is_smart && (
          <RuleFields form={categoryForm.rule} onChange={(f) => setCategoryForm({ ...categoryForm, rule: f })} />
        )}

        <div className="border border-border rounded p-2 space-y-1.5">
          <p className="font-medium flex items-center gap-1"><Sparkles size={12} /> Suggest a category with AI</p>
          <p className="text-muted-foreground">
            Describe a category in plain English — Claude proposes a rule using only the fields/ops above (name,
            genre, year, country/language, director, is_adult, content_rating). Review it before creating; nothing
            is saved until you click Create.
          </p>
          <div className="flex flex-wrap items-center gap-1.5">
            <input
              className={inputCls('flex-1 min-w-[14rem]')}
              placeholder='e.g. "90s action movies" or "kid-friendly animated films"'
              value={aiRuleDescription}
              onChange={(e) => setAiRuleDescription(e.target.value)}
            />
            <Button size="sm" variant="outline" disabled={!aiRuleDescription || suggestAiRule.isPending} onClick={() => suggestAiRule.mutate()}>
              {suggestAiRule.isPending ? <Loader2 size={12} className="animate-spin" /> : 'Suggest'}
            </Button>
          </div>
          {suggestAiRule.isError && (
            <p className="text-destructive">{(suggestAiRule.error as any)?.response?.data?.detail ?? (suggestAiRule.error as any)?.message}</p>
          )}
          {aiRuleSuggestion && (
            <div className="space-y-1 border-t border-border/50 pt-1.5">
              <p><span className="text-muted-foreground">Name:</span> {aiRuleSuggestion.name}</p>
              <p className="text-muted-foreground">
                Match {aiRuleSuggestion.match.toUpperCase()} of:{' '}
                {aiRuleSuggestion.conditions.map((c, i) => (
                  <span key={i}>{i > 0 ? ', ' : ''}<code className="bg-muted px-1 rounded">{c.field} {c.op} "{c.value}"</code></span>
                ))}
              </p>
              <div className="flex items-center gap-1.5">
                <Button size="sm" disabled={createCategoryFromAiRule.isPending} onClick={() => createCategoryFromAiRule.mutate()}>
                  {createCategoryFromAiRule.isPending ? <Loader2 size={12} className="animate-spin" /> : 'Create this category'}
                </Button>
                <Button size="sm" variant="outline" onClick={() => setAiRuleSuggestion(null)}>Discard</Button>
              </div>
            </div>
          )}
        </div>
      </div>
    </Modal>
  )
}

// Same per-content-type scoping as CategoriesModal above, reusing
// NeedsReviewRow unchanged.
function NeedsReviewModal({ contentType, items, qc, xcCredentials, onClose }: {
  contentType: 'movie' | 'series'
  items: NeedsReviewItem[]
  qc: ReturnType<typeof useQueryClient>
  xcCredentials?: XcCredentials
  onClose: () => void
}) {
  const [selected, setSelected] = useState<Set<number>>(new Set())
  const bulkAi = useBulkAiJob('/vod/needs-review/bulk-resolve/', '/vod/needs-review/bulk-resolve/')
  useEffect(() => {
    if (bulkAi.job && !bulkAi.job.running) {
      qc.invalidateQueries({ queryKey: ['vod-needs-review'] })
      setSelected(new Set())
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bulkAi.job?.running])

  const toggle = (id: number) => {
    const next = new Set(selected)
    if (next.has(id)) next.delete(id); else next.add(id)
    setSelected(next)
  }

  return (
    <Modal onClose={onClose} maxWidth="max-w-2xl">
      <div className="flex items-center justify-between px-4 py-2.5 border-b border-border">
        <span className="text-sm font-medium">
          Needs Review — {contentType === 'movie' ? 'Movies' : 'TV Shows'} ({items.length})
        </span>
      </div>
      <div className="p-4 text-xs overflow-y-auto space-y-2">
        {items.length === 0 && <p className="text-muted-foreground">Nothing needs review right now.</p>}
        {items.length > 0 && (
          <div className="flex items-center gap-2 flex-wrap rounded border border-primary/30 bg-primary/5 px-2 py-1.5">
            <button className="text-primary hover:underline" onClick={() => setSelected(new Set(items.map((i) => i.id)))}>Select all</button>
            <button className="text-muted-foreground hover:underline" onClick={() => setSelected(new Set())}>Clear</button>
            <span className="text-muted-foreground">{selected.size} selected</span>
            <Button
              size="sm" variant="outline" className="h-7 text-xs ml-auto"
              disabled={selected.size === 0 || bulkAi.starting || !!bulkAi.job?.running}
              title="Searches TMDB for each selected item and confirms the year + TMDB id only when the AI is highly confident — everything else is left for you to review."
              onClick={() => bulkAi.start({ content_type: contentType, ids: Array.from(selected) })}
            >
              {bulkAi.starting || bulkAi.job?.running ? <Loader2 size={11} className="animate-spin mr-1" /> : <Sparkles size={11} className="mr-1" />}
              Bulk resolve with AI ({selected.size})
            </Button>
          </div>
        )}
        {bulkAi.startError && <p className="text-destructive">{bulkAi.startError}</p>}
        {bulkAi.job && <BulkAiJobSummary job={bulkAi.job} labelFor={(r) => r.name ?? `#${r.id}`} />}
        <ul>
          {items.map((item) => (
            <Fragment key={item.id}>
              <li className="pt-1.5 -mb-1.5">
                <label className="flex items-center gap-1.5 text-muted-foreground">
                  <input type="checkbox" checked={selected.has(item.id)} onChange={() => toggle(item.id)} title="Select for bulk AI resolve" />
                  Select
                </label>
              </li>
              <NeedsReviewRow contentType={contentType} item={item} qc={qc} xcCredentials={xcCredentials} />
            </Fragment>
          ))}
        </ul>
      </div>
    </Modal>
  )
}

// Unlike Needs Review (a small hand-curated flag list), missing-artwork can
// be thousands of items -- paginated server-side with its own search, same
// shape as the main Movies/TV Shows lists, rather than ever loading it whole.
function MissingArtworkModal({ contentType, qc, onClose, onOpenDedicated }: {
  contentType: 'movie' | 'series'
  qc: ReturnType<typeof useQueryClient>
  onClose: () => void
  onOpenDedicated: () => void
}) {
  const [search, setSearch] = useState('')
  const [offset, setOffset] = useState(0)
  const [showExcluded, setShowExcluded] = useState(false)
  const [hideAdult, setHideAdult] = useState(true)
  // Free-text search can't isolate "everything in a foreign script" -- this
  // flags any title containing non-Latin-script characters (Arabic, Thai,
  // CJK, Cyrillic, Greek, Hebrew, Devanagari), so a whole language/region's
  // worth of titles can be archived in one "all filtered" action instead of
  // checking them off one at a time.
  const [nonLatinOnly, setNonLatinOnly] = useState(false)
  // Some providers tag language/dub variants with a leading "XX|" code
  // (e.g. "AR| Apex", "ALB| Apex") -- a more precise signal than script
  // detection alone since it also catches Latin-script variants (French,
  // German...), and works for whatever codes THIS deployment's providers
  // actually use rather than a fixed guessed-in-advance language list.
  const [selectedPrefixes, setSelectedPrefixes] = useState<Set<string>>(new Set())
  const prefixesParam = selectedPrefixes.size ? Array.from(selectedPrefixes).join(',') : undefined
  const LIMIT = 25
  const query = useQuery<{ items: MissingArtworkItem[]; total: number }>({
    queryKey: ['vod-missing-artwork', contentType, search, offset, showExcluded, hideAdult, nonLatinOnly, prefixesParam],
    queryFn:  () => api.get('/vod/missing-artwork/', {
      params: { content_type: contentType, search: search || undefined, limit: LIMIT, offset, excluded: showExcluded, hide_adult: hideAdult, script: nonLatinOnly ? 'non_latin' : undefined, prefixes: prefixesParam },
    }).then((r) => r.data),
  })
  const prefixesQuery = useQuery<{ code: string; count: number }[]>({
    queryKey: ['vod-missing-artwork-prefixes', contentType, search, showExcluded, hideAdult, nonLatinOnly],
    queryFn:  () => api.get('/vod/missing-artwork/prefixes/', {
      params: { content_type: contentType, search: search || undefined, excluded: showExcluded, hide_adult: hideAdult, script: nonLatinOnly ? 'non_latin' : undefined },
    }).then((r) => r.data),
  })
  function togglePrefix(code: string) {
    setSelectedPrefixes((prev) => {
      const next = new Set(prev)
      next.has(code) ? next.delete(code) : next.add(code)
      return next
    })
    setOffset(0)
  }

  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set())
  function toggleSelected(id: number) {
    setSelectedIds((prev) => {
      const next = new Set(prev)
      next.has(id) ? next.delete(id) : next.add(id)
      return next
    })
  }

  const [bulkPosterUrl, setBulkPosterUrl] = useState('')
  // Only used for archiving driven by the language/script filters above --
  // "archive all filtered" then only archives a title if a copy also
  // exists in one of these (or unprefixed), never your only copy of it.
  const [keepCodes, setKeepCodes] = useState('')
  const [bulkResult, setBulkResult] = useState<string | null>(null)
  const invalidateAfterBulk = () => {
    qc.invalidateQueries({ queryKey: ['vod-missing-artwork'] })
    qc.invalidateQueries({ queryKey: contentType === 'movie' ? ['vod-movies'] : ['vod-series'] })
    setSelectedIds(new Set())
  }
  const bulkApplyPoster = useMutation({
    mutationFn: (body: { ids?: number[]; search?: string }) =>
      api.post('/vod/missing-artwork/bulk-poster/', {
        content_type: contentType, poster_url: bulkPosterUrl.trim(), excluded: showExcluded,
        script: nonLatinOnly ? 'non_latin' : undefined, prefixes: prefixesParam, ...body,
      }),
    onSuccess: (r) => { setBulkResult(`Applied to ${r.data.applied}.`); setBulkPosterUrl(''); invalidateAfterBulk() },
    onError: (e: any) => setBulkResult(`Failed: ${e?.response?.data?.detail ?? e.message}`),
  })
  const bulkExclude = useMutation({
    mutationFn: (body: { set_excluded: boolean; ids?: number[]; search?: string }) =>
      api.post('/vod/missing-artwork/bulk-exclude/', {
        content_type: contentType, excluded: showExcluded,
        script: nonLatinOnly ? 'non_latin' : undefined, prefixes: prefixesParam,
        keep_codes: keepCodes.trim() || undefined, ...body,
      }),
    onSuccess: (r) => {
      const skipped = r.data.skipped as number | undefined
      setBulkResult(
        `${r.data.changed} updated.` +
        (skipped ? ` ${skipped} skipped (no copy in a kept language) — e.g. ${r.data.skipped_examples.slice(0, 3).join(', ')}` : '')
      )
      invalidateAfterBulk()
    },
    onError: (e: any) => setBulkResult(`Failed: ${e?.response?.data?.detail ?? e.message}`),
  })

  // Read-only preview of what archiving would actually do -- otherwise
  // changing "keep a title if also available as" has no visible effect
  // until after you've already committed, which looks like the field
  // isn't doing anything (only matters once a language/script filter is
  // active -- see the route's identical condition for when this applies).
  type ExcludePreview = { changed: number; skipped: number; skipped_examples: string[] }
  const previewAllFiltered = useQuery<ExcludePreview>({
    queryKey: ['vod-missing-artwork-preview-all', contentType, search, showExcluded, nonLatinOnly, prefixesParam, keepCodes],
    queryFn:  () => api.post('/vod/missing-artwork/bulk-exclude/', {
      content_type: contentType, excluded: showExcluded,
      script: nonLatinOnly ? 'non_latin' : undefined, prefixes: prefixesParam,
      keep_codes: keepCodes.trim() || undefined,
      set_excluded: !showExcluded, search: search || undefined, dry_run: true,
    }).then((r) => r.data),
    enabled: !showExcluded && !!query.data?.total,
  })
  const previewSelected = useQuery<ExcludePreview>({
    queryKey: ['vod-missing-artwork-preview-selected', contentType, showExcluded, nonLatinOnly, prefixesParam, keepCodes, Array.from(selectedIds).join(',')],
    queryFn:  () => api.post('/vod/missing-artwork/bulk-exclude/', {
      content_type: contentType, excluded: showExcluded,
      script: nonLatinOnly ? 'non_latin' : undefined, prefixes: prefixesParam,
      keep_codes: keepCodes.trim() || undefined,
      set_excluded: !showExcluded, ids: Array.from(selectedIds), dry_run: true,
    }).then((r) => r.data),
    enabled: !showExcluded && selectedIds.size > 0,
  })

  const bulkAi = useBulkAiJob('/vod/missing-artwork/bulk-resolve/', '/vod/missing-artwork/bulk-resolve/', '/vod/missing-artwork/bulk-resolve/')
  useEffect(() => {
    if (bulkAi.job && !bulkAi.job.running) invalidateAfterBulk()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bulkAi.job?.running])

  const closeModal = () => {
    bulkAi.cancel()
    onClose()
  }

  return (
    <Modal onClose={closeModal} maxWidth="max-w-2xl">
      <div className="flex items-center justify-between px-4 py-2.5 border-b border-border gap-2">
        <span className="text-sm font-medium shrink-0">
          Missing Artwork — {contentType === 'movie' ? 'Movies' : 'TV Shows'} ({query.data?.total ?? '…'})
        </span>
        <label className="flex items-center gap-1 text-xs text-muted-foreground shrink-0 cursor-pointer">
          <input type="checkbox" checked={showExcluded} onChange={(e) => { setShowExcluded(e.target.checked); setOffset(0); setSelectedIds(new Set()) }} />
          Show archived
        </label>
        <label className="flex items-center gap-1 text-xs text-muted-foreground shrink-0 cursor-pointer" title="Adult titles remain in the library but are hidden from correction queues by default">
          <input type="checkbox" checked={hideAdult} onChange={(e) => { setHideAdult(e.target.checked); setOffset(0); setSelectedIds(new Set()) }} />
          Hide adult
        </label>
        <label className="flex items-center gap-1 text-xs text-muted-foreground shrink-0 cursor-pointer" title="Titles containing Arabic, Thai, CJK, Cyrillic, Greek, Hebrew, or Devanagari characters">
          <input type="checkbox" checked={nonLatinOnly} onChange={(e) => { setNonLatinOnly(e.target.checked); setOffset(0); setSelectedIds(new Set()) }} />
          Non-Latin script only
        </label>
        <input
          className={inputCls('w-36')}
          placeholder="Search…"
          defaultValue={search}
          onKeyDown={(e) => { if (e.key === 'Enter') { setSearch((e.target as HTMLInputElement).value.trim()); setOffset(0) } }}
          onBlur={(e) => { setSearch(e.target.value.trim()); setOffset(0) }}
        />
      </div>
      <div className="px-4 pt-3 text-xs space-y-1.5 border-b border-border pb-3">
        <div className="flex items-center gap-2 rounded border border-primary/30 bg-primary/5 px-2 py-1.5">
          <span className="text-muted-foreground">For a larger table view with per-title TMDB suggestions, use the dedicated Artwork Review page.</span>
          <Button size="sm" variant="outline" onClick={onOpenDedicated}>Open Artwork Review</Button>
        </div>
        <p className="text-muted-foreground">
          {showExcluded
            ? 'Archived items are hidden from Missing Artwork, Needs Review, and Duplicate Finder — still fully browsable/playable, just not flagged as needing attention.'
            : 'Blanket-apply one image to many items at once (e.g. a generic logo for content that will never have a real per-title poster), or archive content you don\'t want flagged here.'}
        </p>
        {!!prefixesQuery.data?.length && (
          <div className="flex items-center gap-1 flex-wrap">
            <span className="text-muted-foreground shrink-0">Language prefix:</span>
            {prefixesQuery.data.map(({ code, count }) => (
              <button
                key={code}
                className={`px-1.5 py-0.5 rounded border text-xs ${selectedPrefixes.has(code) ? 'bg-primary text-primary-foreground border-primary' : 'border-border text-muted-foreground hover:text-foreground'}`}
                onClick={() => togglePrefix(code)}
              >
                {code} ({count})
              </button>
            ))}
            {!!selectedPrefixes.size && (
              <button className="text-muted-foreground hover:text-foreground underline decoration-dotted" onClick={() => { setSelectedPrefixes(new Set()); setOffset(0) }}>
                clear
              </button>
            )}
          </div>
        )}
        {!showExcluded && (
          <div className="flex items-center gap-1.5 flex-wrap">
            <span className="text-muted-foreground shrink-0">Archiving by language keeps a title if also available as:</span>
            <input
              className={inputCls('w-28')}
              placeholder="e.g. EN (optional)"
              defaultValue={keepCodes}
              onKeyDown={(e) => { if (e.key === 'Enter') setKeepCodes((e.target as HTMLInputElement).value.trim()) }}
              onBlur={(e) => setKeepCodes(e.target.value.trim())}
            />
            {previewAllFiltered.isFetching && <Loader2 size={12} className="animate-spin text-muted-foreground" />}
          </div>
        )}
        <div className="flex items-center gap-1.5 flex-wrap">
          <input
            className={inputCls('flex-1 min-w-40')}
            placeholder="Poster URL to apply…"
            value={bulkPosterUrl}
            onChange={(e) => setBulkPosterUrl(e.target.value)}
          />
          <Button
            size="sm" variant="outline"
            disabled={!bulkPosterUrl.trim() || selectedIds.size === 0 || bulkApplyPoster.isPending}
            onClick={() => bulkApplyPoster.mutate({ ids: Array.from(selectedIds) })}
          >
            Apply to selected ({selectedIds.size})
          </Button>
          <Button
            size="sm" variant="outline"
            disabled={!bulkPosterUrl.trim() || !query.data?.total || bulkApplyPoster.isPending}
            onClick={() => bulkApplyPoster.mutate({ search: search || undefined })}
            title="Applies to every item matching the current search, not just this page"
          >
            Apply to all filtered ({query.data?.total ?? 0})
          </Button>
        </div>
        <div className="flex items-center gap-1.5 flex-wrap">
          <Button
            size="sm" variant="outline"
            disabled={selectedIds.size === 0 || bulkExclude.isPending}
            onClick={() => bulkExclude.mutate({ set_excluded: !showExcluded, ids: Array.from(selectedIds) })}
          >
            {showExcluded
              ? `Un-archive selected (${selectedIds.size})`
              : previewSelected.data
                ? `Archive selected (${previewSelected.data.changed} of ${selectedIds.size}${previewSelected.data.skipped ? ` — ${previewSelected.data.skipped} would be skipped` : ''})`
                : `Archive selected (${selectedIds.size})`}
          </Button>
          <Button
            size="sm" variant="outline"
            disabled={!query.data?.total || bulkExclude.isPending}
            onClick={() => bulkExclude.mutate({ set_excluded: !showExcluded, search: search || undefined })}
            title="Applies to every item matching the current search, not just this page"
          >
            {showExcluded
              ? `Un-archive all filtered (${query.data?.total ?? 0})`
              : previewAllFiltered.data
                ? `Archive all filtered (${previewAllFiltered.data.changed} of ${query.data?.total ?? 0}${previewAllFiltered.data.skipped ? ` — ${previewAllFiltered.data.skipped} would be skipped` : ''})`
                : `Archive all filtered (${query.data?.total ?? 0})`}
          </Button>
          {!showExcluded && (
            <Button
              size="sm" variant="outline"
              disabled={selectedIds.size === 0 || bulkAi.starting || !!bulkAi.job?.running}
              title="Searches TMDB for each selected item and applies the poster only when the AI is highly confident it found the right match — everything else is left for you to review."
              onClick={() => bulkAi.start({ content_type: contentType, ids: Array.from(selectedIds) })}
            >
              {bulkAi.starting || bulkAi.job?.running ? <Loader2 size={11} className="animate-spin mr-1" /> : <Sparkles size={11} className="mr-1" />}
              Bulk resolve with AI ({selectedIds.size})
            </Button>
          )}
          {bulkResult && <span className="text-muted-foreground">{bulkResult}</span>}
        </div>
        {bulkAi.startError && <p className="text-destructive">{bulkAi.startError}</p>}
        {bulkAi.job && <BulkAiJobSummary job={bulkAi.job} labelFor={(r) => r.name ?? `#${r.id}`} />}
      </div>
      <div className="p-4 text-xs overflow-y-auto">
        {query.data?.items.length === 0 && (
          <p className="text-muted-foreground">{showExcluded ? 'Nothing archived.' : 'Nothing missing artwork right now.'}</p>
        )}
        <ul>
          {query.data?.items.map((item) => (
            <MissingArtworkRow
              key={item.id} contentType={contentType} item={item} qc={qc}
              selected={selectedIds.has(item.id)}
              onToggleSelect={() => toggleSelected(item.id)}
            />
          ))}
        </ul>
        {query.data && <div className="pt-2"><Pager total={query.data.total} limit={LIMIT} offset={offset} onOffset={setOffset} /></div>}
      </div>
    </Modal>
  )
}

function MissingArtworkPage({ contentType, qc, onBack, onContentType }: {
  contentType: 'movie' | 'series'
  qc: ReturnType<typeof useQueryClient>
  onBack: () => void
  onContentType: (type: 'movie' | 'series') => void
}) {
  const [search, setSearch] = useState('')
  const [offset, setOffset] = useState(0)
  const [hideAdult, setHideAdult] = useState(true)
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set())
  const LIMIT = 50
  const query = useQuery<{ items: MissingArtworkItem[]; total: number }>({
    queryKey: ['vod-missing-artwork-page', contentType, search, offset, hideAdult],
    queryFn: () => api.get('/vod/missing-artwork/', { params: {
      content_type: contentType, search: search || undefined, limit: LIMIT, offset,
      hide_adult: hideAdult,
    }}).then((r) => r.data),
  })
  const toggle = (id: number) => setSelectedIds((prev) => {
    const next = new Set(prev)
    next.has(id) ? next.delete(id) : next.add(id)
    return next
  })
  const selectAll = () => setSelectedIds(new Set((query.data?.items ?? []).map((item) => item.id)))
  const clear = () => setSelectedIds(new Set())
  const bulkAi = useBulkAiJob('/vod/missing-artwork/bulk-resolve/', '/vod/missing-artwork/bulk-resolve/')
  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ['vod-missing-artwork'] })
    qc.invalidateQueries({ queryKey: ['vod-missing-artwork-page'] })
    qc.invalidateQueries({ queryKey: contentType === 'movie' ? ['vod-movies'] : ['vod-series'] })
    clear()
  }
  useEffect(() => {
    if (bulkAi.job && !bulkAi.job.running) invalidate()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bulkAi.job?.running])
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between gap-2 flex-wrap">
        <div>
          <h2 className="text-base font-semibold">Artwork Review</h2>
          <p className="text-xs text-muted-foreground">Local TMDB data is checked first; configured TMDB API search is used only when local results are unavailable.</p>
        </div>
        <div className="flex items-center gap-2">
          <div className="flex items-center gap-0.5 rounded border border-border p-0.5">
            {(['movie', 'series'] as const).map((type) => <button key={type} className={`px-2 py-1 rounded text-xs ${contentType === type ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:text-foreground'}`} onClick={() => onContentType(type)}>{type === 'movie' ? 'Movies' : 'TV Shows'}</button>)}
          </div>
          <Button size="sm" variant="outline" onClick={onBack}>Back</Button>
        </div>
      </div>
      <div className="flex items-center gap-2 flex-wrap rounded border border-border px-3 py-2">
        <input className={inputCls('w-64')} placeholder="Search title…" value={search} onChange={(e) => { setSearch(e.target.value); setOffset(0); clear() }} />
        <label className="flex items-center gap-1 text-xs cursor-pointer" title="Adult titles remain playable and browsable; this only hides them from correction queues">
          <input type="checkbox" checked={hideAdult} onChange={(e) => { setHideAdult(e.target.checked); setOffset(0); clear() }} />
          Hide adult
        </label>
        <Button size="sm" variant="outline" onClick={selectAll} disabled={!query.data?.items.length}>Select all visible</Button>
        <Button size="sm" variant="outline" onClick={clear} disabled={!selectedIds.size}>Clear</Button>
        <Button size="sm" variant="outline" disabled={!selectedIds.size || bulkAi.starting || !!bulkAi.job?.running} onClick={() => bulkAi.start({ content_type: contentType, ids: Array.from(selectedIds) })} title="Uses the existing guarded bulk resolver; ambiguous results remain for individual review">
          {bulkAi.starting || bulkAi.job?.running ? <Loader2 size={12} className="animate-spin mr-1" /> : <Sparkles size={12} className="mr-1" />}
          Resolve selected ({selectedIds.size})
        </Button>
        <span className="text-xs text-muted-foreground">{query.data?.total ?? '…'} needing review</span>
      </div>
      {bulkAi.startError && <p className="text-xs text-destructive">{bulkAi.startError}</p>}
      {bulkAi.job && <BulkAiJobSummary job={bulkAi.job} labelFor={(r) => r.name ?? `#${r.id}`} />}
      <div className="rounded border border-border overflow-hidden">
        <div className="grid grid-cols-[2rem_1fr_7rem] gap-2 px-3 py-2 text-xs text-muted-foreground border-b border-border bg-muted/20">
          <span /> <span>Title</span> <span>Year</span>
        </div>
        {query.isLoading && <p className="p-4 text-xs text-muted-foreground">Loading artwork queue…</p>}
        {!query.isLoading && !query.data?.items.length && <p className="p-4 text-xs text-muted-foreground">No missing or malformed poster URLs match this filter.</p>}
        <ul>
          {query.data?.items.map((item) => <MissingArtworkRow key={item.id} contentType={contentType} item={item} qc={qc} selected={selectedIds.has(item.id)} onToggleSelect={() => toggle(item.id)} />)}
        </ul>
      </div>
      {query.data && <Pager total={query.data.total} limit={LIMIT} offset={offset} onOffset={(next) => { setOffset(next); clear() }} />}
    </div>
  )
}

// Same script/prefix filtering as Missing Artwork, but over the WHOLE pool
// (a title with a real poster is just as much "not in my language" as one
// without) -- see vod_db.list_library_filtered's docstring. Archiving here
// always goes through the sibling check (vod_db.smart_bulk_exclude): a
// title only gets archived if a copy also exists in a kept language,
// never removing the only way to watch something.
function LibraryLanguageModal({ contentType, qc, onClose }: {
  contentType: 'movie' | 'series'
  qc: ReturnType<typeof useQueryClient>
  onClose: () => void
}) {
  const [search, setSearch] = useState('')
  const [offset, setOffset] = useState(0)
  const [showExcluded, setShowExcluded] = useState(false)
  const [nonLatinOnly, setNonLatinOnly] = useState(false)
  const [selectedPrefixes, setSelectedPrefixes] = useState<Set<string>>(new Set())
  const [keepCodes, setKeepCodes] = useState('')
  const prefixesParam = selectedPrefixes.size ? Array.from(selectedPrefixes).join(',') : undefined
  const LIMIT = 25

  const query = useQuery<{ items: MissingArtworkItem[]; total: number }>({
    queryKey: ['vod-library-language', contentType, search, offset, showExcluded, nonLatinOnly, prefixesParam],
    queryFn:  () => api.get('/vod/library-language/', {
      params: { content_type: contentType, search: search || undefined, limit: LIMIT, offset, excluded: showExcluded, script: nonLatinOnly ? 'non_latin' : undefined, prefixes: prefixesParam },
    }).then((r) => r.data),
  })
  const prefixesQuery = useQuery<{ code: string; count: number }[]>({
    queryKey: ['vod-library-language-prefixes', contentType, search, showExcluded, nonLatinOnly],
    queryFn:  () => api.get('/vod/library-language/prefixes/', {
      params: { content_type: contentType, search: search || undefined, excluded: showExcluded, script: nonLatinOnly ? 'non_latin' : undefined },
    }).then((r) => r.data),
  })
  function togglePrefix(code: string) {
    setSelectedPrefixes((prev) => {
      const next = new Set(prev)
      next.has(code) ? next.delete(code) : next.add(code)
      return next
    })
    setOffset(0)
  }

  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set())
  function toggleSelected(id: number) {
    setSelectedIds((prev) => {
      const next = new Set(prev)
      next.has(id) ? next.delete(id) : next.add(id)
      return next
    })
  }

  const [bulkResult, setBulkResult] = useState<string | null>(null)
  const bulkExclude = useMutation({
    mutationFn: (body: { set_excluded: boolean; ids?: number[]; search?: string }) =>
      api.post('/vod/library-language/bulk-exclude/', {
        content_type: contentType, excluded: showExcluded,
        script: nonLatinOnly ? 'non_latin' : undefined, prefixes: prefixesParam,
        keep_codes: keepCodes.trim() || undefined, ...body,
      }),
    onSuccess: (r) => {
      const skipped = r.data.skipped as number | undefined
      setBulkResult(
        `${r.data.changed} updated.` +
        (skipped ? ` ${skipped} skipped (no copy in a kept language) — e.g. ${r.data.skipped_examples.slice(0, 3).join(', ')}` : '')
      )
      qc.invalidateQueries({ queryKey: ['vod-library-language'] })
      qc.invalidateQueries({ queryKey: contentType === 'movie' ? ['vod-movies'] : ['vod-series'] })
      setSelectedIds(new Set())
    },
    onError: (e: any) => setBulkResult(`Failed: ${e?.response?.data?.detail ?? e.message}`),
  })

  // Read-only preview of what "Archive all/selected filtered" would
  // actually do -- without this, changing "keep a title if also available
  // as" has no visible effect until after you've already committed the
  // archive, which looks like the field isn't doing anything.
  type ExcludePreview = { changed: number; skipped: number; skipped_examples: string[] }
  const previewAllFiltered = useQuery<ExcludePreview>({
    queryKey: ['vod-library-language-preview-all', contentType, search, showExcluded, nonLatinOnly, prefixesParam, keepCodes],
    queryFn:  () => api.post('/vod/library-language/bulk-exclude/', {
      content_type: contentType, excluded: showExcluded,
      script: nonLatinOnly ? 'non_latin' : undefined, prefixes: prefixesParam,
      keep_codes: keepCodes.trim() || undefined,
      set_excluded: !showExcluded, search: search || undefined, dry_run: true,
    }).then((r) => r.data),
    enabled: !showExcluded && !!query.data?.total,
  })
  const previewSelected = useQuery<ExcludePreview>({
    queryKey: ['vod-library-language-preview-selected', contentType, showExcluded, keepCodes, Array.from(selectedIds).join(',')],
    queryFn:  () => api.post('/vod/library-language/bulk-exclude/', {
      content_type: contentType, excluded: showExcluded,
      keep_codes: keepCodes.trim() || undefined,
      set_excluded: !showExcluded, ids: Array.from(selectedIds), dry_run: true,
    }).then((r) => r.data),
    enabled: !showExcluded && selectedIds.size > 0,
  })

  return (
    <Modal onClose={onClose} maxWidth="max-w-2xl">
      <div className="flex items-center justify-between px-4 py-2.5 border-b border-border gap-2">
        <span className="text-sm font-medium shrink-0">
          Language Filter — {contentType === 'movie' ? 'Movies' : 'TV Shows'} ({query.data?.total ?? '…'})
        </span>
        <label className="flex items-center gap-1 text-xs text-muted-foreground shrink-0 cursor-pointer">
          <input type="checkbox" checked={showExcluded} onChange={(e) => { setShowExcluded(e.target.checked); setOffset(0); setSelectedIds(new Set()) }} />
          Show archived
        </label>
        <label className="flex items-center gap-1 text-xs text-muted-foreground shrink-0 cursor-pointer" title="Titles containing Arabic, Thai, CJK, Cyrillic, Greek, Hebrew, or Devanagari characters">
          <input type="checkbox" checked={nonLatinOnly} onChange={(e) => { setNonLatinOnly(e.target.checked); setOffset(0); setSelectedIds(new Set()) }} />
          Non-Latin script only
        </label>
        <input
          className={inputCls('w-36')}
          placeholder="Search…"
          defaultValue={search}
          onKeyDown={(e) => { if (e.key === 'Enter') { setSearch((e.target as HTMLInputElement).value.trim()); setOffset(0) } }}
          onBlur={(e) => { setSearch(e.target.value.trim()); setOffset(0) }}
        />
      </div>
      <div className="px-4 pt-3 text-xs space-y-1.5 border-b border-border pb-3">
        <p className="text-muted-foreground">
          {showExcluded
            ? 'Archived items are hidden from Missing Artwork, Needs Review, and Duplicate Finder — still fully browsable/playable, just not flagged as needing attention.'
            : 'Filters the whole library by language, not just items missing a poster. Archiving only removes a title from these queues if a copy also exists in a kept language -- your only copy of something is never archived this way.'}
        </p>
        {!!prefixesQuery.data?.length && (
          <div className="flex items-center gap-1 flex-wrap">
            <span className="text-muted-foreground shrink-0">Language prefix:</span>
            {prefixesQuery.data.map(({ code, count }) => (
              <button
                key={code}
                className={`px-1.5 py-0.5 rounded border text-xs ${selectedPrefixes.has(code) ? 'bg-primary text-primary-foreground border-primary' : 'border-border text-muted-foreground hover:text-foreground'}`}
                onClick={() => togglePrefix(code)}
              >
                {code} ({count})
              </button>
            ))}
            {!!selectedPrefixes.size && (
              <button className="text-muted-foreground hover:text-foreground underline decoration-dotted" onClick={() => { setSelectedPrefixes(new Set()); setOffset(0) }}>
                clear
              </button>
            )}
          </div>
        )}
        {!showExcluded && (
          <div className="flex items-center gap-1.5 flex-wrap">
            <span className="text-muted-foreground shrink-0">Keep a title if also available as:</span>
            <input
              className={inputCls('w-28')}
              placeholder="e.g. EN (optional)"
              defaultValue={keepCodes}
              onKeyDown={(e) => { if (e.key === 'Enter') setKeepCodes((e.target as HTMLInputElement).value.trim()) }}
              onBlur={(e) => setKeepCodes(e.target.value.trim())}
            />
            {previewAllFiltered.isFetching && <Loader2 size={12} className="animate-spin text-muted-foreground" />}
          </div>
        )}
        <div className="flex items-center gap-1.5 flex-wrap">
          <Button
            size="sm" variant="outline"
            disabled={selectedIds.size === 0 || bulkExclude.isPending}
            onClick={() => bulkExclude.mutate({ set_excluded: !showExcluded, ids: Array.from(selectedIds) })}
          >
            {showExcluded
              ? `Un-archive selected (${selectedIds.size})`
              : previewSelected.data
                ? `Archive selected (${previewSelected.data.changed} of ${selectedIds.size}${previewSelected.data.skipped ? ` — ${previewSelected.data.skipped} would be skipped` : ''})`
                : `Archive selected (${selectedIds.size})`}
          </Button>
          <Button
            size="sm" variant="outline"
            disabled={!query.data?.total || bulkExclude.isPending}
            onClick={() => bulkExclude.mutate({ set_excluded: !showExcluded, search: search || undefined })}
            title="Applies to every item matching the current search/language filter, not just this page"
          >
            {showExcluded
              ? `Un-archive all filtered (${query.data?.total ?? 0})`
              : previewAllFiltered.data
                ? `Archive all filtered (${previewAllFiltered.data.changed} of ${query.data?.total ?? 0}${previewAllFiltered.data.skipped ? ` — ${previewAllFiltered.data.skipped} would be skipped` : ''})`
                : `Archive all filtered (${query.data?.total ?? 0})`}
          </Button>
          {bulkResult && <span className="text-muted-foreground">{bulkResult}</span>}
        </div>
      </div>
      <div className="p-4 text-xs overflow-y-auto">
        {query.data?.items.length === 0 && (
          <p className="text-muted-foreground">{showExcluded ? 'Nothing archived.' : 'No matches.'}</p>
        )}
        <ul>
          {query.data?.items.map((item) => (
            <li key={item.id} className="border-b border-border/50 py-1.5 flex items-center gap-1.5">
              <input type="checkbox" checked={selectedIds.has(item.id)} onChange={() => toggleSelected(item.id)} />
              <span className="min-w-0 truncate">{item.name} {item.year && <span className="text-muted-foreground">({item.year})</span>}</span>
            </li>
          ))}
        </ul>
        {query.data && <div className="pt-2"><Pager total={query.data.total} limit={LIMIT} offset={offset} onOffset={setOffset} /></div>}
      </div>
    </Modal>
  )
}

export type VodManagerTab = 'movies' | 'series' | 'metadata' | 'recovery' | 'curation' | 'providers' | 'config' | 'downloads' | 'dvr' | 'artwork'
export type DvrSubTab = 'scheduled' | 'users' | 'library' | 'missing' | 'metrics'

interface ExistingMatchCandidate {
  id: number
  name: string
  year: number | null
  tmdb_id: string | null
  poster_url: string | null
  match_reason: string
}

interface ExistingMatchItem {
  id: number
  name: string
  year: number | null
  poster_url: string | null
  candidates: ExistingMatchCandidate[]
}

function PossibleMetadataMatches({ contentType, hideAdult }: { contentType: 'movie' | 'series'; hideAdult: boolean }) {
  const qc = useQueryClient()
  const [offset, setOffset] = useState(0)
  const [selected, setSelected] = useState<Map<number, number>>(new Map())
  const anchor = useRef<number | null>(null)
  const query = useQuery<{ items: ExistingMatchItem[]; total: number; limit: number; offset: number }>({
    queryKey: ['vod-possible-matches', contentType, hideAdult, offset],
    queryFn: () => api.get('/vod/possible-matches/', { params: { content_type: contentType, hide_adult: hideAdult, limit: 50, offset } }).then((r) => r.data),
  })
  useEffect(() => { setOffset(0); setSelected(new Map()); anchor.current = null }, [contentType, hideAdult])
  const merge = useMutation({
    mutationFn: (pairs: { item_id: number; candidate_id: number }[]) => api.post('/vod/possible-matches/bulk-merge/', { content_type: contentType, pairs }),
    onSuccess: (r) => { setSelected(new Map()); anchor.current = null; qc.invalidateQueries({ queryKey: ['vod-possible-matches', contentType] }); qc.invalidateQueries({ queryKey: ['vod-metadata-review'] }); qc.invalidateQueries({ queryKey: ['vod-metadata-review', 'counts'] }); qc.invalidateQueries({ queryKey: contentType === 'movie' ? ['vod-movies'] : ['vod-series'] }); notify(`Merged ${r.data.merged}; skipped ${r.data.skipped.length}.`) },
    onError: (e: any) => notify(e?.response?.data?.detail ?? 'Bulk merge failed.'),
  })
  const keepSeparate = useMutation({
    mutationFn: (items: { item_id: number; candidate_ids: number[] }[]) => api.post('/vod/possible-matches/bulk-keep-separate/', { content_type: contentType, items }),
    onSuccess: (r) => { setSelected(new Map()); anchor.current = null; qc.invalidateQueries({ queryKey: ['vod-possible-matches', contentType] }); notify(`Kept ${r.data.kept_separate} items as separate entries.`) },
    onError: (e: any) => notify(e?.response?.data?.detail ?? 'Could not keep selected items separate.'),
  })
  const archive = useMutation({
    mutationFn: (ids: number[]) => api.post('/vod/bulk-archive/', { content_type: contentType, ids, archived: true }),
    onSuccess: (r) => { setSelected(new Map()); anchor.current = null; qc.invalidateQueries({ queryKey: ['vod-possible-matches', contentType] }); qc.invalidateQueries({ queryKey: ['vod-metadata-review'] }); qc.invalidateQueries({ queryKey: ['vod-metadata-review', 'counts'] }); notify(`Archived ${r.data.changed} items.`) },
    onError: (e: any) => notify(e?.response?.data?.detail ?? 'Could not archive selected items.'),
  })
  const items = query.data?.items ?? []
  const allSelected = items.length > 0 && items.every((item) => selected.has(item.id))
  const toggleAll = () => setSelected((current) => {
    const next = new Map(current)
    if (allSelected) items.forEach((item) => next.delete(item.id))
    else items.forEach((item) => { if (item.candidates[0]) next.set(item.id, item.candidates[0].id) })
    return next
  })
  const toggle = (item: ExistingMatchItem, index: number, shift: boolean) => {
    setSelected((current) => {
      const next = new Map(current)
      if (shift && anchor.current != null) {
        for (let i = Math.min(anchor.current, index); i <= Math.max(anchor.current, index); i++) {
          const row = items[i]
          if (row?.candidates[0]) next.set(row.id, row.candidates[0].id)
        }
      } else if (current.has(item.id)) next.delete(item.id)
      else if (item.candidates[0]) next.set(item.id, item.candidates[0].id)
      anchor.current = index
      return next
    })
  }
  const busy = merge.isPending || keepSeparate.isPending || archive.isPending
  const controls = (atBottom = false) => <div className="flex flex-wrap items-center gap-2 rounded border border-border/60 bg-muted/20 px-2 py-1.5">
    <button className="text-xs text-primary hover:underline" onClick={toggleAll}>{allSelected ? 'Clear visible' : `Select all visible (${items.length})`}</button>
    <span className="text-xs text-muted-foreground">{selected.size} selected</span>
    <Button size="sm" disabled={!selected.size || busy} onClick={() => {
      if (window.confirm(`Approve and merge ${selected.size} selected ${contentType === 'movie' ? 'movie' : 'TV show'} matches?`)) merge.mutate(Array.from(selected, ([item_id, candidate_id]) => ({ item_id, candidate_id })))
    }}>Approve merge ({selected.size})</Button>
    <Button size="sm" variant="outline" disabled={!selected.size || busy} onClick={() => {
      const rows = items.filter((item) => selected.has(item.id)).map((item) => ({ item_id: item.id, candidate_ids: item.candidates.map((candidate) => candidate.id) }))
      if (window.confirm(`Keep ${rows.length} selected entries active and separate? Reviewed matches will be dismissed.`)) keepSeparate.mutate(rows)
    }}>Keep separate</Button>
    <Button size="sm" variant="outline" className="text-destructive" disabled={!selected.size || busy} onClick={() => {
      const ids = Array.from(selected.keys())
      if (window.confirm(`Archive ${ids.length} selected entries and remove category placements?`)) archive.mutate(ids)
    }}><Archive size={12} className="mr-1" />Archive selected</Button>
    {query.data && !atBottom && <span className="ml-auto text-xs text-muted-foreground">{query.data.total.toLocaleString()} possible matches</span>}
  </div>
  return <SectionCard title={`Existing ${contentType === 'movie' ? 'Movie' : 'TV Show'} Matches`} description="Compare same-title catalog entries and decide which imports to merge, keep separate, or archive." icon={<ArrowRightLeft size={14} />} collapsible={false}>
    <p className="text-xs text-muted-foreground">Candidate titles stay expanded for review. Shift-click selects a range; check year differences before approving a bulk merge.</p>
    <Button size="sm" variant="outline" disabled={query.isFetching} onClick={() => query.refetch()}><RefreshCw size={12} className="mr-1" />Refresh matches</Button>
    {controls()}
    {query.isLoading && <p className="text-xs text-muted-foreground">Finding possible matches…</p>}
    {query.isError && <p className="text-xs text-destructive">Could not load possible matches.</p>}
    {!query.isLoading && !items.length && <p className="text-xs text-muted-foreground">No possible matches found.</p>}
    <div className="space-y-2">{items.map((item, index) => <div key={item.id} className={`rounded border p-2 ${selected.has(item.id) ? 'border-primary/60 bg-primary/5' : 'border-border/50'}`}>
      <div className="flex items-start gap-2"><input type="checkbox" aria-label={`Select ${item.name}`} checked={selected.has(item.id)} onChange={(event) => toggle(item, index, event.nativeEvent instanceof MouseEvent && event.nativeEvent.shiftKey)} />
        <PosterThumb url={item.poster_url} className="w-10 h-[60px] rounded object-cover shrink-0" fallback={<div className="w-10 h-[60px] rounded bg-muted flex items-center justify-center"><Film size={14} className="text-muted-foreground" /></div>} />
        <div className="min-w-0 flex-1"><div className="font-medium">{item.name} <span className="text-xs text-amber-500">{item.year ? `${item.year} · no TMDB ID` : 'no year or TMDB ID'}</span></div>
          <div className="mt-1 space-y-1">{item.candidates.map((candidate) => <label key={candidate.id} className="flex items-center gap-2 rounded border border-border/40 bg-background/30 px-2 py-1 text-xs cursor-pointer">
            <input type="radio" name={`existing-match-${contentType}-${item.id}`} checked={selected.get(item.id) === candidate.id} onChange={() => setSelected((current) => new Map(current).set(item.id, candidate.id))} />
            <PosterThumb url={candidate.poster_url} className="w-8 h-12 rounded object-cover shrink-0" fallback={<div className="w-8 h-12 rounded bg-muted flex items-center justify-center"><Film size={12} className="text-muted-foreground" /></div>} />
            <span className="font-medium">{candidate.name}</span><span className={`text-muted-foreground ${candidate.match_reason.includes('differs by') ? 'text-amber-500' : ''}`}>{candidate.year ?? 'no year'}{candidate.tmdb_id ? ` · TMDB ${candidate.tmdb_id}` : ''} · {candidate.match_reason}</span>
          </label>)}</div>
        </div>
      </div>
    </div>)}</div>
    {items.length > 0 && controls(true)}
    {query.data && <Pager total={query.data.total} limit={query.data.limit} offset={offset} onOffset={(value) => { setOffset(value); setSelected(new Map()); anchor.current = null }} />}
  </SectionCard>
}

export default function VodManager({ activeTab, setActiveTab, dvrSubTab, setDvrSubTabPersisted }: {
  activeTab: VodManagerTab
  setActiveTab: (t: VodManagerTab | 'tmdb') => void
  dvrSubTab: DvrSubTab
  setDvrSubTabPersisted: (t: DvrSubTab) => void
}) {
  const qc = useQueryClient()

  const [movieViewMode, setMovieViewModeState] = useState<'list' | 'grid'>(
    () => (localStorage.getItem('vodmanager-movies-view') === 'grid' ? 'grid' : 'list')
  )
  function setMovieViewMode(m: 'list' | 'grid') {
    localStorage.setItem('vodmanager-movies-view', m)
    setMovieViewModeState(m)
  }
  const [seriesViewMode, setSeriesViewModeState] = useState<'list' | 'grid'>(
    () => (localStorage.getItem('vodmanager-series-view') === 'grid' ? 'grid' : 'list')
  )
  function setSeriesViewMode(m: 'list' | 'grid') {
    localStorage.setItem('vodmanager-series-view', m)
    setSeriesViewModeState(m)
  }
  const [categoriesModalOpen, setCategoriesModalOpen] = useState<'movie' | 'series' | null>(null)
  const [needsReviewModalOpen, setNeedsReviewModalOpen] = useState<'movie' | 'series' | null>(null)
  const [metadataContentType, setMetadataContentType] = useState<'movie' | 'series'>('movie')
  const [metadataReviewView, setMetadataReviewView] = useState<'identity' | 'matches'>('identity')
  const [metadataSelected, setMetadataSelected] = useState<Set<number>>(new Set())
  const [metadataHideAdult, setMetadataHideAdult] = useState(true)
  const [tmdbFailuresContentType, setTmdbFailuresContentType] = useState<'movie' | 'series'>('movie')
  const [tmdbFailuresSelected, setTmdbFailuresSelected] = useState<Set<number>>(new Set())
  const [missingArtworkModalOpen, setMissingArtworkModalOpen] = useState<'movie' | 'series' | null>(null)
  const [artworkContentType, setArtworkContentType] = useState<'movie' | 'series'>('movie')
  const [libraryLanguageModalOpen, setLibraryLanguageModalOpen] = useState<'movie' | 'series' | null>(null)

  // ── Activity (currently open stream relays) ──
  const activityQuery = useQuery<ActivitySession[]>({
    queryKey: ['vod-activity'],
    queryFn:  () => api.get('/vod/activity/').then((r) => r.data),
    refetchInterval: 3000,
  })
  const killSession = useMutation({
    mutationFn: (connId: string) => api.post(`/vod/activity/${connId}/kill/`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-activity'] }),
  })

  // ── Failed VOD streams ──
  const streamFailuresQuery = useQuery<StreamFailure[]>({
    queryKey: ['vod-stream-failures'],
    queryFn:  () => api.get('/vod/stream-failures/').then((r) => r.data),
    refetchInterval: 10000,
  })
  const dismissStreamFailure = useMutation({
    mutationFn: (id: number) => api.delete(`/vod/stream-failures/${id}/`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-stream-failures'] }),
  })
  const clearStreamFailures = useMutation({
    mutationFn: () => api.delete('/vod/stream-failures/'),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-stream-failures'] }),
  })
  // ── Stream Recovery (movies hidden after every source repeatedly failed) ──
  const blockedMoviesQuery = useQuery<BlockedMovie[]>({
    queryKey: ['vod-stream-recovery-movies'],
    queryFn: () => api.get('/vod/stream-recovery/movies/').then((r) => r.data),
    enabled: activeTab === 'recovery',
    refetchInterval: activeTab === 'recovery' ? 5000 : false,
  })


  // ── Emby / Jellyfin .strm export (strm_export.py) ──
  type StrmSettings = { output_dir: string; base_url: string; xc_client_id: number | null; include_movies: boolean; include_series: boolean; include_unmatched: boolean; mirror: boolean; interval_hours: number }
  type StrmResult = { dry_run: boolean; total: number; movies: number; series: number; episodes: number; skipped_no_tmdb: number; written: number; updated: number; unchanged: number; removed: number }
  type StrmStatus = { running: boolean; last_run_at: number | null; last_error: string | null; last_result: StrmResult | null }
  const strmQuery = useQuery<{ settings: StrmSettings; status: StrmStatus }>({
    queryKey: ['vod-strm-export'],
    queryFn: () => api.get('/vod/strm-export/').then((r) => r.data),
    enabled: activeTab === 'config',
    refetchInterval: (query) => (query.state.data?.status.running ? 2000 : false),
  })
  const [strmDraft, setStrmDraft] = useState<StrmSettings | null>(null)
  const [strmPreview, setStrmPreview] = useState<StrmResult | null>(null)
  const [strmError, setStrmError] = useState<string | null>(null)
  useEffect(() => { if (strmQuery.data && !strmDraft) setStrmDraft(strmQuery.data.settings) }, [strmQuery.data, strmDraft])
  const strmErrorText = (e: any) => e?.response?.data?.detail ?? e?.message ?? 'Request failed.'
  const saveStrmSettings = useMutation({
    mutationFn: (settings: StrmSettings) => api.post('/vod/strm-export/settings/', settings),
    onSuccess: () => { setStrmError(null); qc.invalidateQueries({ queryKey: ['vod-strm-export'] }) },
    onError: (e: any) => setStrmError(strmErrorText(e)),
  })
  const runStrmExport = useMutation({
    mutationFn: async (v: { dryRun: boolean }) => {
      if (strmDraft) await api.post('/vod/strm-export/settings/', strmDraft)
      return api.post('/vod/strm-export/run/', null, { params: { dry_run: v.dryRun } }).then((r) => r.data as StrmResult)
    },
    onSuccess: (result, v) => {
      setStrmError(null)
      setStrmPreview(result)
      if (!v.dryRun) qc.invalidateQueries({ queryKey: ['vod-strm-export'] })
    },
    onError: (e: any) => { setStrmPreview(null); setStrmError(strmErrorText(e)) },
  })

  const downloadStatus = useDownloadStatus()
  const queueDownload = useQueueDownload()
  const downloadsEnabled = !!downloadStatus.data?.settings.enabled

  // ── Connected Instances (per-instance XC credentials) ──
  const xcClientsQuery = useQuery<XcClient[]>({
    queryKey: ['vod-xc-clients'],
    queryFn:  () => api.get('/vod/clients/').then((r) => r.data),
  })
  const [newClientLabel, setNewClientLabel] = useState('')
  const [newClientIpAllowlist, setNewClientIpAllowlist] = useState('')
  const createXcClient = useMutation({
    mutationFn: () => api.post('/vod/clients/', { label: newClientLabel, ip_allowlist: newClientIpAllowlist || null }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-xc-clients'] })
      setNewClientLabel('')
      setNewClientIpAllowlist('')
    },
  })
  const toggleXcClient = useMutation({
    mutationFn: ({ id, enabled }: { id: number; enabled: boolean }) => api.patch(`/vod/clients/${id}/`, { enabled }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-xc-clients'] }),
  })
  const regenerateXcClient = useMutation({
    mutationFn: (id: number) => api.post(`/vod/clients/${id}/regenerate/`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-xc-clients'] }),
  })
  const deleteXcClient = useMutation({
    mutationFn: (id: number) => api.delete(`/vod/clients/${id}/`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-xc-clients'] }),
  })
  const [revealedClientId, setRevealedClientId] = useState<number | null>(null)
  const [expandedCategoryAccessClientId, setExpandedCategoryAccessClientId] = useState<number | null>(null)
  const [categoryAccessForm, setCategoryAccessForm] = useState<Set<number> | null>(null)
  const setClientCategoryAllowlist = useMutation({
    mutationFn: ({ id, ids }: { id: number; ids: number[] | null }) =>
      api.patch(`/vod/clients/${id}/`, ids === null ? { clear_category_allowlist: true } : { category_allowlist: ids.join(',') }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-xc-clients'] })
      setExpandedCategoryAccessClientId(null)
      setCategoryAccessForm(null)
    },
  })

  // ── Dispatcharr connections (who VOD Manager reaches out to -- the other
  // side of xc_clients above, who's allowed to reach in) ──
  const dispatcharrConnectionsQuery = useQuery<DispatcharrConnection[]>({
    queryKey: ['vod-dispatcharr-connections'],
    queryFn:  () => api.get('/vod/dispatcharr-connections/').then((r) => r.data),
  })
  const [newConnLabel, setNewConnLabel] = useState('')
  const [newConnUrl, setNewConnUrl] = useState('')
  const [newConnToken, setNewConnToken] = useState('')
  const createDispatcharrConnection = useMutation({
    mutationFn: () => api.post('/vod/dispatcharr-connections/', { label: newConnLabel, url: newConnUrl, token: newConnToken }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-dispatcharr-connections'] })
      setNewConnLabel(''); setNewConnUrl(''); setNewConnToken('')
    },
  })
  const updateDispatcharrConnection = useMutation({
    mutationFn: ({ id, ...body }: { id: number; label?: string; url?: string; token?: string; vod_relay_account_id?: number; clear_vod_relay_account_id?: boolean }) =>
      api.patch(`/vod/dispatcharr-connections/${id}/`, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-dispatcharr-connections'] }),
  })
  const deleteDispatcharrConnection = useMutation({
    mutationFn: (id: number) => api.delete(`/vod/dispatcharr-connections/${id}/`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-dispatcharr-connections'] }),
    onError:    (e: any) => notify(e?.response?.data?.detail ?? 'Delete failed.'),
  })
  // The real token is deliberately never included in dispatcharrConnectionsQuery's
  // response (backend/vod_routes.py's _redact_connection) -- fetched on demand
  // here only when the admin actually clicks "reveal," instead of sitting in an
  // already-fetched query cache the moment the page loads.
  const [revealedConnId, setRevealedConnId] = useState<number | null>(null)
  const [revealedConnToken, setRevealedConnToken] = useState<string | null>(null)
  const revealDispatcharrConnectionToken = useMutation({
    mutationFn: (id: number) => api.get(`/vod/dispatcharr-connections/${id}/token/`).then((r) => r.data.token as string),
    onSuccess: (token, id) => { setRevealedConnToken(token); setRevealedConnId(id) },
  })

  // DVR is a capability of a connection, not a separate "provider" the
  // admin adds elsewhere -- see backend/vod_db.py's enable_dvr_for_connection
  // docstring for why a providers row still exists underneath (the pool's
  // multi-source failover/export queries need it), even though nothing here
  // ever calls it that. dvrModalConnectionId drives the DVR settings Modal
  // below the Dispatcharr Connections table.
  const [dvrModalConnectionId, setDvrModalConnectionId] = useState<number | null>(null)
  const [dvrModalForm, setDvrModalForm] = useState({
    dvr_local_path: '', dvr_movie_category_id: '', dvr_series_category_id: '', priority: '0',
    dvr_delete_after_copy: false,
  })
  const enableDvrForConnection = useMutation({
    mutationFn: (connectionId: number) => api.post(`/vod/dispatcharr-connections/${connectionId}/dvr/`, {
      dvr_local_path: dvrModalForm.dvr_local_path.trim() || null,
      dvr_movie_category_id: dvrModalForm.dvr_movie_category_id ? Number(dvrModalForm.dvr_movie_category_id) : null,
      dvr_series_category_id: dvrModalForm.dvr_series_category_id ? Number(dvrModalForm.dvr_series_category_id) : null,
      priority: Number(dvrModalForm.priority) || 0,
      dvr_delete_after_copy: dvrModalForm.dvr_delete_after_copy,
    }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-providers'] })
      setDvrModalConnectionId(null)
    },
  })
  const disableDvrForConnection = useMutation({
    mutationFn: (connectionId: number) => api.delete(`/vod/dispatcharr-connections/${connectionId}/dvr/`),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-providers'] })
      setDvrModalConnectionId(null)
    },
  })

  // Real user request 2026-07-31: the admin already told Dispatcharr about
  // every real XC login when they set it up for live TV -- no reason to
  // make them retype the same username/password into a provider row here
  // too, or keep the two in sync by hand if a login's password ever
  // changes. Works at the PROFILE level, not just the account: live
  // testing against real multi-login providers showed one Dispatcharr
  // account can represent several separate real logins as distinct
  // profiles, each independently capped -- see backend/vod_sync.py's
  // list_discoverable_profiles docstring for the full story (confirmed
  // live: summing real profiles' max_streams reproduced known real
  // per-provider connection totals exactly).
  const [discoverModalConnectionId, setDiscoverModalConnectionId] = useState<number | null>(null)
  const [discoverSelectedIds, setDiscoverSelectedIds] = useState<Set<string>>(new Set())
  const [discoverStartInactive, setDiscoverStartInactive] = useState(true)
  const discoverKey = (a: { dispatcharr_account_id: number; dispatcharr_profile_id: number }) =>
    `${a.dispatcharr_account_id}:${a.dispatcharr_profile_id}`
  const discoverAccountsQuery = useQuery<DiscoveredAccount[]>({
    queryKey: ['vod-dispatcharr-discover-accounts', discoverModalConnectionId],
    queryFn:  () => api.get(`/vod/dispatcharr-connections/${discoverModalConnectionId}/discover-accounts/`).then((r) => r.data),
    enabled:  discoverModalConnectionId != null,
  })
  const importDiscoveredAccounts = useMutation({
    mutationFn: () => api.post(`/vod/dispatcharr-connections/${discoverModalConnectionId}/discover-accounts/import/`, {
      profiles: Array.from(discoverSelectedIds).map((key) => {
        const [dispatcharr_account_id, dispatcharr_profile_id] = key.split(':').map(Number)
        return { dispatcharr_account_id, dispatcharr_profile_id }
      }),
      start_inactive: discoverStartInactive,
    }).then((r) => r.data),
    onSuccess: (data: { imported: unknown[]; skipped: { name: string; reason: string }[] }) => {
      qc.invalidateQueries({ queryKey: ['vod-dispatcharr-discover-accounts', discoverModalConnectionId] })
      qc.invalidateQueries({ queryKey: ['vod-providers'] })
      setDiscoverSelectedIds(new Set())
      if (data.skipped.length) {
        setRecheckResult(`Imported ${data.imported.length}. Skipped: ${data.skipped.map((s) => `${s.name} (${s.reason})`).join('; ')}`)
      }
    },
  })
  // vod_manager-gd5: group selected discovered profiles into one provider's
  // sub-accounts instead of one separate provider row each -- the
  // Discover-flow equivalent of the Merge Providers tool, but for profiles
  // that were never separately imported as providers at all.
  const [groupSubAccountsOpen, setGroupSubAccountsOpen] = useState(false)
  const [groupTargetProviderId, setGroupTargetProviderId] = useState<number | ''>('')
  const [groupNewProviderName, setGroupNewProviderName] = useState('')
  const groupIntoSubAccounts = useMutation({
    mutationFn: () => api.post(`/vod/dispatcharr-connections/${discoverModalConnectionId}/discover-accounts/import-as-subaccounts/`, {
      profiles: Array.from(discoverSelectedIds).map((key) => {
        const [dispatcharr_account_id, dispatcharr_profile_id] = key.split(':').map(Number)
        return { dispatcharr_account_id, dispatcharr_profile_id }
      }),
      provider_id: groupTargetProviderId === '' ? null : groupTargetProviderId,
      new_provider_name: groupTargetProviderId === '' ? groupNewProviderName : null,
      start_inactive: discoverStartInactive,
    }).then((r) => r.data),
    onSuccess: (data: { provider: { name: string } | null; sub_accounts_created: number; skipped: { name: string; reason: string }[] }) => {
      const createdNewProvider = groupTargetProviderId === ''
      const skippedMsg = data.skipped.length ? ` Skipped: ${data.skipped.map((s) => `${s.name} (${s.reason})`).join('; ')}` : ''
      const totalGrouped = data.sub_accounts_created + (createdNewProvider && data.provider ? 1 : 0)
      qc.invalidateQueries({ queryKey: ['vod-dispatcharr-discover-accounts', discoverModalConnectionId] })
      qc.invalidateQueries({ queryKey: ['vod-providers'] })
      setDiscoverSelectedIds(new Set())
      setGroupSubAccountsOpen(false)
      setGroupTargetProviderId('')
      setGroupNewProviderName('')
      setRecheckResult(`Grouped ${totalGrouped} profile(s) into "${data.provider?.name}".${skippedMsg}`)
    },
  })
  const [recheckResult, setRecheckResult] = useState<string | null>(null)
  const recheckDiscoveredCredentials = useMutation({
    mutationFn: () => api.post(`/vod/dispatcharr-connections/${discoverModalConnectionId}/discover-accounts/recheck/`).then((r) => r.data),
    onSuccess: (data: { changed: string[]; unchanged_count: number }) => {
      setRecheckResult(
        data.changed.length
          ? `Updated credentials for: ${data.changed.join(', ')}. ${data.unchanged_count} unchanged.`
          : `No changes — all ${data.unchanged_count} already-imported provider(s) still match Dispatcharr.`
      )
      qc.invalidateQueries({ queryKey: ['vod-providers'] })
    },
  })

  // Automated one-shot: creates the XC client + Dispatcharr-side M3U
  // account + saved connection in one step instead of doing all three by
  // hand (see vod_sync.connect_dispatcharr_instance).
  const [connectLabel, setConnectLabel] = useState('')
  const [connectUrl, setConnectUrl] = useState('')
  const [connectToken, setConnectToken] = useState('')
  const [connectPublicUrl, setConnectPublicUrl] = useState(window.location.origin)
  const [connectResult, setConnectResult] = useState<string | null>(null)
  const connectInstance = useMutation({
    mutationFn: () => api.post('/vod/dispatcharr-connections/connect/', {
      label: connectLabel, url: connectUrl, token: connectToken, vod_manager_public_url: connectPublicUrl,
    }),
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ['vod-dispatcharr-connections'] })
      qc.invalidateQueries({ queryKey: ['vod-xc-clients'] })
      setConnectResult(`Connected — Dispatcharr account #${r.data.dispatcharr_account.id} created, pointed at ${connectPublicUrl}. Go enable VOD and pick groups for it on that instance.`)
      setConnectLabel(''); setConnectUrl(''); setConnectToken('')
    },
    onError: (e: any) => setConnectResult(`Connect failed: ${e?.response?.data?.detail ?? e.message}`),
  })

  // ── Bulk enrichment ──
  const enrichProgressQuery = useQuery<EnrichProgress>({
    queryKey: ['vod-enrich-progress'],
    queryFn:  () => api.get('/vod/enrich-all/status/').then((r) => r.data),
    refetchInterval: (query) => (query.state.data?.running ? 2000 : false),
  })
  const episodeDiscoveryQuery = useQuery<EpisodeDiscoveryProgress>({
    queryKey: ['vod-episode-discovery-progress'],
    queryFn: () => api.get('/vod/episode-discovery/status/').then((r) => r.data),
    refetchInterval: (query) => (query.state.data?.running ? 2000 : 10000),
  })
  const cancelEpisodeDiscovery = useMutation({
    mutationFn: () => api.post('/vod/episode-discovery/cancel/'),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-episode-discovery-progress'] }),
  })
  const episodeDiscovery = episodeDiscoveryQuery.data
  const syncHistoryQuery = useQuery<CatalogSyncRun[]>({
    queryKey: ['vod-sync-history'],
    queryFn: () => api.get('/vod/sync-history/').then((r) => r.data),
    refetchInterval: 10000,
  })
  const [syncHistorySelected, setSyncHistorySelected] = useState<Set<number>>(new Set())
  const [syncHistoryOpen, setSyncHistoryOpen] = useState<number | null>(null)
  const [syncHistoryEventTab, setSyncHistoryEventTab] = useState<'movie' | 'series'>('movie')
  const syncHistoryDetailQuery = useQuery<CatalogSyncRun>({
    queryKey: ['vod-sync-history-detail', syncHistoryOpen],
    queryFn: () => api.get(`/vod/sync-history/${syncHistoryOpen}/`).then((r) => r.data),
    enabled: syncHistoryOpen != null,
  })
  const deleteSyncHistory = useMutation({
    mutationFn: (runIds: number[]) => api.delete('/vod/sync-history/', { data: { run_ids: runIds } }),
    onSuccess: () => {
      setSyncHistorySelected(new Set())
      setSyncHistoryOpen(null)
      qc.invalidateQueries({ queryKey: ['vod-sync-history'] })
    },
  })
  const xcCredentialsQuery = useQuery<XcCredentials>({
    queryKey: ['vod-xc-credentials'],
    queryFn:  () => api.get('/vod/xc-credentials/').then((r) => r.data),
    retry: false,
  })
  const tmdbSettingsQuery = useQuery<{ has_api_key: boolean }>({
    queryKey: ['vod-tmdb-settings'],
    queryFn:  () => api.get('/vod/tmdb-settings/').then((r) => r.data),
  })
  const [tmdbApiKeyInput, setTmdbApiKeyInput] = useState('')
  const saveTmdbApiKey = useMutation({
    mutationFn: () => api.post('/vod/tmdb-settings/', { api_key: tmdbApiKeyInput }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-tmdb-settings'] })
      setTmdbApiKeyInput('')
    },
  })
  // MDBList -- second public-list-sync source alongside TMDB Lists, see
  // vod_list_sync.py. Same has-key/never-round-trips pattern as TMDB above.
  const mdblistSettingsQuery = useQuery<{ has_api_key: boolean }>({
    queryKey: ['vod-mdblist-settings'],
    queryFn:  () => api.get('/vod/mdblist-settings/').then((r) => r.data),
  })
  const [mdblistApiKeyInput, setMdblistApiKeyInput] = useState('')
  const saveMdblistApiKey = useMutation({
    mutationFn: () => api.post('/vod/mdblist-settings/', { api_key: mdblistApiKeyInput }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-mdblist-settings'] })
      setMdblistApiKeyInput('')
    },
  })
  // SMTP -- powers notifications.notify_quota_threshold (DVR disk-quota
  // warnings, the only trigger today). Password never round-trips back to
  // the browser (has_password only), same pattern as the TMDB key above.
  const smtpSettingsQuery = useQuery<{
    host: string | null; port: number; username: string | null; has_password: boolean
    from_address: string | null; use_tls: boolean; admin_recipients: string[]
  }>({
    queryKey: ['vod-smtp-settings'],
    queryFn:  () => api.get('/vod/smtp-settings/').then((r) => r.data),
  })
  const [smtpForm, setSmtpForm] = useState({
    host: '', port: '587', username: '', password: '', from_address: '', use_tls: true, admin_recipients: '',
  })
  useEffect(() => {
    if (!smtpSettingsQuery.data) return
    const s = smtpSettingsQuery.data
    setSmtpForm({
      host: s.host ?? '', port: String(s.port ?? 587), username: s.username ?? '', password: '',
      from_address: s.from_address ?? '', use_tls: s.use_tls, admin_recipients: (s.admin_recipients ?? []).join(', '),
    })
  }, [smtpSettingsQuery.data])
  const saveSmtpSettings = useMutation({
    mutationFn: () => api.post('/vod/smtp-settings/', {
      host: smtpForm.host || null,
      port: Number(smtpForm.port) || 587,
      username: smtpForm.username || null,
      password: smtpForm.password || null,
      from_address: smtpForm.from_address || null,
      use_tls: smtpForm.use_tls,
      admin_recipients: smtpForm.admin_recipients.split(',').map((s) => s.trim()).filter(Boolean),
    }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-smtp-settings'] }),
  })
  const aiSettingsQuery = useQuery<{
    provider: AiProvider
    model: string
    has_anthropic_key: boolean
    has_openai_key: boolean
    has_gemini_key: boolean
  }>({
    queryKey: ['vod-ai-settings'],
    queryFn:  () => api.get('/vod/ai-settings/').then((r) => r.data),
  })
  const [aiModelInput, setAiModelInput] = useState('')
  const saveAiProvider = useMutation({
    mutationFn: (body: { provider: string; model?: string }) => api.post('/vod/ai-settings/', body),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-ai-settings'] })
      setAiModelInput('')
    },
  })
  const defaultCategoriesPromptQuery = useQuery<{ show: boolean }>({
    queryKey: ['vod-default-categories-prompt'],
    queryFn:  () => api.get('/vod/default-categories-prompt/').then((r) => r.data),
  })
  const answerDefaultCategoriesPrompt = useMutation({
    mutationFn: (includeAdult: boolean) => api.post('/vod/default-categories-prompt/', { include_adult: includeAdult }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-default-categories-prompt'] })
      qc.invalidateQueries({ queryKey: ['vod-categories'] })
    },
  })
  const importLanguageExclusionQuery = useQuery<{ exclude_prefixes: string[]; exclude_non_latin: boolean }>({
    queryKey: ['vod-import-language-exclusion'],
    queryFn:  () => api.get('/vod/import-language-exclusion/').then((r) => r.data),
  })
  const languagePrefixesQuery = useQuery<{ code: string; count: number }[]>({
    queryKey: ['vod-import-language-prefixes'],
    queryFn:  () => api.get('/vod/import-language-exclusion/prefixes/').then((r) => r.data),
  })
  const saveImportLanguageExclusion = useMutation({
    mutationFn: (body: { exclude_prefixes: string[]; exclude_non_latin: boolean }) =>
      api.post('/vod/import-language-exclusion/', body),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-import-language-exclusion'] }),
  })
  // Draft selection, committed only on Save -- codes are whatever a
  // provider happens to tag content with (not a fixed list), so the picker
  // is built from what's actually seen in the pool right now, unioned with
  // whatever's already saved (a previously-excluded code a provider no
  // longer uses should still show up, checked, not silently vanish).
  const [languageSearch, setLanguageSearch] = useState('')
  const [languageShowFilter, setLanguageShowFilter] = useState<'all' | 'selected' | 'unselected'>('all')
  const [languageDraft, setLanguageDraft] = useState<Set<string>>(new Set())
  const [languageLastClickedIndex, setLanguageLastClickedIndex] = useState<number | null>(null)
  const languageDraftInitialized = useRef(false)
  useEffect(() => {
    if (languageDraftInitialized.current || !importLanguageExclusionQuery.data) return
    languageDraftInitialized.current = true
    setLanguageDraft(new Set(importLanguageExclusionQuery.data.exclude_prefixes))
  }, [importLanguageExclusionQuery.data])
  const allLanguageCodes = (() => {
    const counts = new Map((languagePrefixesQuery.data ?? []).map((p) => [p.code, p.count]))
    for (const code of importLanguageExclusionQuery.data?.exclude_prefixes ?? []) {
      if (!counts.has(code)) counts.set(code, 0)
    }
    return [...counts.entries()]
      .map(([code, count]) => ({ code, count }))
      .sort((a, b) => b.count - a.count || a.code.localeCompare(b.code))
  })()
  const visibleLanguageCodes = allLanguageCodes.filter((c) => {
    const label = `${c.code} ${LANGUAGE_CODE_NAMES[c.code] ?? ''}`.toLowerCase()
    if (languageSearch && !label.includes(languageSearch.toLowerCase())) return false
    if (languageShowFilter === 'selected' && !languageDraft.has(c.code)) return false
    if (languageShowFilter === 'unselected' && languageDraft.has(c.code)) return false
    return true
  })
  function toggleLanguageSelected(code: string, index: number, shiftKey: boolean) {
    const willBeChecked = !languageDraft.has(code)
    const next = new Set(languageDraft)
    if (shiftKey && languageLastClickedIndex != null) {
      const [start, end] = [languageLastClickedIndex, index].sort((a, b) => a - b)
      for (let j = start; j <= end; j++) {
        const c = visibleLanguageCodes[j]?.code
        if (c == null) continue
        if (willBeChecked) next.add(c); else next.delete(c)
      }
    } else {
      if (willBeChecked) next.add(code); else next.delete(code)
    }
    setLanguageDraft(next)
    setLanguageLastClickedIndex(index)
  }
  // Import Country Exclusion -- sibling to Import Language Exclusion above,
  // same shape/pattern, keyed on a title's trailing "(<country code>)" tag
  // instead of a leading language prefix. Real motivating case: an
  // internationally-franchised show importing several genuinely-different
  // country editions under the same base title, with no way to keep just
  // the ones wanted without archiving them one at a time by hand.
  const importCountryExclusionQuery = useQuery<{ exclude_country_codes: string[] }>({
    queryKey: ['vod-import-country-exclusion'],
    queryFn:  () => api.get('/vod/import-country-exclusion/').then((r) => r.data),
  })
  const countryCodesQuery = useQuery<{ code: string; count: number }[]>({
    queryKey: ['vod-import-country-codes'],
    queryFn:  () => api.get('/vod/import-country-exclusion/codes/').then((r) => r.data),
  })
  const saveImportCountryExclusion = useMutation({
    mutationFn: (body: { exclude_country_codes: string[] }) =>
      api.post('/vod/import-country-exclusion/', body),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-import-country-exclusion'] }),
  })
  const [countrySearch, setCountrySearch] = useState('')
  const [countryShowFilter, setCountryShowFilter] = useState<'all' | 'selected' | 'unselected'>('all')
  const [countryDraft, setCountryDraft] = useState<Set<string>>(new Set())
  const [countryLastClickedIndex, setCountryLastClickedIndex] = useState<number | null>(null)
  const countryDraftInitialized = useRef(false)
  useEffect(() => {
    if (countryDraftInitialized.current || !importCountryExclusionQuery.data) return
    countryDraftInitialized.current = true
    setCountryDraft(new Set(importCountryExclusionQuery.data.exclude_country_codes))
  }, [importCountryExclusionQuery.data])
  const allCountryCodes = (() => {
    const counts = new Map((countryCodesQuery.data ?? []).map((p) => [p.code, p.count]))
    for (const code of importCountryExclusionQuery.data?.exclude_country_codes ?? []) {
      if (!counts.has(code)) counts.set(code, 0)
    }
    return [...counts.entries()]
      .map(([code, count]) => ({ code, count }))
      .sort((a, b) => b.count - a.count || a.code.localeCompare(b.code))
  })()
  const visibleCountryCodes = allCountryCodes.filter((c) => {
    const label = `${c.code} ${COUNTRY_CODE_NAMES[c.code] ?? ''}`.toLowerCase()
    if (countrySearch && !label.includes(countrySearch.toLowerCase())) return false
    if (countryShowFilter === 'selected' && !countryDraft.has(c.code)) return false
    if (countryShowFilter === 'unselected' && countryDraft.has(c.code)) return false
    return true
  })
  function toggleCountrySelected(code: string, index: number, shiftKey: boolean) {
    const willBeChecked = !countryDraft.has(code)
    const next = new Set(countryDraft)
    if (shiftKey && countryLastClickedIndex != null) {
      const [start, end] = [countryLastClickedIndex, index].sort((a, b) => a - b)
      for (let j = start; j <= end; j++) {
        const c = visibleCountryCodes[j]?.code
        if (c == null) continue
        if (willBeChecked) next.add(c); else next.delete(c)
      }
    } else {
      if (willBeChecked) next.add(code); else next.delete(code)
    }
    setCountryDraft(next)
    setCountryLastClickedIndex(index)
  }
  // Enabled Playback Languages -- separate from the exclusion picker above:
  // that one gates future imports by raw_name prefix (archives on import,
  // via _should_auto_archive); this is a live filter over the language
  // already computed on every source row (see config.get_enabled_languages),
  // so toggling it takes effect immediately on already-imported content in
  // both directions (see vod_db.archive_disabled_language_content, which
  // re-evaluates review_excluded both ways).
  const enabledLanguagesQuery = useQuery<{ codes: string[]; primary_language?: string }>({
    queryKey: ['vod-enabled-languages'],
    queryFn:  () => api.get('/vod/enabled-languages/').then((r) => r.data),
  })
  const saveEnabledLanguages = useMutation({
    mutationFn: (codes: string[]) => api.post('/vod/enabled-languages/', { codes }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-enabled-languages'] }),
  })
  const [primaryLanguageDraft, setPrimaryLanguageDraft] = useState('EN')
  useEffect(() => {
    if (enabledLanguagesQuery.data?.primary_language) setPrimaryLanguageDraft(enabledLanguagesQuery.data.primary_language)
  }, [enabledLanguagesQuery.data?.primary_language])
  const savePrimaryLanguage = useMutation({
    mutationFn: (code: string) => api.post('/vod/primary-language/', { code }).then((r) => r.data),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-enabled-languages'] })
      notify('Primary language saved.')
    },
    onError: (err: any) => notify(err?.response?.data?.detail ?? 'Could not save primary language.'),
  })
  const [enabledLanguageDraft, setEnabledLanguageDraft] = useState<Set<string>>(new Set())
  const enabledLanguageDraftInitialized = useRef(false)
  useEffect(() => {
    if (enabledLanguageDraftInitialized.current || !enabledLanguagesQuery.data) return
    enabledLanguageDraftInitialized.current = true
    setEnabledLanguageDraft(new Set(enabledLanguagesQuery.data.codes))
  }, [enabledLanguagesQuery.data])
  // Same pool-prefix data source as the exclusion picker above -- these are
  // the same per-source language codes, just gated by a different setting.
  // EN/ES always shown even at zero count: they're the default-enabled
  // pair (see config.get_enabled_languages), so a fresh install shouldn't
  // have to hunt for them in an empty list.
  const allEnabledLanguageCodes = (() => {
    const counts = new Map((languagePrefixesQuery.data ?? []).map((p) => [p.code, p.count]))
    for (const code of enabledLanguagesQuery.data?.codes ?? []) {
      if (!counts.has(code)) counts.set(code, 0)
    }
    if (!counts.has('EN')) counts.set('EN', 0)
    if (!counts.has('ES')) counts.set('ES', 0)
    return [...counts.entries()]
      .map(([code, count]) => ({ code, count }))
      .sort((a, b) => b.count - a.count || a.code.localeCompare(b.code))
  })()
  function toggleEnabledLanguage(code: string) {
    const next = new Set(enabledLanguageDraft)
    if (next.has(code)) next.delete(code); else next.add(code)
    setEnabledLanguageDraft(next)
  }
  const [applyExclusionsJobId, setApplyExclusionsJobId] = useState<string | null>(null)
  const applyImportExclusionsNow = useMutation({
    mutationFn: () => api.post('/vod/import-exclusions/apply-now/'),
    onSuccess: (r) => setApplyExclusionsJobId(r.data.job_id),
  })
  type ApplyExclusionsProviderResult = {
    provider: string; error?: string
    movies_created?: number; movies_matched?: number; movies_archived?: number; movies_unarchived?: number
    series_created?: number; series_matched?: number; series_archived?: number; series_unarchived?: number
  }
  const applyExclusionsJobQuery = useQuery<{
    status: string; total: number; completed: number; current_provider: string | null
    phase?: string
    results: ApplyExclusionsProviderResult[]; error: string | null
  }>({
    queryKey: ['vod-apply-exclusions-job', applyExclusionsJobId],
    queryFn:  () => api.get(`/vod/import-exclusions/apply-now/${applyExclusionsJobId}/`).then((r) => r.data),
    enabled:  !!applyExclusionsJobId,
    refetchInterval: (query) => (query.state.data?.status === 'running' ? 1200 : false),
  })
  useEffect(() => {
    if (applyExclusionsJobQuery.data?.status === 'done') {
      qc.invalidateQueries({ queryKey: ['vod-providers'] })
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
      qc.invalidateQueries({ queryKey: ['vod-series'] })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [applyExclusionsJobQuery.data?.status])
  const [aiKeyInputs, setAiKeyInputs] = useState<{ anthropic: string; openai: string; gemini: string }>({
    anthropic: '', openai: '', gemini: '',
  })
  const saveAiKey = useMutation({
    mutationFn: (provider: 'anthropic' | 'openai' | 'gemini') =>
      api.post('/vod/ai-settings/key/', { provider, api_key: aiKeyInputs[provider] }),
    onSuccess: (_res, provider) => {
      qc.invalidateQueries({ queryKey: ['vod-ai-settings'] })
      setAiKeyInputs((prev) => ({ ...prev, [provider]: '' }))
    },
  })
  const lockoutSettingsQuery = useQuery<LockoutSettings>({
    queryKey: ['vod-lockout-settings'],
    queryFn:  () => api.get('/vod/lockout-settings/').then((r) => r.data),
  })
  const [lockoutForm, setLockoutForm] = useState<LockoutSettings | null>(null)
  const lockoutValues = lockoutForm ?? lockoutSettingsQuery.data ?? null
  const saveLockoutSettings = useMutation({
    mutationFn: () => api.post('/vod/lockout-settings/', lockoutValues),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-lockout-settings'] })
      setLockoutForm(null)
    },
  })
  const hideDvrTabSettingQuery = useQuery<{ hidden: boolean }>({
    queryKey: ['hide-dvr-tab'],
    queryFn:  () => api.get('/vod/hide-dvr-tab/').then((r) => r.data),
  })
  const setHideDvrTab = useMutation({
    mutationFn: (hidden: boolean) => api.post('/vod/hide-dvr-tab/', { hidden }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['hide-dvr-tab'] }),
  })
  const refreshSettingsQuery = useQuery<RefreshSettings>({
    queryKey: ['vod-refresh-settings'],
    queryFn:  () => api.get('/vod/refresh-settings/').then((r) => r.data),
  })
  const [refreshForm, setRefreshForm] = useState<{
    catalog_refresh_hours_xc: string
    catalog_refresh_hours_plex: string
    catalog_refresh_hours_emby: string
    catalog_refresh_hours_jellyfin: string
    enrichment_ttl_hours: string
    tmdb_sync_hours: string
    smart_category_reconciliation_enabled: boolean
    trickle_batch: string
    trickle_pause_minutes: string
    trickle_spacing_seconds: string
  } | null>(null)
  const secToHrStr = (s: number | null | undefined) => (s == null ? '' : String(s / 3600))
  const refreshValues = refreshForm ?? (refreshSettingsQuery.data ? {
    catalog_refresh_hours_xc:       secToHrStr(refreshSettingsQuery.data.catalog_refresh_seconds_xc),
    catalog_refresh_hours_plex:     secToHrStr(refreshSettingsQuery.data.catalog_refresh_seconds_plex),
    catalog_refresh_hours_emby:     secToHrStr(refreshSettingsQuery.data.catalog_refresh_seconds_emby),
    catalog_refresh_hours_jellyfin: secToHrStr(refreshSettingsQuery.data.catalog_refresh_seconds_jellyfin),
    enrichment_ttl_hours:           secToHrStr(refreshSettingsQuery.data.enrichment_ttl_seconds),
    tmdb_sync_hours:                secToHrStr(refreshSettingsQuery.data.tmdb_sync_interval_seconds),
    smart_category_reconciliation_enabled: refreshSettingsQuery.data.smart_category_reconciliation_enabled,
    trickle_batch:                  String(refreshSettingsQuery.data.episode_trickle_batch),
    trickle_pause_minutes:          String(refreshSettingsQuery.data.episode_trickle_interval_seconds / 60),
    trickle_spacing_seconds:        String(refreshSettingsQuery.data.episode_trickle_spacing_seconds),
  } : null)
  const trickleEstimate = (() => {
    if (!refreshValues) return null
    const batch = Number(refreshValues.trickle_batch)
    const pause = Math.max(5, Number(refreshValues.trickle_pause_minutes)) * 60
    const spacing = Math.max(1, Number(refreshValues.trickle_spacing_seconds))
    if (![batch, pause, spacing].every(Number.isFinite)) return null
    if (batch <= 0) return 'Off: this scheduled trickle is disabled; existing import, enrichment, and on-demand paths remain active.'
    const perHour = Math.round((batch * 3600) / (batch * spacing + pause))
    return `About ${perHour.toLocaleString()} shows per hour per provider, one request every ${spacing} s during a batch.`
  })()
  const saveRefreshSettings = useMutation({
    mutationFn: () => {
      const hrToSec = (v: string) => Math.round(Number(v) * 3600)
      return api.post('/vod/refresh-settings/', {
        catalog_refresh_seconds_xc:       hrToSec(refreshValues!.catalog_refresh_hours_xc),
        catalog_refresh_seconds_plex:     hrToSec(refreshValues!.catalog_refresh_hours_plex),
        catalog_refresh_seconds_emby:     hrToSec(refreshValues!.catalog_refresh_hours_emby),
        catalog_refresh_seconds_jellyfin: hrToSec(refreshValues!.catalog_refresh_hours_jellyfin),
        enrichment_ttl_seconds:           hrToSec(refreshValues!.enrichment_ttl_hours),
        tmdb_sync_interval_seconds:       refreshValues!.tmdb_sync_hours.trim() ? hrToSec(refreshValues!.tmdb_sync_hours) : null,
        smart_category_reconciliation_enabled: refreshValues!.smart_category_reconciliation_enabled,
        episode_trickle_batch: Math.round(Number(refreshValues!.trickle_batch)),
        episode_trickle_interval_seconds: Math.round(Number(refreshValues!.trickle_pause_minutes) * 60),
        episode_trickle_spacing_seconds: Number(refreshValues!.trickle_spacing_seconds),
      })
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-refresh-settings'] })
      setRefreshForm(null)
    },
  })
  // ── Backup & Restore ──
  const backupComponentsQuery = useQuery<BackupComponent[]>({
    queryKey: ['backup-components'],
    queryFn:  () => api.get('/backup/components/').then((r) => r.data),
  })
  const [backupBusyId, setBackupBusyId] = useState<string | null>(null)
  async function downloadBackup(c: BackupComponent) {
    setBackupBusyId(c.id)
    try {
      const res = await api.get(`/backup/download/${c.id}/`, { responseType: 'blob' })
      const url = URL.createObjectURL(res.data)
      const a = document.createElement('a')
      a.href = url
      a.download = c.id === 'database' ? 'vod_db.sqlite' : `${c.id}.json`
      document.body.appendChild(a)
      a.click()
      a.remove()
      URL.revokeObjectURL(url)
    } finally {
      setBackupBusyId(null)
    }
  }
  const restoreBackup = useMutation({
    mutationFn: ({ id, file }: { id: string; file: File }) => {
      const form = new FormData()
      form.append('file', file)
      return api.post(`/backup/restore/${id}/`, form)
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ['backup-components'] }),
  })
  const [diagnosticsBusy, setDiagnosticsBusy] = useState(false)
  async function downloadDiagnostics() {
    setDiagnosticsBusy(true)
    try {
      const res = await api.get('/diagnostics/logs/', { responseType: 'blob' })
      const url = URL.createObjectURL(res.data)
      const a = document.createElement('a')
      a.href = url
      const stamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19)
      a.download = `vod-manager-diagnostics-${stamp}.log`
      document.body.appendChild(a)
      a.click()
      a.remove()
      URL.revokeObjectURL(url)
    } finally {
      setDiagnosticsBusy(false)
    }
  }
  const resetBackup = useMutation({
    mutationFn: (id: string) => api.post(`/backup/reset/${id}/`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['backup-components'] }),
  })
  function formatBytes(n: number): string {
    if (n < 1024) return `${n} B`
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
    return `${(n / 1024 / 1024).toFixed(1)} MB`
  }
  const restoreFileInputRef = useRef<HTMLInputElement>(null)
  const [restoreTargetId, setRestoreTargetId] = useState<string | null>(null)
  function handleRestoreFileChosen(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (file && restoreTargetId) restoreBackup.mutate({ id: restoreTargetId, file })
    setRestoreTargetId(null)
  }

  const startBulkEnrich = useMutation({
    mutationFn: (force: boolean) => api.post('/vod/enrich-all/', null, { params: { force } }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-enrich-progress'] })
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
      qc.invalidateQueries({ queryKey: ['vod-series'] })
    },
  })
  const enrichProgress = enrichProgressQuery.data
  const wasEnrichRunning = useRef(false)
  useEffect(() => {
    if (wasEnrichRunning.current && enrichProgress && !enrichProgress.running) {
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
      qc.invalidateQueries({ queryKey: ['vod-series'] })
    }
    wasEnrichRunning.current = !!enrichProgress?.running
  }, [enrichProgress?.running])

  // ── Metadata rewrite rules ──
  const metadataRulesQuery = useQuery<MetadataRule[]>({
    queryKey: ['vod-metadata-rules'],
    queryFn:  () => api.get('/vod/metadata-rules/').then((r) => r.data),
  })
  const [ruleForm, setRuleForm] = useState({
    content_type: 'both' as 'movie' | 'series' | 'both',
    field: 'name' as typeof REWRITABLE_FIELDS[number],
    pattern: '', replacement: '', is_regex: false,
  })
  const addRule = useMutation({
    mutationFn: () => api.post('/vod/metadata-rules/', ruleForm),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-metadata-rules'] })
      setRuleForm({ content_type: 'both', field: 'name', pattern: '', replacement: '', is_regex: false })
    },
  })
  const toggleRuleActive = useMutation({
    mutationFn: ({ id, active }: { id: number; active: boolean }) =>
      api.post(`/vod/metadata-rules/${id}/active/`, null, { params: { is_active: active } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-metadata-rules'] }),
  })
  const deleteRule = useMutation({
    mutationFn: (id: number) => api.delete(`/vod/metadata-rules/${id}/`),
    onSuccess:  () => qc.invalidateQueries({ queryKey: ['vod-metadata-rules'] }),
  })

  // Live preview of the rule currently being drafted, debounced so it
  // doesn't fire a query on every keystroke -- real user request
  // 2026-07-31, alongside the literal-by-default matching and the apply-
  // time blast-radius guard below: a rule meant to strip a literal string
  // had no way to check what it would actually match before committing it
  // against the whole pool.
  const [debouncedRuleForm, setDebouncedRuleForm] = useState(ruleForm)
  useEffect(() => {
    const t = setTimeout(() => setDebouncedRuleForm(ruleForm), 400)
    return () => clearTimeout(t)
  }, [ruleForm.field, ruleForm.pattern, ruleForm.replacement, ruleForm.is_regex])
  const rulePreviewQuery = useQuery<{ total_pool: number; match_count: number; samples: { id: number; before: string | null; after: string | null }[] }>({
    queryKey: ['vod-metadata-rule-preview', debouncedRuleForm],
    queryFn:  () => api.post('/vod/metadata-rules/preview/', {
      content_type: debouncedRuleForm.content_type === 'both' ? 'movie' : debouncedRuleForm.content_type,
      field: debouncedRuleForm.field, pattern: debouncedRuleForm.pattern,
      replacement: debouncedRuleForm.replacement, is_regex: debouncedRuleForm.is_regex,
    }).then((r) => r.data),
    enabled: !!debouncedRuleForm.pattern.trim(),
  })

  const [applyRulesResult, setApplyRulesResult] = useState<string | null>(null)
  const applyRules = useMutation({
    mutationFn: ({ contentType, force }: { contentType: 'movie' | 'series'; force: boolean }) =>
      api.post('/vod/metadata-rules/apply/', null, { params: { content_type: contentType, force } }).then((r) => r.data),
    onSuccess: (data, { contentType }) => {
      if (data.blocked) {
        askConfirm(
          `This would change ${data.changed} of ${data.checked} ${contentType === 'movie' ? 'movies' : 'series'} -- `
          + `above the normal threshold (${data.threshold}). Proceed anyway?`,
          () => applyRules.mutate({ contentType, force: true })
        )
        return
      }
      setApplyRulesResult(`${contentType}: checked ${data.checked}, changed ${data.changed}.`)
      qc.invalidateQueries({ queryKey: [contentType === 'movie' ? 'vod-movies' : 'vod-series'] })
    },
  })

  // ── Providers ──
  const providersQuery = useQuery<Provider[]>({
    queryKey: ['vod-providers'],
    queryFn:  () => api.get('/vod/providers/').then((r) => r.data),
  })
  type LibraryBackend = 'local' | 'smb' | 'sftp' | 's3' | 'gdrive' | 'dropbox' | 'box'
  const REMOTE_BACKENDS: LibraryBackend[] = ['smb', 'sftp', 's3', 'gdrive', 'dropbox', 'box']
  const [providerForm, setProviderForm] = useState({
    name: '', base_url: '', username: '', password: '', max_streams: '0', priority: '0',
    provider_type: 'xc' as 'xc' | 'plex' | 'emby' | 'jellyfin' | 'library',
    library_backend: 'local' as LibraryBackend,
    start_inactive: true,
  })
  const [libraryRemote, setLibraryRemote] = useState({
    host: '', port: '', share: '', domain: '', path: '',
    bucket: '', region: '', endpoint: '', s3_provider: '',
    token: '', client_id: '',
  })
  const isRemoteLibrary = providerForm.provider_type === 'library' && REMOTE_BACKENDS.includes(providerForm.library_backend)
  const isOAuthLibrary = providerForm.provider_type === 'library' && ['gdrive', 'dropbox', 'box'].includes(providerForm.library_backend)
  const addProvider = useMutation({
    mutationFn: () => api.post('/vod/providers/', {
      name: providerForm.name,
      base_url: providerForm.base_url,
      username: providerForm.provider_type === 'xc' || (isRemoteLibrary && !isOAuthLibrary) ? providerForm.username : '',
      password: providerForm.password,
      max_streams: Number(providerForm.max_streams) || 0,
      priority: Number(providerForm.priority) || 0, provider_type: providerForm.provider_type,
      is_active: !providerForm.start_inactive,
      library_backend: providerForm.provider_type === 'library' ? providerForm.library_backend : 'local',
      library_remote_config: isRemoteLibrary ? {
        host: libraryRemote.host || undefined, port: libraryRemote.port ? Number(libraryRemote.port) : undefined,
        share: libraryRemote.share || undefined, domain: libraryRemote.domain || undefined, path: libraryRemote.path || undefined,
        bucket: libraryRemote.bucket || undefined, region: libraryRemote.region || undefined,
        endpoint: libraryRemote.endpoint || undefined, s3_provider: libraryRemote.s3_provider || undefined,
        token: libraryRemote.token || undefined, client_id: libraryRemote.client_id || undefined,
      } : {},
    }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-providers'] })
      setProviderForm({ name: '', base_url: '', username: '', password: '', max_streams: '0', priority: '0', provider_type: 'xc', library_backend: 'local', start_inactive: true })
      setLibraryRemote({ host: '', port: '', share: '', domain: '', path: '', bucket: '', region: '', endpoint: '', s3_provider: '', token: '', client_id: '' })
    },
  })
  const syncProvider = useMutation({
    mutationFn: (id: number) => api.post(`/vod/providers/${id}/sync/`),
    onSuccess:  () => qc.invalidateQueries({ queryKey: ['vod-providers'] }),
  })
  const setProviderPriority = useMutation({
    mutationFn: ({ id, priority }: { id: number; priority: number }) =>
      api.post(`/vod/providers/${id}/priority/`, null, { params: { priority } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-providers'] }),
  })
  const setProviderName = useMutation({
    mutationFn: ({ id, name }: { id: number; name: string }) =>
      api.post(`/vod/providers/${id}/name/`, null, { params: { name } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-providers'] }),
  })
  const setProviderBaseUrl = useMutation({
    mutationFn: ({ id, base_url }: { id: number; base_url: string }) =>
      api.post(`/vod/providers/${id}/base-url/`, null, { params: { base_url } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-providers'] }),
  })
  const setProviderMaxStreams = useMutation({
    mutationFn: ({ id, max_streams }: { id: number; max_streams: number }) =>
      api.post(`/vod/providers/${id}/max-streams/`, null, { params: { max_streams } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-providers'] }),
  })
  const setProviderUserAgent = useMutation({
    mutationFn: ({ id, custom_user_agent }: { id: number; custom_user_agent: string }) =>
      api.post(`/vod/providers/${id}/user-agent/`, null, { params: { custom_user_agent } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-providers'] }),
  })
  const setProviderSharedLimit = useMutation({
    mutationFn: ({ id, shared_connection_limit }: { id: number; shared_connection_limit: number }) =>
      api.post(`/vod/providers/${id}/shared-limit/`, null, { params: { shared_connection_limit } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-providers'] }),
  })
  const setProviderAutoCreateCategories = useMutation({
    mutationFn: ({ id, enabled }: { id: number; enabled: boolean }) =>
      api.post(`/vod/providers/${id}/auto-create-categories/`, null, { params: { enabled } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-providers'] }),
  })
  const setProviderArchiveNewCategories = useMutation({
    mutationFn: ({ id, enabled }: { id: number; enabled: boolean }) =>
      api.post(`/vod/providers/${id}/archive-new-categories/`, null, { params: { enabled } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-providers'] }),
  })
  const [excludeCategoriesProviderId, setExcludeCategoriesProviderId] = useState<number | null>(null)
  const [excludeCategoriesDraft, setExcludeCategoriesDraft] = useState<Set<string>>(new Set())
  const [excludeUncategorizedDraft, setExcludeUncategorizedDraft] = useState(false)
  const [excludeCategoriesSearch, setExcludeCategoriesSearch] = useState('')
  const [excludeCategoriesShowFilter, setExcludeCategoriesShowFilter] = useState<'all' | 'selected' | 'unselected'>('all')
  const [excludeCategoriesLastClickedIndex, setExcludeCategoriesLastClickedIndex] = useState<number | null>(null)
  const [excludeCategoriesError, setExcludeCategoriesError] = useState<string | null>(null)
  const [excludeCategoriesPreview, setExcludeCategoriesPreview] = useState<ExcludedCategoryPurgePreview | null>(null)
  const [excludeCategoriesPreviewSaved, setExcludeCategoriesPreviewSaved] = useState(false)
  const providerAvailableCategoriesQuery = useQuery<{ categories: string[] }>({
    queryKey: ['vod-provider-available-categories', excludeCategoriesProviderId],
    queryFn:  () => api.get(`/vod/providers/${excludeCategoriesProviderId}/available-categories/`).then((r) => r.data),
    enabled:  excludeCategoriesProviderId != null,
    // Real bug found live 2026-09-17: this hits the provider's own API
    // fresh every time (get_vod_categories/get_series_categories, not a
    // cached snapshot -- see the backend route's docstring). React Query's
    // default refetchOnWindowFocus:true meant switching windows (e.g. to
    // take a screenshot) while the picker was open silently refetched live
    // from the provider mid-session -- if that provider's own category
    // list had shifted even slightly, the sorted list reordered/added/
    // removed entries under the user, making checked boxes appear to
    // randomly flip position while scrolling even though their actual
    // saved selection never changed. Worse, saving while looking at a
    // stale mid-refetch snapshot could silently save a wrong exclusion
    // list. Deliberately NOT also setting staleTime:Infinity -- this still
    // refetches fresh every time the picker is opened (enabled flips
    // false->true, default staleTime:0 means that's still "stale"), just
    // never again while it stays open and mounted.
    refetchOnWindowFocus: false,
  })
  const setProviderImportExcludeCategories = useMutation({
    mutationFn: ({ id, category_names, exclude_uncategorized }: { id: number; category_names: string[]; exclude_uncategorized: boolean }) =>
      api.post(`/vod/providers/${id}/import-exclude-categories/`, { category_names, exclude_uncategorized }),
    onSuccess: async () => {
      // Awaited, not fire-and-forget -- closing the dialog before this
      // resolves let a reopen race the refetch and show stale (pre-save)
      // categories, which looked exactly like "my selection didn't stick".
      await qc.invalidateQueries({ queryKey: ['vod-providers'] })
      setExcludeCategoriesError(null)
      setExcludeCategoriesPreviewSaved(true)
    },
    onError: (e: any) => setExcludeCategoriesError(e?.response?.data?.detail ?? e.message ?? 'Save failed.'),
  })
  const previewProviderCategoryExclusions = useMutation({
    mutationFn: ({ id, category_names, exclude_uncategorized }: { id: number; category_names: string[]; exclude_uncategorized: boolean }) =>
      api.post(
        `/vod/providers/${id}/purge-excluded-content/`,
        { category_names, exclude_uncategorized },
        { params: { dry_run: true } },
      ),
    onSuccess: (response) => {
      setExcludeCategoriesPreview(response.data)
      setExcludeCategoriesPreviewSaved(false)
      setExcludeCategoriesError(null)
    },
    onError: (e: any) => setExcludeCategoriesError(e?.response?.data?.detail ?? e.message ?? 'Preview failed.'),
  })
  const applyExcludedCategoryPurge = useMutation({
    mutationFn: (id: number) =>
      api.post(`/vod/providers/${id}/purge-excluded-content/`, null, { params: { dry_run: false } }),
    onSuccess: async (response) => {
      const result = response.data as ExcludedCategoryPurgePreview
      notify(`Removed ${result.movie_sources_removed} movie and ${result.series_sources_removed} series source(s) from saved exclusions.`)
      await qc.invalidateQueries({ queryKey: ['vod-providers'] })
      setExcludeCategoriesPreview(null)
      setExcludeCategoriesProviderId(null)
    },
    onError: (e: any) => setExcludeCategoriesError(e?.response?.data?.detail ?? e.message ?? 'Cleanup failed.'),
  })
  // ── DVR recording profiles (Phase 2) ──
  const [recordingProfilesProviderId, setRecordingProfilesProviderId] = useState<number | null>(null)
  const dvrProviders = providersQuery.data?.filter((p) => p.provider_type === 'dispatcharr_dvr') ?? []
  // Auto-select the first DVR provider once the list loads, so the DVR tab
  // has something showing without requiring a click first -- most setups
  // only have one anyway. Only fires while nothing is selected yet or the
  // previously-selected provider disappeared (e.g. deleted), never
  // overriding a deliberate switch to a different DVR provider.
  useEffect(() => {
    if (dvrProviders.length && !dvrProviders.some((p) => p.id === recordingProfilesProviderId)) {
      setRecordingProfilesProviderId(dvrProviders[0].id)
    }
  }, [dvrProviders.map((p) => p.id).join(',')])
  const dvrUpcomingQuery = useQuery<DvrUpcomingRecording[]>({
    queryKey: ['vod-dvr-upcoming', recordingProfilesProviderId],
    queryFn:  () => api.get('/vod/dvr-upcoming/', { params: { provider_id: recordingProfilesProviderId } }).then((r) => r.data),
    enabled:  recordingProfilesProviderId != null,
  })
  const recordingProfilesQuery = useQuery<RecordingProfile[]>({
    queryKey: ['vod-dvr-recording-profiles', recordingProfilesProviderId],
    queryFn:  () => api.get('/vod/dvr-recording-profiles/', { params: { provider_id: recordingProfilesProviderId } }).then((r) => r.data),
    enabled:  recordingProfilesProviderId != null,
  })
  const blankRecordingProfileForm = {
    label: '', title: '', tvg_id: '', channel_id: '', channel_label: '',
    mode: 'all' as 'all' | 'new',
    target_movie_category_id: '', target_series_category_id: '', dispatcharr_user_id: '',
    backfill_mode: '' as '' | 'pointer' | 'download',
  }
  const dispatcharrUsersQuery = useQuery<DispatcharrUser[]>({
    queryKey: ['vod-dispatcharr-users', recordingProfilesProviderId],
    queryFn:  () => api.get('/vod/dispatcharr-users/', { params: { provider_id: recordingProfilesProviderId } }).then((r) => r.data),
    enabled:  recordingProfilesProviderId != null,
  })
  const channelProfilesQuery = useQuery<DispatcharrChannelProfile[]>({
    queryKey: ['vod-dvr-channel-profiles', recordingProfilesProviderId],
    queryFn:  () => api.get('/vod/channel-profiles/', { params: { provider_id: recordingProfilesProviderId } }).then((r) => r.data),
    enabled:  recordingProfilesProviderId != null,
  })
  const dvrUserLimitsQuery = useQuery<DvrUserLimit[]>({
    queryKey: ['vod-dvr-user-limits', recordingProfilesProviderId],
    queryFn:  () => api.get('/vod/dvr-user-limits/', { params: { provider_id: recordingProfilesProviderId } }).then((r) => r.data),
    enabled:  recordingProfilesProviderId != null,
  })
  const [dvrLimitForm, setDvrLimitForm] = useState({
    dispatcharr_user_id: '', stream_reserve: '0', disk_quota_gb: '',
    retention_max_age_days: '', retention_max_episodes_per_show: '',
    default_movie_category_id: '', default_series_category_id: '',
    quota_policy: 'hard_fail' as 'hard_fail' | 'delete_oldest',
  })
  const [dvrLimitError, setDvrLimitError] = useState<string | null>(null)
  // Lets the DVR Users screen create a new category inline (typed via a
  // quick prompt(), same pattern this file already uses for password resets
  // and delete confirms) instead of forcing a trip to Manage Categories and
  // back -- the picker's only other option before this was "pick from what
  // already exists".
  const quickCreateCategory = useMutation({
    mutationFn: (v: { name: string; content_type: 'movie' | 'series' }) =>
      api.post('/vod/categories/', { name: v.name, content_type: v.content_type, is_smart: false, rule_json: null }).then((r) => r.data.id as number),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-categories'] }),
  })
  const promptNewCategory = async (contentType: 'movie' | 'series', suggestedName?: string): Promise<number | null> => {
    // Pre-filled suggestion nudges the admin toward a per-person naming
    // convention (e.g. "Steven DVR Movies") -- real requirement from the
    // user, 2026-07-29: DVR categories stay in the same shared categories
    // table as general VOD curation (no separate concept), so an
    // unmistakable name is what keeps a person's DVR category from being
    // confused with -- or accidentally reused as -- a general pool category,
    // which the user specifically flagged as a disk-quota-tracking risk.
    const name = prompt(`New ${contentType === 'movie' ? 'movie' : 'TV'} category name:`, suggestedName ?? '')
    if (!name || !name.trim()) return null
    try {
      return await quickCreateCategory.mutateAsync({ name: name.trim(), content_type: contentType })
    } catch (e: any) {
      notify(e?.response?.data?.detail ?? 'Failed to create category.')
      return null
    }
  }
  const addDvrUserLimit = useMutation({
    mutationFn: () => {
      const user = dispatcharrUsersQuery.data?.find((u) => u.id === Number(dvrLimitForm.dispatcharr_user_id))
      return api.post('/vod/dvr-user-limits/', {
        provider_id: recordingProfilesProviderId,
        dispatcharr_user_id: Number(dvrLimitForm.dispatcharr_user_id),
        dispatcharr_username: user?.username ?? `user ${dvrLimitForm.dispatcharr_user_id}`,
        stream_reserve: Number(dvrLimitForm.stream_reserve) || 0,
        disk_quota_bytes: dvrLimitForm.disk_quota_gb ? Math.round(Number(dvrLimitForm.disk_quota_gb) * 1024 ** 3) : null,
        retention_max_age_days: dvrLimitForm.retention_max_age_days ? Number(dvrLimitForm.retention_max_age_days) : null,
        retention_max_episodes_per_show: dvrLimitForm.retention_max_episodes_per_show ? Number(dvrLimitForm.retention_max_episodes_per_show) : null,
        default_movie_category_id: dvrLimitForm.default_movie_category_id ? Number(dvrLimitForm.default_movie_category_id) : null,
        default_series_category_id: dvrLimitForm.default_series_category_id ? Number(dvrLimitForm.default_series_category_id) : null,
        quota_policy: dvrLimitForm.quota_policy,
      })
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-dvr-user-limits', recordingProfilesProviderId] })
      setDvrLimitForm({
        dispatcharr_user_id: '', stream_reserve: '0', disk_quota_gb: '', retention_max_age_days: '', retention_max_episodes_per_show: '',
        default_movie_category_id: '', default_series_category_id: '', quota_policy: 'hard_fail',
      })
      setDvrLimitError(null)
    },
    onError: (e: any) => setDvrLimitError(e?.response?.data?.detail ?? e.message ?? 'Save failed.'),
  })
  const deleteDvrUserLimit = useMutation({
    mutationFn: (id: number) => api.delete(`/vod/dvr-user-limits/${id}/`),
    onSuccess:  () => qc.invalidateQueries({ queryKey: ['vod-dvr-user-limits', recordingProfilesProviderId] }),
  })
  const updateDvrUserLimit = useMutation({
    mutationFn: (v: { id: number; stream_reserve: number; disk_quota_bytes: number | null; retention_max_age_days: number | null; retention_max_episodes_per_show: number | null; default_movie_category_id: number | null; default_series_category_id: number | null; quota_policy?: string }) =>
      api.post(`/vod/dvr-user-limits/${v.id}/`, {
        stream_reserve: v.stream_reserve, disk_quota_bytes: v.disk_quota_bytes,
        retention_max_age_days: v.retention_max_age_days, retention_max_episodes_per_show: v.retention_max_episodes_per_show,
        default_movie_category_id: v.default_movie_category_id, default_series_category_id: v.default_series_category_id,
        quota_policy: v.quota_policy,
      }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-dvr-user-limits', recordingProfilesProviderId] }),
  })
  // Portal Access -- provisioning for the separate end-user DVR portal login
  // (backend/portal_routes.py, backend/portal_auth.py). Deliberately not the
  // same account/credentials as Dispatcharr or the admin login -- see
  // backend/vod_db.py's portal_accounts table comment.
  const portalAccountsQuery = useQuery<PortalAccount[]>({
    queryKey: ['vod-portal-accounts', recordingProfilesProviderId],
    queryFn:  () => api.get('/vod/portal-accounts/', { params: { provider_id: recordingProfilesProviderId } }).then((r) => r.data),
    enabled:  recordingProfilesProviderId != null,
  })
  const [portalAccountForm, setPortalAccountForm] = useState({ dispatcharr_user_id: '', username: '', password: '', email: '' })
  const [portalAccountError, setPortalAccountError] = useState<string | null>(null)
  const createPortalAccount = useMutation({
    mutationFn: () => api.post('/vod/portal-accounts/', {
      provider_id: recordingProfilesProviderId,
      dispatcharr_user_id: Number(portalAccountForm.dispatcharr_user_id),
      username: portalAccountForm.username,
      password: portalAccountForm.password,
      email: portalAccountForm.email || null,
    }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-portal-accounts', recordingProfilesProviderId] })
      setPortalAccountForm({ dispatcharr_user_id: '', username: '', password: '', email: '' })
      setPortalAccountError(null)
    },
    onError: (e: any) => setPortalAccountError(e?.response?.data?.detail ?? e.message ?? 'Save failed.'),
  })
  const resetPortalAccountPassword = useMutation({
    mutationFn: (v: { id: number; password: string }) => api.post(`/vod/portal-accounts/${v.id}/reset-password/`, { password: v.password }),
  })
  const resetPortalAccountMfa = useMutation({
    mutationFn: (id: number) => api.post(`/vod/portal-accounts/${id}/reset-mfa/`),
    onSuccess:  () => qc.invalidateQueries({ queryKey: ['vod-portal-accounts', recordingProfilesProviderId] }),
  })
  const updatePortalAccountEmail = useMutation({
    mutationFn: (v: { id: number; email: string | null }) => api.post(`/vod/portal-accounts/${v.id}/email/`, { email: v.email }),
    onSuccess:  () => qc.invalidateQueries({ queryKey: ['vod-portal-accounts', recordingProfilesProviderId] }),
  })
  const deletePortalAccount = useMutation({
    mutationFn: (id: number) => api.delete(`/vod/portal-accounts/${id}/`),
    onSuccess:  () => qc.invalidateQueries({ queryKey: ['vod-portal-accounts', recordingProfilesProviderId] }),
  })
  // Retention: dry-run scan, then an explicit separate confirm step -- see
  // vod_db.find_retention_candidates/apply_retention_deletions' docstrings
  // for why this is two calls, not one (matches the Orphan Checker's own
  // scan-then-delete pattern already established in this app).
  const [retentionReviewLimitId, setRetentionReviewLimitId] = useState<number | null>(null)
  const retentionCandidatesQuery = useQuery<{ movies: RetentionCandidateMovie[]; episodes: RetentionCandidateEpisode[] }>({
    queryKey: ['vod-dvr-retention-candidates', retentionReviewLimitId],
    queryFn: () => api.get(`/vod/dvr-user-limits/${retentionReviewLimitId}/retention-candidates/`).then((r) => r.data),
    enabled: retentionReviewLimitId != null,
  })
  const applyRetention = useMutation({
    mutationFn: () => api.post(`/vod/dvr-user-limits/${retentionReviewLimitId}/apply-retention/`, {
      movies: retentionCandidatesQuery.data?.movies ?? [],
      episodes: retentionCandidatesQuery.data?.episodes ?? [],
    }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-dvr-user-usage'] })
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
      qc.invalidateQueries({ queryKey: ['vod-series'] })
      setRetentionReviewLimitId(null)
    },
  })
  // DVR Library -- browse/delete this provider's own recorded media.
  // /vod/movies/ and /vod/series/ already support provider_id filtering
  // server-side (confirmed while scoping this), so no new backend was
  // needed -- just consuming what's already there. "Delete" removes this
  // provider's own source (DELETE .../sources/{id}/, the same operation
  // retention's apply step already uses), not a blanket row delete -- a
  // movie/episode also sourced elsewhere stays, just no longer via DVR.
  const [dvrLibraryTab, setDvrLibraryTab] = useState<'movies' | 'series'>('movies')
  const dvrLibraryMoviesQuery = useQuery<{ items: Movie[]; total: number }>({
    queryKey: ['vod-dvr-library-movies', recordingProfilesProviderId],
    queryFn: () => api.get('/vod/movies/', { params: { provider_id: recordingProfilesProviderId, limit: 200, archived: false } }).then((r) => r.data),
    enabled: recordingProfilesProviderId != null && dvrSubTab === 'library',
  })
  const dvrLibrarySeriesQuery = useQuery<{ items: Series[]; total: number }>({
    queryKey: ['vod-dvr-library-series', recordingProfilesProviderId],
    queryFn: () => api.get('/vod/series/', { params: { provider_id: recordingProfilesProviderId, limit: 200, archived: false } }).then((r) => r.data),
    enabled: recordingProfilesProviderId != null && dvrSubTab === 'library',
  })
  const deleteDvrMovieSource = useMutation({
    mutationFn: (v: { movieId: number; sourceId: number }) => api.delete(`/vod/movies/${v.movieId}/sources/${v.sourceId}/`),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-dvr-library-movies', recordingProfilesProviderId] })
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
      qc.invalidateQueries({ queryKey: ['vod-providers'] })
    },
  })
  const deleteDvrEpisodeSource = useMutation({
    mutationFn: (v: { episodeId: number; sourceId: number }) => api.delete(`/vod/episodes/${v.episodeId}/sources/${v.sourceId}/`),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-dvr-library-series', recordingProfilesProviderId] })
      qc.invalidateQueries({ queryKey: ['vod-series'] })
      qc.invalidateQueries({ queryKey: ['vod-providers'] })
    },
  })
  // Metrics -- real numbers only, nothing simulated. Watch activity comes
  // from the watch_sessions history built by main.py's background poller
  // (see dispatcharr_dvr_importer.poll_watch_sessions) -- genuinely
  // per-person now, not the unattributed fallback originally planned,
  // since Dispatcharr's own /proxy/stats/ turned out to carry a real
  // user_id after all. Rule health is deliberately on-demand (a "Check"
  // button), not automatic -- reuses the same channel-scoped EPG search
  // the picker already uses, so it costs nothing new server-side and never
  // runs without being asked for.
  const watchSessionsQuery = useQuery<WatchSession[]>({
    queryKey: ['vod-watch-sessions'],
    queryFn: () => api.get('/vod/watch-sessions/').then((r) => r.data),
    enabled: dvrSubTab === 'metrics',
  })
  const unresolvedMissingEpisodesQuery = useQuery<UnresolvedMissingEpisode[]>({
    queryKey: ['vod-dvr-unresolved-missing-episodes'],
    queryFn: () => api.get('/vod/dvr-unresolved-missing-episodes/').then((r) => r.data),
    enabled: dvrSubTab === 'metrics',
  })
  const dvrRecordingFailuresQuery = useQuery<DvrRecordingFailure[]>({
    queryKey: ['vod-dvr-recording-failures', recordingProfilesProviderId],
    queryFn: () => api.get('/vod/dvr-recording-failures/', { params: { provider_id: recordingProfilesProviderId } }).then((r) => r.data),
    enabled: dvrSubTab === 'metrics' && recordingProfilesProviderId != null,
  })
  const [ruleHealth, setRuleHealth] = useState<Record<number, { matches: number; checking: boolean }>>({})
  const checkRuleHealth = async (rp: RecordingProfile) => {
    if (!rp.channel_id) return
    setRuleHealth((prev) => ({ ...prev, [rp.id]: { matches: prev[rp.id]?.matches ?? 0, checking: true } }))
    try {
      const res = await api.get<EpgSearchProgram[]>('/vod/epg-search/', { params: { provider_id: recordingProfilesProviderId, title: rp.title, channel_id: rp.channel_id } })
      setRuleHealth((prev) => ({ ...prev, [rp.id]: { matches: res.data.length, checking: false } }))
    } catch {
      setRuleHealth((prev) => ({ ...prev, [rp.id]: { matches: -1, checking: false } }))
    }
  }
  const dvrUserUsageQuery = useQuery<Record<number, { actual_bytes: number; virtual_bytes: number; total_bytes: number }>>({
    queryKey: ['vod-dvr-user-usage', recordingProfilesProviderId, dvrUserLimitsQuery.data?.map((l) => l.id).join(',')],
    queryFn: async () => {
      const entries = await Promise.all(
        (dvrUserLimitsQuery.data ?? []).map((lim) =>
          api.get(`/vod/dvr-user-limits/${lim.id}/usage/`).then((r) => [lim.id, {
            actual_bytes: r.data.actual_bytes, virtual_bytes: r.data.virtual_bytes, total_bytes: r.data.total_bytes,
          }] as const)
        )
      )
      return Object.fromEntries(entries)
    },
    enabled: !!dvrUserLimitsQuery.data?.length,
  })
  const [recordingProfileForm, setRecordingProfileForm] = useState(blankRecordingProfileForm)
  const [recordingProfileError, setRecordingProfileError] = useState<string | null>(null)
  const [recordingProfileResult, setRecordingProfileResult] = useState<{ scheduled_now: number; total_matches: number; skipped_conflicts: number; backfilled_now: number } | null>(null)
  const [epgSearchTitle, setEpgSearchTitle] = useState('')
  const epgSearch = useMutation({
    mutationFn: () => api.get<EpgSearchProgram[]>('/vod/epg-search/', {
      params: { provider_id: recordingProfilesProviderId, title: epgSearchTitle.trim() },
    }).then((r) => r.data),
    onError: (e: any) => setRecordingProfileError(e?.response?.data?.detail ?? e.message ?? 'Search failed.'),
  })
  const addRecordingProfile = useMutation({
    mutationFn: () => api.post('/vod/dvr-recording-profiles/', {
      provider_id: recordingProfilesProviderId,
      label: recordingProfileForm.label.trim() || recordingProfileForm.title,
      title: recordingProfileForm.title,
      tvg_id: recordingProfileForm.tvg_id || null,
      mode: recordingProfileForm.mode,
      channel_id: recordingProfileForm.channel_id ? Number(recordingProfileForm.channel_id) : null,
      target_movie_category_id: recordingProfileForm.target_movie_category_id ? Number(recordingProfileForm.target_movie_category_id) : null,
      target_series_category_id: recordingProfileForm.target_series_category_id ? Number(recordingProfileForm.target_series_category_id) : null,
      dispatcharr_user_id: recordingProfileForm.dispatcharr_user_id ? Number(recordingProfileForm.dispatcharr_user_id) : null,
      backfill_mode: recordingProfileForm.backfill_mode || null,
    }).then((r) => r.data),
    onSuccess: (data) => {
      qc.invalidateQueries({ queryKey: ['vod-dvr-recording-profiles', recordingProfilesProviderId] })
      qc.invalidateQueries({ queryKey: ['vod-dvr-upcoming', recordingProfilesProviderId] })
      setRecordingProfileForm(blankRecordingProfileForm)
      setEpgSearchTitle('')
      epgSearch.reset()
      setRecordingProfileError(null)
      setRecordingProfileResult({ scheduled_now: data.scheduled_now ?? 0, total_matches: data.total_matches ?? 0, skipped_conflicts: data.skipped_conflicts ?? 0, backfilled_now: data.backfilled_now ?? 0 })
    },
    onError: (e: any) => { setRecordingProfileError(e?.response?.data?.detail ?? e.message ?? 'Save failed.'); setRecordingProfileResult(null) },
  })
  // Real Dispatcharr Channel Profiles, cross-referenced against the selected
  // person's own membership -- a person doesn't always have the full channel
  // lineup (confirmed live: a real profile with 2395 total memberships but
  // only 81 enabled), so the EPG picker below marks channels outside their
  // lineup rather than hiding them (an admin may deliberately want to record
  // something outside a person's normal channels).
  const selectedDispatcharrUser = dispatcharrUsersQuery.data?.find((u) => String(u.id) === recordingProfileForm.dispatcharr_user_id)
  const visibleChannelIds = selectedDispatcharrUser
    ? new Set(
        (channelProfilesQuery.data ?? [])
          .filter((cp) => selectedDispatcharrUser.channel_profiles?.includes(cp.id))
          .flatMap((cp) => cp.channels),
      )
    : null
  const epgChannelGroups = (() => {
    const byChannel = new Map<number, { channel: EpgSearchProgram['channels'][number]; programs: EpgSearchProgram[] }>()
    for (const program of epgSearch.data ?? []) {
      for (const ch of program.channels ?? []) {
        if (!byChannel.has(ch.id)) byChannel.set(ch.id, { channel: ch, programs: [] })
        byChannel.get(ch.id)!.programs.push(program)
      }
    }
    return [...byChannel.values()].sort((a, b) => (a.channel.channel_number ?? 0) - (b.channel.channel_number ?? 0))
  })()
  const pickEpgChannel = (channel: EpgSearchProgram['channels'][number], programs: EpgSearchProgram[]) => {
    const first = programs[0]
    setRecordingProfileForm({
      ...recordingProfileForm,
      title: first.title,
      tvg_id: first.tvg_id,
      channel_id: String(channel.id),
      channel_label: `${channel.channel_number ?? '?'} · ${channel.name}`,
    })
    setEpgSearchTitle('')
    epgSearch.reset()
  }
  // Day-grouped agenda for the DVR tab's Upcoming Recordings section --
  // chosen over a full calendar-grid widget: answers "what's coming up and
  // when" without month navigation or click-to-expand cells, and needs no
  // new charting/calendar library.
  const upcomingByDay = (() => {
    const groups = new Map<string, DvrUpcomingRecording[]>()
    const sorted = [...(dvrUpcomingQuery.data ?? [])].sort((a, b) => a.start_time.localeCompare(b.start_time))
    for (const r of sorted) {
      const day = new Date(r.start_time).toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' })
      if (!groups.has(day)) groups.set(day, [])
      groups.get(day)!.push(r)
    }
    return [...groups.entries()]
  })()
  const deleteRecordingProfile = useMutation({
    mutationFn: (id: number) => api.delete(`/vod/dvr-recording-profiles/${id}/`),
    onSuccess:  () => {
      qc.invalidateQueries({ queryKey: ['vod-dvr-recording-profiles', recordingProfilesProviderId] })
      qc.invalidateQueries({ queryKey: ['vod-dvr-upcoming', recordingProfilesProviderId] })
    },
  })
  const setRecordingProfileMonitored = useMutation({
    mutationFn: (v: { id: number; monitored: boolean }) => api.post(`/vod/dvr-recording-profiles/${v.id}/monitored/`, null, { params: { monitored: v.monitored } }),
    onSuccess:  () => qc.invalidateQueries({ queryKey: ['vod-dvr-recording-profiles', recordingProfilesProviderId] }),
  })
  const [expandedLiveAccountsProviderId, setExpandedLiveAccountsProviderId] = useState<number | null>(null)
  const providerLiveAccountsQuery = useQuery<ProviderLiveAccount[]>({
    queryKey: ['vod-provider-live-accounts', expandedLiveAccountsProviderId],
    queryFn:  () => api.get(`/vod/providers/${expandedLiveAccountsProviderId}/live-accounts/`).then((r) => r.data),
    enabled:  expandedLiveAccountsProviderId != null,
  })
  const [newLiveAccountConnId, setNewLiveAccountConnId] = useState('')
  const [newLiveAccountAcctId, setNewLiveAccountAcctId] = useState('')
  const [newLiveAccountProfileId, setNewLiveAccountProfileId] = useState('')
  // Only fetched once both a connection and an account id are entered --
  // lets the admin scope the link to one specific Dispatcharr M3U profile
  // instead of the whole account, for the "one Dispatcharr source actually
  // bundles several separate real upstream logins as profiles" case (see
  // backend/vod_db.py's set_provider_live_account docstring).
  const accountProfilesQuery = useQuery<DispatcharrAccountProfile[]>({
    queryKey: ['dispatcharr-account-profiles', newLiveAccountConnId, newLiveAccountAcctId],
    queryFn:  () => api.get(`/vod/dispatcharr-connections/${newLiveAccountConnId}/accounts/${newLiveAccountAcctId}/profiles/`).then((r) => r.data),
    enabled:  Boolean(newLiveAccountConnId && newLiveAccountAcctId),
  })
  const setProviderLiveAccount = useMutation({
    mutationFn: ({ providerId, connectionId, accountId, profileId }: { providerId: number; connectionId: number; accountId: number; profileId: number | null }) =>
      api.post(`/vod/providers/${providerId}/live-accounts/`, { dispatcharr_connection_id: connectionId, dispatcharr_account_id: accountId, dispatcharr_profile_id: profileId }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-provider-live-accounts'] })
      qc.invalidateQueries({ queryKey: ['vod-providers'] })
      setNewLiveAccountConnId(''); setNewLiveAccountAcctId(''); setNewLiveAccountProfileId('')
    },
  })
  const removeProviderLiveAccount = useMutation({
    mutationFn: (linkId: number) => api.delete(`/vod/providers/live-accounts/${linkId}/`),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-provider-live-accounts'] })
      qc.invalidateQueries({ queryKey: ['vod-providers'] })
    },
  })
  const toggleProviderActive = useMutation({
    mutationFn: ({ id, active }: { id: number; active: boolean }) =>
      api.post(`/vod/providers/${id}/${active ? 'activate' : 'deactivate'}/`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-providers'] }),
  })
  // ── Provider sub-accounts (vod_manager-4dh) -- multiple real logins nested
  // under one provider entry, Dispatcharr M3U-profile parity. No aggregate
  // limit shown/edited anywhere here -- see providers_sub_accounts' CREATE
  // TABLE comment in vod_db.py for why: Dispatcharr itself tracks capacity
  // independently per profile with automatic failover, never a summed total.
  const [expandedSubAccountsProviderId, setExpandedSubAccountsProviderId] = useState<number | null>(null)
  const providerSubAccountsQuery = useQuery<ProviderSubAccount[]>({
    queryKey: ['vod-provider-sub-accounts', expandedSubAccountsProviderId],
    queryFn:  () => api.get(`/vod/providers/${expandedSubAccountsProviderId}/sub-accounts/`).then((r) => r.data),
    enabled:  expandedSubAccountsProviderId != null,
  })
  const [newSubAccountLabel, setNewSubAccountLabel] = useState('')
  const [newSubAccountUsername, setNewSubAccountUsername] = useState('')
  const [newSubAccountPassword, setNewSubAccountPassword] = useState('')
  const [newSubAccountMaxStreams, setNewSubAccountMaxStreams] = useState('')
  const createProviderSubAccount = useMutation({
    mutationFn: ({ providerId, label, username, password, maxStreams }: { providerId: number; label: string; username: string; password: string; maxStreams: number }) =>
      api.post(`/vod/providers/${providerId}/sub-accounts/`, { label, username, password, max_streams: maxStreams }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-provider-sub-accounts'] })
      qc.invalidateQueries({ queryKey: ['vod-providers'] })
      setNewSubAccountLabel(''); setNewSubAccountUsername(''); setNewSubAccountPassword(''); setNewSubAccountMaxStreams('')
    },
  })
  const updateProviderSubAccount = useMutation({
    mutationFn: ({ id, ...body }: { id: number; is_active?: boolean; max_streams?: number }) =>
      api.patch(`/vod/providers/sub-accounts/${id}/`, body),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-provider-sub-accounts'] })
      qc.invalidateQueries({ queryKey: ['vod-providers'] })
    },
  })
  const deleteProviderSubAccount = useMutation({
    mutationFn: (id: number) => api.delete(`/vod/providers/sub-accounts/${id}/`),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-provider-sub-accounts'] })
      qc.invalidateQueries({ queryKey: ['vod-providers'] })
    },
  })
  // vod_manager-q78: consolidate old manually-split provider rows (the
  // pre-4dh workaround) into one provider's sub-accounts.
  const [mergeModalOpen, setMergeModalOpen] = useState(false)
  const [mergePrimaryId, setMergePrimaryId] = useState('')
  const [mergeOtherIds, setMergeOtherIds] = useState<Set<number>>(new Set())
  const [mergeResult, setMergeResult] = useState<any>(null)
  const mergeProviders = useMutation({
    mutationFn: () => api.post(`/vod/providers/${mergePrimaryId}/merge-into-subaccounts/`, { other_provider_ids: Array.from(mergeOtherIds) }),
    onSuccess: (r) => {
      setMergeResult(r.data)
      setMergeOtherIds(new Set())
      qc.invalidateQueries({ queryKey: ['vod-providers'] })
      qc.invalidateQueries({ queryKey: ['vod-provider-sub-accounts'] })
    },
  })
  const deleteProvider = useMutation({
    mutationFn: (id: number) => api.delete(`/vod/providers/${id}/`),
    onSuccess:  () => qc.invalidateQueries({ queryKey: ['vod-providers'] }),
  })
  const [importingId, setImportingId] = useState<number | null>(null)
  const [importResult, setImportResult] = useState<string | null>(null)
  const importCatalog = useMutation({
    // Real bug found live: import is one synchronous backend call (network
    // pull + per-item DB upsert for the whole catalog, no background-job/
    // poll pattern), and a 100K+/50K+ movie/series library can genuinely
    // take longer than a few minutes -- the old 180s cap turned a slow but
    // successful import into a spurious "Import failed" every time on a
    // catalog this size. 30 minutes is generous enough for even a very
    // large library while still eventually giving up on something truly
    // stuck, rather than removing the cap outright.
    // XC catalog imports are now queued server-side and return immediately
    // (see backend/vod_routes.py's _manual_import_worker) so this browser
    // can keep using the app -- live progress appears in the sidebar
    // status widget -- instead of holding this request open for the whole
    // catalog pull. Non-XC imports (Plex/Emby/Jellyfin) still run
    // synchronously and return their final counts directly, same as
    // before, so both response shapes are handled below.
    mutationFn: (id: number) => { setImportingId(id); return api.post(`/vod/providers/${id}/import/`, null, { timeout: 1_800_000 }) },
    onSuccess: (r) => {
      if (r.data.queued) {
        setImportResult(r.data.already_queued
          ? `${r.data.provider ?? 'Provider'} is already queued for import.`
          : `${r.data.provider ?? 'Provider'} import queued${r.data.position > 1 ? ` (position ${r.data.position})` : ''}. You can keep using the app; live progress appears in the sidebar.`)
        qc.invalidateQueries({ queryKey: ['vod-providers'] })
        return
      }
      const archived = (r.data.movies_archived ?? 0) + (r.data.series_archived ?? 0)
      const unarchived = (r.data.movies_unarchived ?? 0) + (r.data.series_unarchived ?? 0)
      const skipped: { name: string; collection_type: string | null }[] = r.data.skipped_libraries ?? []
      setImportResult(
        `Imported: ${r.data.movies_created} new movies (${r.data.movies_matched} already known), ${r.data.series_created} new series (${r.data.series_matched} already known)`
        + (archived || unarchived ? ` — ${archived} archived, ${unarchived} restored by the current exclusion rules.` : '.')
        + (skipped.length
          ? ` Warning: ${skipped.length} librar${skipped.length === 1 ? 'y' : 'ies'} could not be classified as movies/TV and were skipped — `
            + skipped.map(s => `"${s.name}" (type: ${s.collection_type ?? 'none'})`).join(', ')
            + '. Check that library\'s content type in Plex/Emby/Jellyfin.'
          : '')
      )
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
      qc.invalidateQueries({ queryKey: ['vod-series'] })
      qc.invalidateQueries({ queryKey: ['vod-providers'] })
    },
    onError: (e: any) => {
      // A client-side timeout doesn't mean the import actually failed --
      // the backend keeps working even after the browser gives up waiting
      // on the response, so the counts below may already be climbing.
      if (e?.code === 'ECONNABORTED') {
        setImportResult(
          'Import is taking longer than usual and the browser stopped waiting for a response -- it may still be running on the server. '
          + 'Refresh this page in a bit and check this provider\'s movie/series counts before assuming it failed.'
        )
      } else {
        setImportResult(`Import failed: ${e?.response?.data?.detail ?? e.message}`)
      }
      qc.invalidateQueries({ queryKey: ['vod-providers'] })
    },
    onSettled: () => setImportingId(null),
  })

  // ── Categories ──
  const categoriesQuery = useQuery<Category[]>({
    queryKey: ['vod-categories'],
    queryFn:  () => api.get('/vod/categories/').then((r) => r.data),
  })
  // ── TMDB Lists (a list can hold both movies and shows; Dispatcharr keeps those
  // catalogs separate, so each list gets a paired movie + series category) ──
  const TMDB_TOKEN = '%'
  const buildTmdbPairName = (template: string, label: string) =>
    template.includes(TMDB_TOKEN) ? template.split(TMDB_TOKEN).join(label) : `${template} — ${label}`
  const [tmdbListForm, setTmdbListForm] = useState({ list_id: '', name_template: '', movie_label: 'Movies', tv_label: 'TV Shows' })
  const emptyListForm = { list_id: '', name_template: '', movie_label: 'Movies', tv_label: 'TV Shows' }
  const makeAddListMutation = (kind: 'tmdb_list' | 'mdblist', form: typeof emptyListForm, reset: () => void) => ({
    mutationFn: async () => {
      const syncSource = `${kind}:${form.list_id.trim()}`
      await api.post('/vod/categories/', { name: buildTmdbPairName(form.name_template, form.movie_label), content_type: 'movie', is_smart: false, sync_source: syncSource })
      await api.post('/vod/categories/', { name: buildTmdbPairName(form.name_template, form.tv_label), content_type: 'series', is_smart: false, sync_source: syncSource })
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-categories'] })
      reset()
    },
  })
  const addTmdbList = useMutation(makeAddListMutation('tmdb_list', tmdbListForm, () => setTmdbListForm(emptyListForm)))
  const [mdblistForm, setMdblistForm] = useState(emptyListForm)
  const addMdblist = useMutation(makeAddListMutation('mdblist', mdblistForm, () => setMdblistForm(emptyListForm)))
  const deleteCategory = useMutation({
    mutationFn: (id: number) => api.delete(`/vod/categories/${id}/`),
    onSuccess:  () => qc.invalidateQueries({ queryKey: ['vod-categories'] }),
  })
  const setCategorySortOrder = useMutation({
    mutationFn: ({ id, sort_order }: { id: number; sort_order: number }) =>
      api.post(`/vod/categories/${id}/sort-order/`, null, { params: { sort_order } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-categories'] }),
  })
  const renameCategory = useMutation({
    mutationFn: ({ id, name }: { id: number; name: string }) =>
      api.post(`/vod/categories/${id}/name/`, null, { params: { name } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-categories'] }),
  })
  const [categoryActiveError2, setCategoryActiveError2] = useState<string | null>(null)
  const setCategoryActive2 = useMutation({
    mutationFn: ({ id, is_active }: { id: number; is_active: boolean }) =>
      api.post(`/vod/categories/${id}/active/`, null, { params: { is_active } }),
    onSuccess: () => {
      setCategoryActiveError2(null)
      qc.invalidateQueries({ queryKey: ['vod-categories'] })
    },
    onError: (e: any) => setCategoryActiveError2(e?.response?.data?.detail ?? e.message),
  })
  const [categoryScheduleError2, setCategoryScheduleError2] = useState<string | null>(null)
  const setCategorySchedule2 = useMutation({
    mutationFn: ({ id, start_mmdd, end_mmdd }: { id: number; start_mmdd: string | null; end_mmdd: string | null }) =>
      api.post(`/vod/categories/${id}/schedule/`, null, { params: { start_mmdd: start_mmdd ?? undefined, end_mmdd: end_mmdd ?? undefined } }),
    onSuccess: () => {
      setCategoryScheduleError2(null)
      qc.invalidateQueries({ queryKey: ['vod-categories'] })
    },
    onError: (e: any) => setCategoryScheduleError2(e?.response?.data?.detail ?? e.message),
  })
  function promptSchedule2(c: Category) {
    const start = window.prompt(
      `Annual auto-enable date for "${c.name}" (MM-DD, e.g. 10-01 for Oct 1). Leave blank to clear the schedule entirely.`,
      c.schedule_start_mmdd ?? '',
    )
    if (start === null) return
    if (!start.trim()) {
      setCategorySchedule2.mutate({ id: c.id, start_mmdd: null, end_mmdd: null })
      return
    }
    const end = window.prompt(
      `Annual auto-disable date for "${c.name}" (MM-DD, e.g. 11-01 for Nov 1):`,
      c.schedule_end_mmdd ?? '',
    )
    if (end === null) return
    setCategorySchedule2.mutate({ id: c.id, start_mmdd: start.trim(), end_mmdd: end.trim() })
  }
  // ── Stream source priority mode (quality vs. provider, user-selectable) ──
  const streamPriorityModeQuery = useQuery<{ mode: string }>({
    queryKey: ['vod-stream-priority-mode'],
    queryFn:  () => api.get('/vod/stream-priority-mode/').then((r) => r.data),
  })
  const setStreamPriorityMode = useMutation({
    mutationFn: (mode: string) => api.post('/vod/stream-priority-mode/', { mode }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-stream-priority-mode'] }),
  })
  // ── Genre categories (one smart category per TMDB genre) ──
  type GenreCounts = { movie: { genre: string; count: number }[]; series: { genre: string; count: number }[] }
  const [genreCounts, setGenreCounts] = useState<GenreCounts | null>(null)
  const [genrePicked, setGenrePicked] = useState<Set<string>>(new Set())
  const [genreTypes, setGenreTypes] = useState<{ movie: boolean; series: boolean }>({ movie: true, series: true })
  const [genreResult, setGenreResult] = useState<string | null>(null)
  const [genreMinItems, setGenreMinItems] = useState(25)
  const loadGenres = useMutation({
    mutationFn: () => api.get('/vod/categories/genres/', { params: { min_items: genreMinItems } }).then((r) => r.data as GenreCounts),
    onSuccess: (r) => { setGenreCounts(r); setGenrePicked(new Set()); setGenreResult(null) },
    onError: (e: any) => setGenreResult(`Failed: ${e?.response?.data?.detail ?? e.message}`),
  })
  const createGenreCategories = useMutation({
    mutationFn: () => api.post('/vod/categories/from-genres/', {
      genres: Array.from(genrePicked),
      content_types: [genreTypes.movie ? 'movie' : null, genreTypes.series ? 'series' : null].filter(Boolean),
    }).then((r) => r.data as { created: { name: string }[]; skipped: { name: string; content_type: string; reason: string }[] }),
    onSuccess: (r) => {
      setGenreResult(`Created ${r.created.length} categor${r.created.length === 1 ? 'y' : 'ies'}${r.skipped.length ? ` · skipped ${r.skipped.length} (${r.skipped.slice(0, 3).map((x) => `${x.name}: ${x.reason}`).join('; ')}${r.skipped.length > 3 ? '; …' : ''})` : ''}. They fill in over the next minute.`)
      qc.invalidateQueries({ queryKey: ['vod-categories'] })
    },
    onError: (e: any) => setGenreResult(`Failed: ${e?.response?.data?.detail ?? e.message}`),
  })
  // ── Automatic TMDB episode titles ──
  type AutoEpisodeTitles = { mode: string; status: { running: boolean; last_run_at: number | null; last_result: { series_checked: number; series_changed: number; episodes_renamed: number; failed: number } | null } }
  const autoEpisodeTitlesQuery = useQuery<AutoEpisodeTitles>({
    queryKey: ['vod-auto-episode-titles'],
    queryFn:  () => api.get('/vod/auto-episode-titles/').then((r) => r.data),
  })
  const setAutoEpisodeTitles = useMutation({
    mutationFn: (mode: string) => api.post('/vod/auto-episode-titles/', { mode }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-auto-episode-titles'] }),
  })
  const [autoEpisodeTitlesRunMsg, setAutoEpisodeTitlesRunMsg] = useState<string | null>(null)
  const runAutoEpisodeTitles = useMutation({
    mutationFn: () => api.post('/vod/auto-episode-titles/run/').then((r) => r.data as { series_checked: number; series_changed: number; episodes_renamed: number; from_local?: number; failed: number }),
    onSuccess: (r) => {
      setAutoEpisodeTitlesRunMsg(`Checked ${r.series_checked} series · renamed ${r.episodes_renamed} episode(s) in ${r.series_changed}${r.from_local ? ` · ${r.from_local} from local TMDB library` : ''}${r.failed ? ` · ${r.failed} failed` : ''}`)
      qc.invalidateQueries({ queryKey: ['vod-auto-episode-titles'] })
      qc.invalidateQueries({ queryKey: ['vod-series'] })
    },
    onError: (e: any) => setAutoEpisodeTitlesRunMsg(`Failed: ${e?.response?.data?.detail ?? e.message}`),
  })
  // ── XC title display format (GH issue #1) ──
  const xcTitleIncludeYearQuery = useQuery<{ enabled: boolean }>({
    queryKey: ['vod-xc-title-include-year'],
    queryFn:  () => api.get('/vod/xc-title-include-year/').then((r) => r.data),
  })
  const setXcTitleIncludeYear = useMutation({
    mutationFn: (enabled: boolean) => api.post('/vod/xc-title-include-year/', { enabled }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-xc-title-include-year'] }),
  })
  // ── Duplicate Finder: quality-prefix matching (vod_manager-cct) ──
  const dupQualityPrefixMatchingQuery = useQuery<{ enabled: boolean }>({
    queryKey: ['vod-duplicates-quality-prefix-matching'],
    queryFn:  () => api.get('/vod/duplicates/quality-prefix-matching/').then((r) => r.data),
  })
  const setDupQualityPrefixMatching = useMutation({
    mutationFn: (enabled: boolean) => api.post('/vod/duplicates/quality-prefix-matching/', { enabled }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-duplicates-quality-prefix-matching'] }),
  })
  const setCategorySyncSource = useMutation({
    mutationFn: ({ id, sync_source }: { id: number; sync_source: string | null }) =>
      api.post(`/vod/categories/${id}/sync-source/`, null, { params: sync_source ? { sync_source } : {} }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-categories'] }),
  })
  const [tmdbSyncResult, setTmdbSyncResult] = useState<string | null>(null)
  const syncCategoryNow = useMutation({
    mutationFn: (id: number) => api.post(`/vod/categories/${id}/sync-now/`),
    onSuccess: (r) => {
      setTmdbSyncResult(`List had ${r.data.list_total}: ${r.data.found_in_pool} in pool (${r.data.newly_placed} newly placed), ${r.data.not_in_pool} not in pool.`)
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
      qc.invalidateQueries({ queryKey: ['vod-series'] })
    },
    onError: (e: any) => setTmdbSyncResult(`Sync failed: ${e?.response?.data?.detail ?? e.message}`),
  })
  // ── Year review (ambiguous no-year duplicates held out of categories) ──
  const needsReviewQuery = useQuery<NeedsReviewData>({
    queryKey: ['vod-needs-review'],
    queryFn:  () => api.get('/vod/needs-review/').then((r) => r.data),
  })
  // ── Metadata review (broader queue: also covers no-tmdb_id+no-year titles
  // that never triggered the ambiguity detector above) ──
  const metadataReviewQuery = useQuery<NeedsReviewData>({
    queryKey: ['vod-metadata-review'],
    queryFn:  () => api.get('/vod/metadata-review/').then((r) => r.data),
    enabled: activeTab === 'metadata',
  })
  const metadataItems = (metadataContentType === 'movie' ? metadataReviewQuery.data?.movies : metadataReviewQuery.data?.series) ?? []
  const filteredMetadataItems = metadataHideAdult ? metadataItems.filter((item) => !item.is_adult) : metadataItems
  const metadataBulkAi = useBulkAiJob('/vod/needs-review/bulk-resolve/', '/vod/needs-review/bulk-resolve/')
  const metadataUserMerge = useBulkAiJob('/vod/needs-review/bulk-user-merge/', '/vod/needs-review/bulk-user-merge/')
  const archiveMetadata = useMutation({
    mutationFn: (ids: number[]) => api.post('/vod/bulk-archive/', { content_type: metadataContentType, ids, archived: true }),
    onSuccess: () => {
      setMetadataSelected(new Set())
      qc.invalidateQueries({ queryKey: ['vod-metadata-review'] })
      qc.invalidateQueries({ queryKey: metadataContentType === 'movie' ? ['vod-movies'] : ['vod-series'] })
    },
  })
  useEffect(() => {
    if ((metadataBulkAi.job && !metadataBulkAi.job.running) || (metadataUserMerge.job && !metadataUserMerge.job.running)) {
      setMetadataSelected(new Set())
      qc.invalidateQueries({ queryKey: ['vod-metadata-review'] })
      qc.invalidateQueries({ queryKey: ['vod-needs-review'] })
      qc.invalidateQueries({ queryKey: metadataContentType === 'movie' ? ['vod-movies'] : ['vod-series'] })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [metadataBulkAi.job?.running, metadataUserMerge.job?.running])
  // ── Incorrect TMDB IDs (a stored id TMDB itself now confirms is gone,
  // via a 404 -- distinct from Metadata Review above, which is no id at all) ──
  const tmdbFailuresQuery = useQuery<NeedsReviewData>({
    queryKey: ['vod-tmdb-lookup-failures'],
    queryFn:  () => api.get('/vod/tmdb-lookup-failures/').then((r) => r.data),
    enabled: activeTab === 'metadata',
  })
  const tmdbFailuresItems = (tmdbFailuresContentType === 'movie' ? tmdbFailuresQuery.data?.movies : tmdbFailuresQuery.data?.series) ?? []
  const tmdbFailuresBulkAi = useBulkAiJob('/vod/tmdb-lookup-failures/bulk-resolve/', '/vod/tmdb-lookup-failures/bulk-resolve/')
  // ── Suspect TMDB IDs (placeholder like 999999, or one id on many unrelated titles) ──
  type SuspectTmdbGroup = { tmdb_id: string; reason: 'placeholder' | 'many_unrelated_titles'; count: number; sample: { id: number; name: string; year: number | null }[] }
  const suspectTmdbQuery = useQuery<{ movies: SuspectTmdbGroup[]; series: SuspectTmdbGroup[] }>({
    queryKey: ['vod-suspect-tmdb-ids'],
    queryFn:  () => api.get('/vod/suspect-tmdb-ids/').then((r) => r.data),
    enabled: activeTab === 'metadata',
  })
  const clearSuspectTmdb = useMutation({
    mutationFn: (v: { content_type: 'movie' | 'series'; tmdb_ids: string[] }) =>
      api.post('/vod/suspect-tmdb-ids/clear/', v).then((r) => r.data as { cleared: number }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-suspect-tmdb-ids'] })
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
      qc.invalidateQueries({ queryKey: ['vod-series'] })
    },
  })
  useEffect(() => {
    if (tmdbFailuresBulkAi.job && !tmdbFailuresBulkAi.job.running) {
      setTmdbFailuresSelected(new Set())
      qc.invalidateQueries({ queryKey: ['vod-tmdb-lookup-failures'] })
      qc.invalidateQueries({ queryKey: tmdbFailuresContentType === 'movie' ? ['vod-movies'] : ['vod-series'] })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tmdbFailuresBulkAi.job?.running])

  // ── Missing artwork counts (badge only -- the modal paginates its own list) ──
  const missingArtworkCountsQuery = useQuery<{ movies: number; series: number }>({
    queryKey: ['vod-missing-artwork-counts'],
    queryFn: async () => {
      const [movies, series] = await Promise.all([
        api.get('/vod/missing-artwork/', { params: { content_type: 'movie', limit: 1 } }).then((r) => r.data.total),
        api.get('/vod/missing-artwork/', { params: { content_type: 'series', limit: 1 } }).then((r) => r.data.total),
      ])
      return { movies, series }
    },
  })

  // ── Orphan checker (dead rows a provider deletion, or a bug, can leave behind) ──
  const orphansQuery = useQuery<OrphanReport>({
    queryKey: ['vod-orphans'],
    queryFn:  () => api.get('/vod/orphans/').then((r) => r.data),
    enabled:  false,  // scan on demand only -- this walks the whole pool, not something to run on every page load
  })
  const purgeOrphans = useMutation({
    mutationFn: () => api.post('/vod/orphans/purge/').then((r) => r.data as { series_deleted: number; movies_deleted: number; episodes_deleted: number }),
    onSuccess: () => {
      // The scan query is enabled:false, so invalidate alone never refetched and the old
      // count stayed on screen after a purge; refetch it explicitly. 2026-12-08
      orphansQuery.refetch()
      qc.invalidateQueries({ queryKey: ['vod-orphans'] })
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
      qc.invalidateQueries({ queryKey: ['vod-series'] })
      qc.invalidateQueries({ queryKey: ['vod-providers'] })
    },
  })

  // ── Flagged Content queue -- "this isn't actually what its label says,"
  // aggregated across all 5 flaggable granularities (movie/series/episode/
  // movie_source/episode_source). See FlagMismatchControl. ──
  const flaggedContentQuery = useQuery<FlaggedContentItem[]>({
    queryKey: ['vod-flagged-content'],
    queryFn:  () => api.get('/vod/flag-mismatch/queue/').then((r) => r.data.items),
  })
  const resolveFlagged = useMutation({
    mutationFn: (v: { level: string; item_id: number }) => api.post('/vod/flag-mismatch/resolve/', v),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-flagged-content'] })
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
      qc.invalidateQueries({ queryKey: ['vod-series'] })
    },
  })

  // ── Uncategorized checker (real sources, zero category placements --
  // invisible to Dispatcharr no matter how many sources exist) ──
  const uncategorizedQuery = useQuery<UncategorizedReport>({
    queryKey: ['vod-uncategorized'],
    queryFn:  () => api.get('/vod/uncategorized/').then((r) => r.data),
    enabled:  false,  // scan on demand only, same reasoning as Orphan Checker above
  })
  const resweepUncategorized = useMutation({
    mutationFn: () => api.post('/vod/uncategorized/resweep/').then((r) => r.data),
    onSuccess: (data) => {
      qc.setQueryData(['vod-uncategorized'], data)
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
      qc.invalidateQueries({ queryKey: ['vod-series'] })
    },
  })

  // ── Language backfill (sources written, or last classified, before a
  // language-detection fix landed -- movie_sources/episode_sources/
  // series_sources) ──
  const languageBackfillQuery = useQuery<LanguageBackfillReport>({
    queryKey: ['vod-language-backfill'],
    queryFn:  () => api.get('/vod/language-backfill/').then((r) => r.data),
    enabled:  false,  // scan on demand only, same reasoning as Orphan Checker above
  })
  const applyLanguageBackfill = useMutation({
    mutationFn: () => api.post('/vod/language-backfill/apply/').then((r) => r.data),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-language-backfill'] })
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
      qc.invalidateQueries({ queryKey: ['vod-series'] })
    },
  })

  // ── Language split (movies/series auto-merged across languages before
  // the auto-merge language gate existed -- retroactive undo, run after
  // Language Backfill above since it depends on accurate per-source
  // language values) ──
  const movieLanguageSplitQuery = useQuery<LanguageSplitReport>({
    queryKey: ['vod-movie-language-split'],
    queryFn:  () => api.get('/vod/language-split/movies/').then((r) => r.data),
    enabled:  false,
  })
  const applyMovieLanguageSplit = useMutation({
    mutationFn: () => api.post('/vod/language-split/movies/apply/').then((r) => r.data),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-movie-language-split'] })
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
    },
  })
  const seriesLanguageSplitQuery = useQuery<LanguageSplitReport>({
    queryKey: ['vod-series-language-split'],
    queryFn:  () => api.get('/vod/language-split/series/').then((r) => r.data),
    enabled:  false,
  })
  const applySeriesLanguageSplit = useMutation({
    mutationFn: () => api.post('/vod/language-split/series/apply/').then((r) => r.data),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-series-language-split'] })
      qc.invalidateQueries({ queryKey: ['vod-series'] })
    },
  })

  // ── Duplicate finder (punctuation variants + adjacent-year mislabeling) ──
  const [duplicatesContentType, setDuplicatesContentType] = useState<'movie' | 'series'>('movie')
  const [duplicatesHideAdult, setDuplicatesHideAdult] = useState(true)
  const [duplicatesOffset, setDuplicatesOffset] = useState(0)
  const DUPLICATES_PAGE_SIZE = 50
  const duplicatesQuery = useQuery<DuplicateGroup[]>({
    queryKey: ['vod-duplicates', duplicatesContentType],
    queryFn:  () => api.get('/vod/duplicates/', { params: { content_type: duplicatesContentType } }).then((r) => r.data),
    enabled:  false,  // scan on demand only -- this walks the whole pool, not something to run on every page load
  })
  const [duplicatesMergeResult, setDuplicatesMergeResult] = useState<string | null>(null)
  const mergeDuplicateGroup = useMutation({
    mutationFn: (body: { keep_id: number; merge_ids: number[] }) =>
      api.post('/vod/duplicates/merge/', { content_type: duplicatesContentType, ...body }),
    onSuccess: () => {
      setDuplicatesMergeResult(null)
      // duplicatesQuery is enabled:false (on-demand scan only) -- invalidateQueries
      // alone won't refetch a disabled query, so the merged group would keep
      // showing (now stale/wrong) until the next manual Scan without this.
      duplicatesQuery.refetch()
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
      qc.invalidateQueries({ queryKey: ['vod-series'] })
    },
    onError: (e: any) => setDuplicatesMergeResult(`Merge failed: ${e?.response?.data?.detail ?? e.message}`),
  })
  const ignoreDuplicateGroup = useMutation({
    mutationFn: (item_ids: number[]) => api.post('/vod/duplicates/ignore/', { content_type: duplicatesContentType, item_ids }),
    onSuccess: () => duplicatesQuery.refetch(),
  })
  const groupSignature = (items: { id: number }[]) => items.map((i) => i.id).sort((a, b) => a - b).join('-')

  // TMDB-confirmed-match check: a real catalog scan can surface thousands
  // of candidate tmdb_ids (one real GET per id, no bulk endpoint exists),
  // far too slow/rate-limit-risky to check inline -- runs as a polled
  // background job instead (see duplicate_confirm.py). Opt-in, separate
  // from Scan -- not everyone wants to wait minutes for this every time.
  const [duplicatesConfirmJobId, setDuplicatesConfirmJobId] = useState<string | null>(null)
  const startConfirmScan = useMutation({
    mutationFn: () => api.post('/vod/duplicates/confirm-scan/', null, { params: { content_type: duplicatesContentType } }),
    onSuccess: (r) => setDuplicatesConfirmJobId(r.data.job_id),
  })
  const confirmScanQuery = useQuery<{ status: string; checked: number; total: number; confirmed: { keep_id: number; merge_ids: number[]; matched_title: string; tmdb_id: string; exact_title_match: boolean }[]; second_pass: { keep_id: number; merge_ids: number[]; matched_title: string; tmdb_id: string; exact_title_match: boolean }[]; error: string | null }>({
    queryKey: ['vod-duplicates-confirm-scan', duplicatesConfirmJobId],
    queryFn:  () => api.get(`/vod/duplicates/confirm-scan/${duplicatesConfirmJobId}/`).then((r) => r.data),
    enabled:  !!duplicatesConfirmJobId,
    refetchInterval: (query) => (query.state.data?.status === 'running' ? 1200 : false),
  })
  const cancelConfirmScan = useMutation({
    mutationFn: () => api.post(`/vod/duplicates/confirm-scan/${duplicatesConfirmJobId}/cancel/`),
  })
  const duplicatesConfirmed = confirmScanQuery.data?.status === 'done' ? confirmScanQuery.data.confirmed : []
  const duplicateGroupsVisibleToReview = (duplicatesQuery.data ?? []).map((group) => ({
    ...group,
    items: duplicatesHideAdult ? group.items.filter((item) => !item.is_adult) : group.items,
  })).filter((group) => group.items.length >= 2)
  const duplicatesConfirmedVisible = duplicatesHideAdult
    ? duplicatesConfirmed.filter((candidate) => {
      const group = (duplicatesQuery.data ?? []).find((item) => groupSignature(item.items) === groupSignature([{ id: candidate.keep_id }, ...candidate.merge_ids.map((id) => ({ id }))]))
      return !!group && group.items.every((item) => !item.is_adult)
    })
    : duplicatesConfirmed
  const duplicatesConfirmedKeys = new Set(duplicatesConfirmedVisible.map((c) => groupSignature([{ id: c.keep_id }, ...c.merge_ids.map((id) => ({ id }))])))
  // Second pass (GH issue #2): groups where only ONE side of the group
  // carries the shared tmdb_id, but that candidate's own year also matches
  // TMDB's canonical year for it -- "TMDB confirms only this candidate" in
  // the per-item badge below. Less airtight than duplicatesConfirmed (no
  // sibling shares the same id), so kept as its own opt-in bulk action
  // rather than folded into "Merge all confirmed matches".
  const duplicatesSecondPassRaw = confirmScanQuery.data?.status === 'done' ? confirmScanQuery.data.second_pass : []
  const duplicatesSecondPass = duplicatesHideAdult
    ? duplicatesSecondPassRaw.filter((candidate) => {
      const group = (duplicatesQuery.data ?? []).find((item) => groupSignature(item.items) === groupSignature([{ id: candidate.keep_id }, ...candidate.merge_ids.map((id) => ({ id }))]))
      return !!group && group.items.every((item) => !item.is_adult)
    })
    : duplicatesSecondPassRaw
  const duplicatesSecondPassKeys = new Set(duplicatesSecondPass.map((c) => groupSignature([{ id: c.keep_id }, ...c.merge_ids.map((id) => ({ id }))])))
  const duplicatesNeedsReview = duplicateGroupsVisibleToReview.filter(
    (g) => !duplicatesConfirmedKeys.has(groupSignature(g.items)) && !duplicatesSecondPassKeys.has(groupSignature(g.items)),
  )

  // Complementary to "Check TMDB-confirmed matches" above, not a replacement
  // -- that one only ever handles groups whose members already agree on one
  // tmdb_id. This handles the rest: when a group has no tmdb_id at all, the
  // AI judges from genre/plot text whether they're genuinely the same title
  // before merging; a group whose members DO already agree merges
  // immediately, no AI call needed. Scoped to the current page only (same
  // reasoning as duplicatesPageItems above) -- real per-group AI cost, not
  // something to fire unbounded across a whole scan in one click.
  const bulkAiDuplicates = useBulkAiJob('/vod/duplicates/bulk-resolve/', '/vod/duplicates/bulk-resolve/')
  useEffect(() => {
    if (bulkAiDuplicates.job && !bulkAiDuplicates.job.running) {
      duplicatesQuery.refetch()
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
      qc.invalidateQueries({ queryKey: ['vod-series'] })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bulkAiDuplicates.job?.running])

  const [duplicatesConfirmMergeResult, setDuplicatesConfirmMergeResult] = useState<string | null>(null)
  const mergeConfirmedDuplicates = useMutation({
    mutationFn: () => api.post('/vod/duplicates/merge-confirmed/', {
      content_type: duplicatesContentType,
      groups: duplicatesConfirmedVisible.map((c) => ({ keep_id: c.keep_id, merge_ids: c.merge_ids })),
    }),
    onSuccess: (r) => {
      setDuplicatesConfirmMergeResult(`Merged ${r.data.merged_groups} confirmed group${r.data.merged_groups === 1 ? '' : 's'} (${r.data.merged_items} item${r.data.merged_items === 1 ? '' : 's'}).`)
      setDuplicatesConfirmJobId(null)
      duplicatesQuery.refetch()
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
      qc.invalidateQueries({ queryKey: ['vod-series'] })
    },
    onError: (e: any) => setDuplicatesConfirmMergeResult(`Merge failed: ${e?.response?.data?.detail ?? e.message}`),
  })
  const [duplicatesSecondPassMergeResult, setDuplicatesSecondPassMergeResult] = useState<string | null>(null)
  const mergeSecondPassDuplicates = useMutation({
    mutationFn: () => api.post('/vod/duplicates/merge-confirmed/', {
      content_type: duplicatesContentType,
      groups: duplicatesSecondPass.map((c) => ({ keep_id: c.keep_id, merge_ids: c.merge_ids })),
    }),
    onSuccess: (r) => {
      setDuplicatesSecondPassMergeResult(`Merged ${r.data.merged_groups} second-pass group${r.data.merged_groups === 1 ? '' : 's'} (${r.data.merged_items} item${r.data.merged_items === 1 ? '' : 's'}).`)
      setDuplicatesConfirmJobId(null)
      duplicatesQuery.refetch()
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
      qc.invalidateQueries({ queryKey: ['vod-series'] })
    },
    onError: (e: any) => setDuplicatesSecondPassMergeResult(`Merge failed: ${e?.response?.data?.detail ?? e.message}`),
  })

  // Scoped to just the tmdb_ids actually visible on the current results page
  // (post-scan, post-pagination, post-confirmed-filter), not the whole scan
  // -- keeps this to a handful of real TMDB requests instead of one per
  // group in the pool.
  const duplicatesPageItems = duplicatesNeedsReview.slice(duplicatesOffset, duplicatesOffset + DUPLICATES_PAGE_SIZE)
  const duplicatesTmdbIdsKey = [...new Set(
    duplicatesPageItems.flatMap((g) => g.items.map((i) => i.tmdb_id).filter((id): id is string => !!id))
  )].sort().join(',')
  const duplicatesTmdbDetailsQuery = useQuery<Record<string, { year: number | null; title: string | null }>>({
    queryKey: ['vod-duplicates-tmdb-details', duplicatesContentType, duplicatesTmdbIdsKey],
    queryFn:  () => api.get('/vod/duplicates/tmdb-details/', { params: { content_type: duplicatesContentType, tmdb_ids: duplicatesTmdbIdsKey } }).then((r) => r.data),
    enabled:  !!duplicatesTmdbIdsKey,
  })

  // ── Bulk "apply TMDB title" (GH issue #1) ──
  // Catches the whole library up to TMDB's own titles in one action instead
  // of the existing per-item button being the only way. Still only ever
  // touches items with an already-confirmed tmdb_id -- same manual-only,
  // opt-in-per-run philosophy as the single-item version, just looped
  // client-side against the cursor-paginated bulk-apply endpoint so one
  // huge library doesn't have to fit in a single request.
  //
  // A single batch's TMDB round-trip can run long enough to hit a
  // reverse-proxy timeout (504) -- not a TMDB rate-limit (that's 429), just
  // one slow batch. Batch size dropped 100->60 to make that less likely,
  // each batch gets a few retries with backoff before giving up, and
  // afterId is kept in state on failure so a "Resume" action can continue
  // from there instead of restarting the whole scan at id 0.
  const TMDB_BULK_APPLY_BATCH_SIZE = 60
  const TMDB_BULK_APPLY_MAX_RETRIES = 3
  const [tmdbBulkApply, setTmdbBulkApply] = useState<Record<'movie' | 'series', { running: boolean; checked: number; renamed: number; noChange: number; errors: number; errorSamples: string[]; afterId: number; totalInDb?: number; error?: string } | null>>({ movie: null, series: null })
  async function runBulkApplyTmdbTitles(contentType: 'movie' | 'series', resumeFromId: number = 0) {
    setTmdbBulkApply((s) => ({ ...s, [contentType]: { running: true, checked: 0, renamed: 0, noChange: 0, errors: 0, errorSamples: [], afterId: resumeFromId } }))
    let afterId = resumeFromId
    let totalChecked = 0
    let totalRenamed = 0
    let totalNoChange = 0
    let totalErrors = 0
    let errorSamples: string[] = []
    let totalInDb: number | undefined
    try {
      for (;;) {
        let r
        for (let attempt = 0; ; attempt++) {
          try {
            r = await api.post(`/vod/${contentType === 'movie' ? 'movies' : 'series'}/tmdb-title/bulk-apply/`, null, { params: { after_id: afterId, limit: TMDB_BULK_APPLY_BATCH_SIZE } })
            break
          } catch (e) {
            if (attempt >= TMDB_BULK_APPLY_MAX_RETRIES) throw e
            await new Promise((resolve) => setTimeout(resolve, 1000 * 2 ** attempt))
          }
        }
        totalChecked += r.data.checked
        totalRenamed += r.data.renamed
        totalNoChange += r.data.no_change ?? 0
        totalErrors += r.data.errors ?? 0
        if (r.data.error_samples?.length) errorSamples = [...errorSamples, ...r.data.error_samples].slice(0, 10)
        if (r.data.total_in_db != null) totalInDb = r.data.total_in_db
        afterId = r.data.last_id
        setTmdbBulkApply((s) => ({ ...s, [contentType]: { running: true, checked: totalChecked, renamed: totalRenamed, noChange: totalNoChange, errors: totalErrors, errorSamples, afterId, totalInDb } }))
        if (!r.data.has_more) break
      }
      qc.invalidateQueries({ queryKey: [contentType === 'movie' ? 'vod-movies' : 'vod-series'] })
      setTmdbBulkApply((s) => ({ ...s, [contentType]: { running: false, checked: totalChecked, renamed: totalRenamed, noChange: totalNoChange, errors: totalErrors, errorSamples, afterId, totalInDb } }))
    } catch (e: any) {
      setTmdbBulkApply((s) => ({ ...s, [contentType]: { running: false, checked: totalChecked, renamed: totalRenamed, noChange: totalNoChange, errors: totalErrors, errorSamples, afterId, totalInDb, error: e?.response?.data?.detail ?? e.message ?? 'Failed' } }))
    }
  }

  // ── Movies ──
  const [movieSearch, setMovieSearch] = useState('')
  const [movieOffset, setMovieOffset] = useState(0)
  const [movieCategoryFilter, setMovieCategoryFilter] = useState<number | null>(null)
  const [movieProviderFilter, setMovieProviderFilter] = useState<number | null>(null)
  const [movieShowArchived, setMovieShowArchived] = useState(false)
  const [movieNoTmdb, setMovieNoTmdb] = useState(false)
  const [movieInLibrary, setMovieInLibrary] = useState<'' | 'only' | 'hide'>('')   // In Library filter
  const [MOVIE_LIMIT, setMovieLimitState] = useState(
    () => Number(localStorage.getItem('vodmanager-movies-limit')) || 25
  )
  function setMovieLimit(n: number) {
    localStorage.setItem('vodmanager-movies-limit', String(n))
    setMovieLimitState(n)
    setMovieOffset(0)
  }
  const moviesQuery = useQuery<Page<Movie>>({
    queryKey: ['vod-movies', movieSearch, movieOffset, movieCategoryFilter, movieProviderFilter, movieShowArchived, movieNoTmdb, movieInLibrary, MOVIE_LIMIT],
    queryFn:  () => api.get('/vod/movies/', { params: { search: movieSearch || undefined, limit: MOVIE_LIMIT, offset: movieOffset, category_id: movieCategoryFilter ?? undefined, provider_id: movieProviderFilter ?? undefined, archived: movieShowArchived, no_tmdb: movieNoTmdb || undefined, in_library: movieInLibrary || undefined } }).then((r) => r.data),
  })
  const toggleMovieArchived = useMutation({
    mutationFn: ({ id, archived }: { id: number; archived: boolean }) => api.post(`/vod/movies/${id}/archive/`, null, { params: { archived } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-movies'] }),
  })
  const [movieForm, setMovieForm] = useState({ name: '', year: '' })
  const addMovie = useMutation({
    mutationFn: () => api.post('/vod/movies/', { name: movieForm.name, year: movieForm.year ? Number(movieForm.year) : undefined }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
      setMovieForm({ name: '', year: '' })
    },
  })
  const [selectedMovieIds, setSelectedMovieIds] = useState<Set<number>>(new Set())
  const [movieLastClickedIndex, setMovieLastClickedIndex] = useState<number | null>(null)
  const toggleMovieSelected = (id: number, index: number, shiftKey: boolean) => {
    setSelectedMovieIds((prev) => {
      const next = new Set(prev)
      const willBeChecked = !prev.has(id)
      if (shiftKey && movieLastClickedIndex != null) {
        const pageIds = moviesQuery.data?.items.map((m) => m.id) ?? []
        const [start, end] = [movieLastClickedIndex, index].sort((a, b) => a - b)
        for (let j = start; j <= end; j++) {
          if (willBeChecked) next.add(pageIds[j]); else next.delete(pageIds[j])
        }
      } else {
        if (willBeChecked) next.add(id); else next.delete(id)
      }
      return next
    })
    setMovieLastClickedIndex(index)
  }
  const [bulkMovieTargetCategory, setBulkMovieTargetCategory] = useState('')
  const [bulkMovieResult, setBulkMovieResult] = useState<string | null>(null)
  const bulkPlaceMovies = useMutation({
    mutationFn: (body: { category_id: number; ids?: number[]; search?: string; source_category_id?: number; source_provider_id?: number; no_tmdb?: boolean }) =>
      api.post('/vod/movies/bulk-place/', body),
    onSuccess: (r) => {
      setBulkMovieResult(`Matched ${r.data.matched} · newly placed ${r.data.newly_placed}.`)
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
      setSelectedMovieIds(new Set())
    },
    onError: (e: any) => setBulkMovieResult(`Failed: ${e?.response?.data?.detail ?? e.message}`),
  })
  // Take titles out of the category currently being filtered on (they stay in the pool).
  const movieCategoryExclusionsQuery = useQuery<{ movie: number; series: number }>({
    queryKey: ['vod-category-exclusions', movieCategoryFilter],
    queryFn:  () => api.get(`/vod/categories/${movieCategoryFilter}/exclusions/`).then((r) => r.data),
    enabled:  movieCategoryFilter != null,
  })
  const unplaceMovie = useMutation({
    mutationFn: (body: { ids?: number[] }) => api.post('/vod/movies/bulk-unplace/', {
      category_id: movieCategoryFilter, ids: body.ids,
      search: body.ids ? undefined : (movieSearch || undefined),
      source_provider_id: body.ids ? undefined : (movieProviderFilter ?? undefined),
      no_tmdb: body.ids ? undefined : (movieNoTmdb || undefined),
    }),
    onSuccess: (r) => {
      setBulkMovieResult(`Removed ${r.data.removed} from the category (they stay in the pool).`)
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
      qc.invalidateQueries({ queryKey: ['vod-category-exclusions'] })
      setSelectedMovieIds(new Set())
    },
    onError: (e: any) => setBulkMovieResult(`Failed: ${e?.response?.data?.detail ?? e.message}`),
  })
  const allowRemovedMovie = useMutation({
    mutationFn: () => api.post(`/vod/categories/${movieCategoryFilter}/exclusions/clear/`),
    onSuccess: (r) => {
      setBulkMovieResult(`${r.data.cleared} removed title(s) can be added by the category rule again.`)
      qc.invalidateQueries({ queryKey: ['vod-category-exclusions'] })
    },
  })
  const bulkArchiveMovies = useMutation({
    mutationFn: (body: { ids: number[]; archived: boolean }) => api.post('/vod/bulk-archive/', { content_type: 'movie', ...body }),
    onSuccess: (r) => {
      setBulkMovieResult(`${movieShowArchived ? 'Un-archived' : 'Archived'} ${r.data.changed}.`)
      qc.invalidateQueries({ queryKey: ['vod-movies'] })
      setSelectedMovieIds(new Set())
    },
    onError: (e: any) => setBulkMovieResult(`Failed: ${e?.response?.data?.detail ?? e.message}`),
  })

  // ── Series ──
  const [seriesSearch, setSeriesSearch] = useState('')
  const [seriesOffset, setSeriesOffset] = useState(0)
  const [seriesCategoryFilter, setSeriesCategoryFilter] = useState<number | null>(null)
  const [seriesProviderFilter, setSeriesProviderFilter] = useState<number | null>(null)
  const [seriesShowArchived, setSeriesShowArchived] = useState(false)
  const [seriesNoTmdb, setSeriesNoTmdb] = useState(false)
  const [seriesInLibrary, setSeriesInLibrary] = useState<'' | 'only' | 'hide'>('')   // In Library filter
  const [SERIES_LIMIT, setSeriesLimitState] = useState(
    () => Number(localStorage.getItem('vodmanager-series-limit')) || 25
  )
  function setSeriesLimit(n: number) {
    localStorage.setItem('vodmanager-series-limit', String(n))
    setSeriesLimitState(n)
    setSeriesOffset(0)
  }
  const seriesQuery = useQuery<Page<Series>>({
    queryKey: ['vod-series', seriesSearch, seriesOffset, seriesCategoryFilter, seriesProviderFilter, seriesShowArchived, seriesNoTmdb, seriesInLibrary, SERIES_LIMIT],
    queryFn:  () => api.get('/vod/series/', { params: { search: seriesSearch || undefined, limit: SERIES_LIMIT, offset: seriesOffset, category_id: seriesCategoryFilter ?? undefined, provider_id: seriesProviderFilter ?? undefined, archived: seriesShowArchived, no_tmdb: seriesNoTmdb || undefined, in_library: seriesInLibrary || undefined } }).then((r) => r.data),
  })
  const toggleSeriesArchived = useMutation({
    mutationFn: ({ id, archived }: { id: number; archived: boolean }) => api.post(`/vod/series/${id}/archive/`, null, { params: { archived } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vod-series'] }),
  })
  const [seriesForm, setSeriesForm] = useState({ name: '', year: '' })
  const addSeries = useMutation({
    mutationFn: () => api.post('/vod/series/', { name: seriesForm.name, year: seriesForm.year ? Number(seriesForm.year) : undefined }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['vod-series'] })
      setSeriesForm({ name: '', year: '' })
    },
  })
  const [selectedSeriesIds, setSelectedSeriesIds] = useState<Set<number>>(new Set())
  const [seriesLastClickedIndex, setSeriesLastClickedIndex] = useState<number | null>(null)
  const toggleSeriesSelected = (id: number, index: number, shiftKey: boolean) => {
    setSelectedSeriesIds((prev) => {
      const next = new Set(prev)
      const willBeChecked = !prev.has(id)
      if (shiftKey && seriesLastClickedIndex != null) {
        const pageIds = seriesQuery.data?.items.map((s) => s.id) ?? []
        const [start, end] = [seriesLastClickedIndex, index].sort((a, b) => a - b)
        for (let j = start; j <= end; j++) {
          if (willBeChecked) next.add(pageIds[j]); else next.delete(pageIds[j])
        }
      } else {
        if (willBeChecked) next.add(id); else next.delete(id)
      }
      return next
    })
    setSeriesLastClickedIndex(index)
  }
  const [bulkSeriesTargetCategory, setBulkSeriesTargetCategory] = useState('')
  const [bulkSeriesResult, setBulkSeriesResult] = useState<string | null>(null)
  const bulkPlaceSeries = useMutation({
    mutationFn: (body: { category_id: number; ids?: number[]; search?: string; source_category_id?: number; source_provider_id?: number; no_tmdb?: boolean }) =>
      api.post('/vod/series/bulk-place/', body),
    onSuccess: (r) => {
      setBulkSeriesResult(`Matched ${r.data.matched} · newly placed ${r.data.newly_placed}.`)
      qc.invalidateQueries({ queryKey: ['vod-series'] })
      setSelectedSeriesIds(new Set())
    },
    onError: (e: any) => setBulkSeriesResult(`Failed: ${e?.response?.data?.detail ?? e.message}`),
  })
  // Take titles out of the category currently being filtered on (they stay in the pool).
  const seriesCategoryExclusionsQuery = useQuery<{ movie: number; series: number }>({
    queryKey: ['vod-category-exclusions', seriesCategoryFilter],
    queryFn:  () => api.get(`/vod/categories/${seriesCategoryFilter}/exclusions/`).then((r) => r.data),
    enabled:  seriesCategoryFilter != null,
  })
  const unplaceSeries = useMutation({
    mutationFn: (body: { ids?: number[] }) => api.post('/vod/series/bulk-unplace/', {
      category_id: seriesCategoryFilter, ids: body.ids,
      search: body.ids ? undefined : (seriesSearch || undefined),
      source_provider_id: body.ids ? undefined : (seriesProviderFilter ?? undefined),
      no_tmdb: body.ids ? undefined : (seriesNoTmdb || undefined),
    }),
    onSuccess: (r) => {
      setBulkSeriesResult(`Removed ${r.data.removed} from the category (they stay in the pool).`)
      qc.invalidateQueries({ queryKey: ['vod-series'] })
      qc.invalidateQueries({ queryKey: ['vod-category-exclusions'] })
      setSelectedSeriesIds(new Set())
    },
    onError: (e: any) => setBulkSeriesResult(`Failed: ${e?.response?.data?.detail ?? e.message}`),
  })
  const allowRemovedSeries = useMutation({
    mutationFn: () => api.post(`/vod/categories/${seriesCategoryFilter}/exclusions/clear/`),
    onSuccess: (r) => {
      setBulkSeriesResult(`${r.data.cleared} removed title(s) can be added by the category rule again.`)
      qc.invalidateQueries({ queryKey: ['vod-category-exclusions'] })
    },
  })
  const bulkArchiveSeries = useMutation({
    mutationFn: (body: { ids: number[]; archived: boolean }) => api.post('/vod/bulk-archive/', { content_type: 'series', ...body }),
    onSuccess: (r) => {
      setBulkSeriesResult(`${seriesShowArchived ? 'Un-archived' : 'Archived'} ${r.data.changed}.`)
      qc.invalidateQueries({ queryKey: ['vod-series'] })
      setSelectedSeriesIds(new Set())
    },
    onError: (e: any) => setBulkSeriesResult(`Failed: ${e?.response?.data?.detail ?? e.message}`),
  })

  // Fill (or replace) the episode names of every selected series from TMDB.
  // Always previews first; chunks the selection to the API's 50-per-call limit.
  type EpisodeTitlesBulk = { series_checked: number; series_changed: number; episodes_renamed: number; series_without_tmdb: number; series_failed: number; failures: string[]; without_tmdb_examples?: string[]; dry_run: boolean }
  const [bulkEpisodeTitles, setBulkEpisodeTitles] = useState<EpisodeTitlesBulk | null>(null)
  const [bulkEpisodeTitlesReplace, setBulkEpisodeTitlesReplace] = useState(false)
  const selectAllFilteredSeries = useMutation({
    mutationFn: async () => (await api.get('/vod/series/ids/', { params: {
      search: seriesSearch || undefined, category_id: seriesCategoryFilter ?? undefined, provider_id: seriesProviderFilter ?? undefined,
      archived: seriesShowArchived, no_tmdb: seriesNoTmdb || undefined, in_library: seriesInLibrary || undefined,
    } })).data as { ids: number[]; total: number },
    onSuccess: (r) => { setSelectedSeriesIds(new Set(r.ids)); setBulkEpisodeTitles(null) },
    onError: (e: any) => setBulkSeriesResult(`Failed: ${e?.response?.data?.detail ?? e.message}`),
  })
  const runBulkEpisodeTitles = useMutation({
    mutationFn: async (dry_run: boolean) => {
      const ids = Array.from(selectedSeriesIds)
      const total: EpisodeTitlesBulk = { series_checked: 0, series_changed: 0, episodes_renamed: 0, series_without_tmdb: 0, series_failed: 0, failures: [], without_tmdb_examples: [], dry_run }
      for (let i = 0; i < ids.length; i += 50) {
        const r = (await api.post('/vod/series/tmdb-episode-titles/bulk/', { ids: ids.slice(i, i + 50), mode: bulkEpisodeTitlesReplace ? 'replace' : 'fill', dry_run })).data as EpisodeTitlesBulk
        total.series_checked += r.series_checked; total.series_changed += r.series_changed; total.episodes_renamed += r.episodes_renamed
        total.series_without_tmdb += r.series_without_tmdb; total.series_failed += r.series_failed
        total.failures = [...total.failures, ...r.failures].slice(0, 5)
        total.without_tmdb_examples = [...(total.without_tmdb_examples ?? []), ...(r.without_tmdb_examples ?? [])].slice(0, 5)
      }
      return total
    },
    onSuccess: (r) => {
      setBulkEpisodeTitles(r)
      if (!r.dry_run) { qc.invalidateQueries({ queryKey: ['vod-series'] }) }
    },
    onError: (e: any) => setBulkSeriesResult(`Failed: ${e?.response?.data?.detail ?? e.message}`),
  })

  const movieCategories  = categoriesQuery.data?.filter((c) => c.content_type === 'movie')  ?? []
  const seriesCategories = categoriesQuery.data?.filter((c) => c.content_type === 'series') ?? []
  const listGroups = (include: (src: string) => boolean) => Object.values(
    (categoriesQuery.data ?? []).filter((c) => !!c.sync_source && include(c.sync_source)).reduce((acc, c) => {
      const key = c.sync_source as string
      if (!acc[key]) acc[key] = { sync_source: key, categories: [] as Category[] }
      acc[key].categories.push(c)
      return acc
    }, {} as Record<string, { sync_source: string; categories: Category[] }>)
  )
  const tmdbGroups = listGroups((src) => !src.startsWith('mdblist:'))
  const mdblistGroups = listGroups((src) => src.startsWith('mdblist:'))

  const renderListSection = (cfg: { title: string; intro: string; emptyText: string; groups: { sync_source: string; categories: Category[] }[]; prefix: string; syncTitle: string; idPlaceholder: string; form: { list_id: string; name_template: string; movie_label: string; tv_label: string }; setForm: (f: { list_id: string; name_template: string; movie_label: string; tv_label: string }) => void; addMutation: { mutate: () => void; isPending: boolean } }) => (
      <SectionCard title={cfg.title} description="Run and review this background catalog task." icon={<RefreshCw size={14} />}>
        <p className="text-xs text-muted-foreground">{cfg.intro}</p>
        {cfg.groups.length === 0 && <p className="text-xs text-muted-foreground">{cfg.emptyText}</p>}
        <div className="space-y-2">
          {cfg.groups.map((g) => (
            <div key={g.sync_source} className="rounded border border-border/50 p-2 text-xs space-y-1">
              <p className="text-muted-foreground">List ID: {g.sync_source.replace(cfg.prefix, '')}</p>
              {g.categories.map((c) => (
                <div key={c.id} className={`flex items-center justify-between gap-2 ${!c.is_active ? 'opacity-50' : ''}`}>
                  <span className="flex items-center gap-1 min-w-0">
                    <input
                      className={inputCls('w-40')}
                      defaultValue={c.name}
                      key={c.name}
                      title="Rename category"
                      onBlur={(e) => {
                        const v = e.target.value.trim()
                        if (v && v !== c.name) renameCategory.mutate({ id: c.id, name: v })
                      }}
                    />
                    <span className="text-muted-foreground">({c.content_type === 'movie' ? 'Movies' : 'TV Shows'})</span>
                  </span>
                  <span className="flex items-center gap-1.5">
                    <input
                      className={inputCls('w-12')}
                      type="number"
                      title="Sort order (lower shows first in Dispatcharr)"
                      defaultValue={c.sort_order}
                      key={c.sort_order}
                      onBlur={(e) => {
                        const v = Number(e.target.value) || 0
                        if (v !== c.sort_order) setCategorySortOrder.mutate({ id: c.id, sort_order: v })
                      }}
                    />
                    <button title={cfg.syncTitle} className="text-muted-foreground hover:text-foreground" disabled={syncCategoryNow.isPending} onClick={() => syncCategoryNow.mutate(c.id)}>
                      <RefreshCw size={12} />
                    </button>
                    <button
                      title={c.content_type === 'movie' ? 'View movies in this category' : 'View series in this category'}
                      className={(c.content_type === 'movie' ? movieCategoryFilter : seriesCategoryFilter) === c.id ? 'text-foreground' : 'text-muted-foreground hover:text-foreground'}
                      onClick={() => {
                        if (c.content_type === 'movie') { setMovieCategoryFilter(c.id); setMovieSearch(''); setMovieOffset(0) }
                        else { setSeriesCategoryFilter(c.id); setSeriesSearch(''); setSeriesOffset(0) }
                      }}
                    >
                      <Eye size={12} />
                    </button>
                    <button
                      title={c.is_active ? 'Disable — stops exporting to Dispatcharr, keeps everything for later (e.g. a seasonal category)' : 'Enable — resumes exporting to Dispatcharr'}
                      className={c.is_active ? 'text-muted-foreground hover:text-foreground' : 'text-amber-500 hover:text-foreground'}
                      disabled={setCategoryActive2.isPending}
                      onClick={() => setCategoryActive2.mutate({ id: c.id, is_active: !c.is_active })}
                    >
                      {c.is_active ? <Power size={12} /> : <PowerOff size={12} />}
                    </button>
                    <button
                      title={c.schedule_start_mmdd ? `Annual schedule: enable ${c.schedule_start_mmdd} → disable ${c.schedule_end_mmdd}` : 'Set an annual enable/disable schedule (e.g. a seasonal category)'}
                      className={c.schedule_start_mmdd ? 'text-primary hover:text-foreground' : 'text-muted-foreground hover:text-foreground'}
                      disabled={setCategorySchedule2.isPending}
                      onClick={() => promptSchedule2(c)}
                    >
                      <CalendarClock size={12} />
                    </button>
                    <button title="Delete category" className="text-muted-foreground hover:text-destructive" onClick={() => { askConfirm(`Delete category "${c.name}"? Items stay in the pool, just unplaced from this category.`, () => deleteCategory.mutate(c.id)) }}>
                      <Trash2 size={12} />
                    </button>
                  </span>
                </div>
              ))}
            </div>
          ))}
        </div>
        {categoryScheduleError2 && <p className="text-xs text-destructive">{categoryScheduleError2}</p>}
        {categoryActiveError2 && <p className="text-xs text-destructive">{categoryActiveError2}</p>}
        {tmdbSyncResult && <p className="text-xs text-muted-foreground">{tmdbSyncResult}</p>}
        <div className="flex flex-wrap items-center gap-1.5 pt-1">
          <input className={inputCls('w-28')} placeholder={cfg.idPlaceholder} value={cfg.form.list_id} onChange={(e) => cfg.setForm({ ...cfg.form, list_id: e.target.value })} />
          <input
            className={inputCls()}
            placeholder={`Name template, e.g. "My ${TMDB_TOKEN} Picks"`}
            title={`Use ${TMDB_TOKEN} where the type name should be inserted. No ${TMDB_TOKEN}? We'll append " — <type>" to the end instead.`}
            value={cfg.form.name_template}
            onChange={(e) => cfg.setForm({ ...cfg.form, name_template: e.target.value })}
          />
          <input className={inputCls('w-24')} placeholder="Movie label" value={cfg.form.movie_label} onChange={(e) => cfg.setForm({ ...cfg.form, movie_label: e.target.value })} />
          <input className={inputCls('w-24')} placeholder="TV label" value={cfg.form.tv_label} onChange={(e) => cfg.setForm({ ...cfg.form, tv_label: e.target.value })} />
          <Button size="sm" disabled={!cfg.form.list_id || !cfg.form.name_template || cfg.addMutation.isPending} onClick={() => cfg.addMutation.mutate()}>
            <Plus size={12} className="mr-1" /> Add
          </Button>
        </div>
        {!!cfg.form.name_template && (
          <p className="text-xs text-muted-foreground">
            Will create "{buildTmdbPairName(cfg.form.name_template, cfg.form.movie_label || 'Movies')}" and "{buildTmdbPairName(cfg.form.name_template, cfg.form.tv_label || 'TV Shows')}".
          </p>
        )}
      </SectionCard>
  )

  return (
    <div className="space-y-4 max-w-5xl xl:max-w-6xl 2xl:max-w-7xl mx-auto">
      {activeTab === 'artwork' && (
        <MissingArtworkPage contentType={artworkContentType} qc={qc} onBack={() => setActiveTab('movies')} onContentType={setArtworkContentType} />
      )}
      {activeTab !== 'config' && (
        <AirDateBackfillPrompt onGo={() => {
          setActiveTab('config')
          setTimeout(() => document.getElementById('air-date-backfill-card')?.scrollIntoView({ behavior: 'smooth', block: 'start' }), 400)
        }} />
      )}
      {defaultCategoriesPromptQuery.data?.show && (
        <Modal onClose={() => answerDefaultCategoriesPrompt.mutate(false)} maxWidth="max-w-md">
          <div className="p-5 space-y-3">
            <h2 className="text-base font-semibold">Include 18+ content in the default categories?</h2>
            <p className="text-sm text-muted-foreground">
              VOD & DVR Manager keeps two catch-all categories — "All Movies" and "All TV Shows" — so Dispatcharr always has
              something to sync against. By default they exclude 18+ titles. You can change this later, per category,
              in Manage Categories.
            </p>
            <div className="flex justify-end gap-2 pt-2">
              <Button
                size="sm"
                variant="outline"
                disabled={answerDefaultCategoriesPrompt.isPending}
                onClick={() => answerDefaultCategoriesPrompt.mutate(false)}
              >
                Keep excluded
              </Button>
              <Button
                size="sm"
                disabled={answerDefaultCategoriesPrompt.isPending}
                onClick={() => answerDefaultCategoriesPrompt.mutate(true)}
              >
                {answerDefaultCategoriesPrompt.isPending ? <Loader2 size={12} className="animate-spin" /> : 'Include 18+ content'}
              </Button>
            </div>
          </div>
        </Modal>
      )}
      <SectionCard title="Activity" description="See active playback and transfer activity." icon={<Play size={14} />}>
        {!activityQuery.data?.length && <p className="text-xs text-muted-foreground">Nothing playing right now.</p>}
        {!!activityQuery.data?.length && (
          <table className="w-full text-xs">
            <thead>
              <tr className="text-muted-foreground text-left">
                <th className="pb-1 font-normal">Title</th>
                <th className="pb-1 font-normal">Provider</th>
                <th className="pb-1 font-normal">Elapsed</th>
                <th className="pb-1 font-normal">Progress</th>
                <th className="pb-1 font-normal"></th>
              </tr>
            </thead>
            <tbody>
              {activityQuery.data.map((s) => {
                const playedBytes = s.range_start_byte + s.bytes_sent
                const pct = s.total_bytes ? Math.min(100, Math.round((playedBytes / s.total_bytes) * 100)) : null
                return (
                  <tr key={s.conn_id} className="border-t border-border/50">
                    <td className="py-1 pr-2">{s.title} <span className="text-muted-foreground">({s.kind})</span></td>
                    <td className="py-1 pr-2 text-muted-foreground">
                      {s.provider_name}{s.provider_type !== 'xc' && ` (${PROVIDER_TYPE_LABELS[s.provider_type]})`}
                    </td>
                    <td className="py-1 pr-2 text-muted-foreground">{formatElapsed(s.started_at)}</td>
                    <td className="py-1 pr-2 text-muted-foreground">{pct != null ? `${pct}%` : '—'}</td>
                    <td className="py-1">
                      <button
                        title="Force-close this stream"
                        className="text-muted-foreground hover:text-destructive"
                        disabled={killSession.isPending}
                        onClick={() => killSession.mutate(s.conn_id)}
                      >
                        <X size={12} />
                      </button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        )}
      </SectionCard>

      <SectionCard title="Failed Streams" description="Review streams that failed during playback." icon={<AlertCircle size={14} />}>
        <p className="text-xs text-muted-foreground">
          Playback attempts that failed outright (every source exhausted) or broke mid-stream after starting —
          persisted across restarts, unlike Activity above.
        </p>
        {!streamFailuresQuery.data?.length && <p className="text-xs text-muted-foreground">No failures recorded.</p>}
        {!!streamFailuresQuery.data?.length && (
          <>
            <table className="w-full text-xs">
              <thead>
                <tr className="text-muted-foreground text-left">
                  <th className="pb-1 font-normal">When</th>
                  <th className="pb-1 font-normal">Title</th>
                  <th className="pb-1 font-normal">Tried</th>
                  <th className="pb-1 font-normal">Reason</th>
                  <th className="pb-1 font-normal"></th>
                </tr>
              </thead>
              <tbody>
                {streamFailuresQuery.data.map((f) => (
                  <tr key={f.id} className="border-t border-border/50">
                    <td className="py-1 pr-2 text-muted-foreground whitespace-nowrap">
                      {new Date(Number(f.created_at) * 1000).toLocaleString()}
                    </td>
                    <td className="py-1 pr-2">
                      {f.title} <span className="text-muted-foreground">({f.kind})</span>
                      {f.current_source && (
                        <p className="text-muted-foreground/80 truncate">
                          Playing from: <span className={f.current_source.is_failing ? 'text-destructive' : 'text-foreground/80'}>
                            {f.current_source.provider_name}
                          </span>
                          {f.current_source.is_failing && ' — also currently failing'}
                        </p>
                      )}
                      {f.kind === 'series' && !!f.series_providers?.length && (
                        <p className="text-muted-foreground/70 truncate" title={f.series_providers.join(', ')}>
                          All series providers: {f.series_providers.join(', ')}
                        </p>
                      )}
                      {(f.client_label || f.client_ip) && (
                        <p className="text-muted-foreground/70 truncate">
                          Watched by: {f.client_label ?? 'unknown client'}{f.client_ip ? ` (${f.client_ip})` : ''}
                        </p>
                      )}
                    </td>
                    <td
                      className="py-1 pr-2 text-muted-foreground max-w-[16rem] truncate"
                      title={f.attempts.map((a) => `${a.provider}: ${a.error}`).join('\n') || '(no sources to try)'}
                    >
                      {f.attempts.length ? f.attempts.map((a) => a.provider).join(', ') : '—'}
                    </td>
                    <td className="py-1 pr-2 text-muted-foreground max-w-[16rem] truncate" title={f.final_reason}>{f.final_reason}</td>
                    <td className="py-1">
                      <button
                        title="Dismiss"
                        className="text-muted-foreground hover:text-destructive"
                        disabled={dismissStreamFailure.isPending}
                        onClick={() => dismissStreamFailure.mutate(f.id)}
                      >
                        <X size={12} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <Button size="sm" variant="outline" disabled={clearStreamFailures.isPending} onClick={() => clearStreamFailures.mutate()}>
              Clear all
            </Button>
          </>
        )}
      </SectionCard>

      {/* download, Radarr/Sonarr handoff and In Library settings have their own page */}
      {activeTab === 'downloads' && (
      <>
      <DownloadsCard />

      <HandoffCard />

      {/* wait for providers so the card knows whether to open the typed-in form */}
      {!providersQuery.isPending && <LibraryPresenceCard providers={providersQuery.data ?? []} />}
      </>
      )}

      {activeTab === 'config' && (
      <>
      <SectionCard title="API Keys" description="Manage credentials for connected services." icon={<CheckCircle2 size={14} />}>
        <p className="text-xs text-muted-foreground">
          TMDB API key (v3) — used for all TMDB lookups: bulk metadata enrichment, ID matching, trailers, and syncing categories from public TMDB Lists.
        </p>
        <div className="flex items-center gap-1.5">
          <input
            className={inputCls()}
            type="password"
            placeholder={tmdbSettingsQuery.data?.has_api_key ? '••••••••••••••••' : 'TMDB API Key (v3 auth)'}
            value={tmdbApiKeyInput}
            onChange={(e) => setTmdbApiKeyInput(e.target.value)}
          />
          <Button size="sm" disabled={!tmdbApiKeyInput || saveTmdbApiKey.isPending} onClick={() => saveTmdbApiKey.mutate()}>
            {saveTmdbApiKey.isPending ? <Loader2 size={12} className="animate-spin" /> : 'Save'}
          </Button>
          {tmdbSettingsQuery.data?.has_api_key && (
            <span className="text-xs text-muted-foreground flex items-center gap-1"><CheckCircle2 size={12} /> configured</span>
          )}
        </div>
        <div className="flex items-center gap-3 pt-2">
          <a href="https://www.themoviedb.org" target="_blank" rel="noreferrer" className="shrink-0">
            <img src="/tmdb-logo.svg" alt="TMDB" className="h-3.5" />
          </a>
          <p className="text-xs text-muted-foreground">
            This product uses TMDB and the TMDB APIs but is not endorsed, certified, or otherwise approved by TMDB.
            The TMDB key is yours; you are responsible for following{' '}
            <a href="https://www.themoviedb.org/api-terms-of-use" target="_blank" rel="noreferrer" className="underline">TMDB&apos;s API terms</a>.
          </p>
        </div>
        <p className="text-xs text-muted-foreground pt-2">
          MDBList API key — a second public-list source for category sync, alongside TMDB Lists (see Categories below).
        </p>
        <div className="flex items-center gap-1.5">
          <input
            className={inputCls()}
            type="password"
            placeholder={mdblistSettingsQuery.data?.has_api_key ? '••••••••••••••••' : 'MDBList API Key'}
            value={mdblistApiKeyInput}
            onChange={(e) => setMdblistApiKeyInput(e.target.value)}
          />
          <Button size="sm" disabled={!mdblistApiKeyInput || saveMdblistApiKey.isPending} onClick={() => saveMdblistApiKey.mutate()}>
            {saveMdblistApiKey.isPending ? <Loader2 size={12} className="animate-spin" /> : 'Save'}
          </Button>
          {mdblistSettingsQuery.data?.has_api_key && (
            <span className="text-xs text-muted-foreground flex items-center gap-1"><CheckCircle2 size={12} /> configured</span>
          )}
        </div>
        <p className="text-xs text-muted-foreground pt-2">
          AI provider — powers AI-assisted smart category suggestions, Needs Review disambiguation, and Missing
          Artwork matching (see Categories, Needs Year Review, and Missing Artwork below). Configure a key for
          any of these you have access to, then pick which one is active.
        </p>
        <div className="flex items-center gap-1.5 flex-wrap">
          {(['anthropic', 'openai', 'gemini'] as const).map((p) => (
            <Button
              key={p}
              size="sm"
              variant={aiSettingsQuery.data?.provider === p ? 'default' : 'outline'}
              disabled={saveAiProvider.isPending}
              onClick={() => saveAiProvider.mutate({ provider: p })}
            >
              {p === 'anthropic' ? 'Anthropic' : p === 'openai' ? 'OpenAI' : 'Gemini'}
            </Button>
          ))}
          <span className="text-xs text-muted-foreground">— active provider</span>
        </div>
        {aiSettingsQuery.data && (
          <div className="flex items-center gap-1.5">
            <select
              className={inputCls() + ' flex-1'}
              value={aiModelInput || aiSettingsQuery.data.model || AI_PROVIDER_DEFAULT_MODELS[aiSettingsQuery.data.provider]}
              onChange={(e) => setAiModelInput(e.target.value)}
            >
              {AI_PROVIDER_MODEL_OPTIONS[aiSettingsQuery.data.provider].map((m) => (
                <option key={m.id} value={m.id}>{m.label}</option>
              ))}
            </select>
            <Button
              size="sm"
              disabled={saveAiProvider.isPending}
              onClick={() => saveAiProvider.mutate({ provider: aiSettingsQuery.data!.provider, model: aiModelInput || undefined })}
            >
              {saveAiProvider.isPending ? <Loader2 size={12} className="animate-spin" /> : 'Set Model'}
            </Button>
          </div>
        )}
        {([
          { key: 'anthropic' as const, label: 'Anthropic API Key', has: aiSettingsQuery.data?.has_anthropic_key },
          { key: 'openai' as const, label: 'OpenAI API Key', has: aiSettingsQuery.data?.has_openai_key },
          { key: 'gemini' as const, label: 'Google Gemini API Key', has: aiSettingsQuery.data?.has_gemini_key },
        ]).map(({ key, label, has }) => (
          <div key={key} className="flex items-center gap-1.5">
            <input
              className={inputCls()}
              type="password"
              placeholder={has ? '••••••••••••••••' : label}
              value={aiKeyInputs[key]}
              onChange={(e) => setAiKeyInputs((prev) => ({ ...prev, [key]: e.target.value }))}
            />
            <Button size="sm" disabled={!aiKeyInputs[key] || saveAiKey.isPending} onClick={() => saveAiKey.mutate(key)}>
              {saveAiKey.isPending ? <Loader2 size={12} className="animate-spin" /> : 'Save'}
            </Button>
            {has && (
              <span className="text-xs text-muted-foreground flex items-center gap-1"><CheckCircle2 size={12} /> configured</span>
            )}
          </div>
        ))}
      </SectionCard>

      <SectionCard title="Notifications" description="Configure notices and email alerts." icon={<Mail size={14} />}>
        <p className="text-xs text-muted-foreground">
          SMTP — powers DVR disk-quota warnings (see DVR Users below). Sent to this admin recipient list, plus
          each person's own email if they've set one on their portal account (Portal Access below, or they can
          add it themselves).
        </p>
        <div className="flex flex-wrap items-center gap-1.5">
          <input
            className={inputCls('w-40')} placeholder="SMTP host" value={smtpForm.host}
            onChange={(e) => setSmtpForm({ ...smtpForm, host: e.target.value })}
          />
          <input
            className={inputCls('w-20')} type="number" placeholder="Port" value={smtpForm.port}
            onChange={(e) => setSmtpForm({ ...smtpForm, port: e.target.value })}
          />
          <input
            className={inputCls('w-32')} placeholder="Username" value={smtpForm.username}
            onChange={(e) => setSmtpForm({ ...smtpForm, username: e.target.value })}
          />
          <input
            className={inputCls('w-32')} type="password"
            placeholder={smtpSettingsQuery.data?.has_password ? '•••••••• (leave blank to keep)' : 'Password'}
            value={smtpForm.password}
            onChange={(e) => setSmtpForm({ ...smtpForm, password: e.target.value })}
          />
          <input
            className={inputCls('w-40')} type="email" placeholder="From address" value={smtpForm.from_address}
            onChange={(e) => setSmtpForm({ ...smtpForm, from_address: e.target.value })}
          />
          <label className="text-xs text-muted-foreground flex items-center gap-1">
            <input
              type="checkbox" checked={smtpForm.use_tls}
              onChange={(e) => setSmtpForm({ ...smtpForm, use_tls: e.target.checked })}
            />
            STARTTLS
          </label>
        </div>
        <input
          className={inputCls('w-full')}
          placeholder="Admin recipient emails, comma-separated"
          value={smtpForm.admin_recipients}
          onChange={(e) => setSmtpForm({ ...smtpForm, admin_recipients: e.target.value })}
        />
        <div className="flex items-center gap-1.5">
          <Button size="sm" disabled={saveSmtpSettings.isPending} onClick={() => saveSmtpSettings.mutate()}>
            {saveSmtpSettings.isPending ? <Loader2 size={12} className="animate-spin" /> : 'Save'}
          </Button>
          {smtpSettingsQuery.data?.host && (
            <span className="text-xs text-muted-foreground flex items-center gap-1"><CheckCircle2 size={12} /> configured</span>
          )}
        </div>
      </SectionCard>

      <SectionCard title="Security" description="Configure login protection and lockout behavior." icon={<ShieldCheck size={14} />}>
        <p className="text-xs text-muted-foreground">
          Per-IP lockout on the XC login (below Connected Instances) — repeated failed attempts from one
          address get temporarily locked out. Changes apply within ~30s (cached, not re-read on every request).
        </p>
        <div className="flex items-center gap-3 flex-wrap">
          <label className="flex items-center gap-1.5 text-xs">
            Max failed attempts
            <input
              className={inputCls('w-16')}
              type="number"
              min={1}
              value={lockoutValues?.lockout_max_attempts ?? ''}
              onChange={(e) => setLockoutForm({ ...(lockoutValues as LockoutSettings), lockout_max_attempts: Number(e.target.value) })}
            />
          </label>
          <label className="flex items-center gap-1.5 text-xs">
            Window (seconds)
            <input
              className={inputCls('w-20')}
              type="number"
              min={1}
              value={lockoutValues?.lockout_window_seconds ?? ''}
              onChange={(e) => setLockoutForm({ ...(lockoutValues as LockoutSettings), lockout_window_seconds: Number(e.target.value) })}
            />
          </label>
          <label className="flex items-center gap-1.5 text-xs">
            Lockout duration (seconds)
            <input
              className={inputCls('w-20')}
              type="number"
              min={1}
              value={lockoutValues?.lockout_duration_seconds ?? ''}
              onChange={(e) => setLockoutForm({ ...(lockoutValues as LockoutSettings), lockout_duration_seconds: Number(e.target.value) })}
            />
          </label>
          <Button
            size="sm"
            disabled={!lockoutForm || saveLockoutSettings.isPending}
            onClick={() => saveLockoutSettings.mutate()}
          >
            {saveLockoutSettings.isPending ? <Loader2 size={12} className="animate-spin" /> : 'Save'}
          </Button>
          {lockoutForm && (
            <Button size="sm" variant="outline" onClick={() => setLockoutForm(null)}>Cancel</Button>
          )}
        </div>
      </SectionCard>

      <SectionCard title="Navigation" description="Choose which sections appear in the admin menu." icon={<LayoutGrid size={14} />}>
        <p className="text-xs text-muted-foreground">
          Hide the whole DVR section from the sidebar for installs that don't use it, without touching anything
          already configured — recording rules, scheduled recordings, and portal accounts stay intact and start
          showing again the moment this is turned back off.
        </p>
        <label className="flex items-center gap-1.5 text-xs">
          <input
            type="checkbox"
            checked={!!hideDvrTabSettingQuery.data?.hidden}
            disabled={hideDvrTabSettingQuery.isLoading || setHideDvrTab.isPending}
            onChange={(e) => setHideDvrTab.mutate(e.target.checked)}
          />
          Hide DVR tab
        </label>
      </SectionCard>

      <SectionCard title="Refresh Schedule" description="Control catalog refresh and background task timing." icon={<RefreshCw size={14} />}>
        <p className="text-xs text-muted-foreground">
          How often each provider type's catalog gets automatically re-imported, how long enrichment (posters,
          cast, genre) is cached before refetching, and how often TMDB Lists auto-sync. Plex/Emby libraries can
          take much longer to scan than a cheap XC catalog pull, so each provider type has its own interval.
        </p>
        {refreshValues && (
          <div className="grid grid-cols-2 sm:grid-cols-3 gap-x-4 gap-y-2">
            <label className="flex items-center gap-1.5 text-xs">
              XC refresh (hrs)
              <input
                className={inputCls('w-16')}
                type="number" min={0.02} step="0.5"
                value={refreshValues.catalog_refresh_hours_xc}
                onChange={(e) => setRefreshForm({ ...refreshValues, catalog_refresh_hours_xc: e.target.value })}
              />
            </label>
            <label className="flex items-center gap-1.5 text-xs">
              Plex refresh (hrs)
              <input
                className={inputCls('w-16')}
                type="number" min={0.02} step="0.5"
                value={refreshValues.catalog_refresh_hours_plex}
                onChange={(e) => setRefreshForm({ ...refreshValues, catalog_refresh_hours_plex: e.target.value })}
              />
            </label>
            <label className="flex items-center gap-1.5 text-xs">
              Emby refresh (hrs)
              <input
                className={inputCls('w-16')}
                type="number" min={0.02} step="0.5"
                value={refreshValues.catalog_refresh_hours_emby}
                onChange={(e) => setRefreshForm({ ...refreshValues, catalog_refresh_hours_emby: e.target.value })}
              />
            </label>
            <label className="flex items-center gap-1.5 text-xs">
              Jellyfin refresh (hrs)
              <input
                className={inputCls('w-16')}
                type="number" min={0.02} step="0.5"
                value={refreshValues.catalog_refresh_hours_jellyfin}
                onChange={(e) => setRefreshForm({ ...refreshValues, catalog_refresh_hours_jellyfin: e.target.value })}
              />
            </label>
            <label className="flex items-center gap-1.5 text-xs">
              Enrichment TTL (hrs)
              <input
                className={inputCls('w-16')}
                type="number" min={0.02} step="1"
                value={refreshValues.enrichment_ttl_hours}
                onChange={(e) => setRefreshForm({ ...refreshValues, enrichment_ttl_hours: e.target.value })}
              />
            </label>
            <label
              className="flex items-center gap-1.5 text-xs"
              title="How often categories linked to a TMDB List, MDBList list or TMDB chart re-sync on their own. Blank = off: they only update when you click Sync now."
            >
              List Sync (hrs)
              <input
                className={inputCls('w-16')}
                type="number" min={0.02} step="1"
                placeholder="off"
                value={refreshValues.tmdb_sync_hours}
                onChange={(e) => setRefreshForm({ ...refreshValues, tmdb_sync_hours: e.target.value })}
              />
            </label>
          </div>
        )}
        {refreshValues && (
          <label className="flex items-start gap-1.5 text-xs mt-3" title="This controls only the independent full-pool reconciliation pass. Imports, provider syncs, curation changes, and saved smart-category rules still evaluate their affected content when those actions occur.">
            <input
              type="checkbox"
              className="mt-0.5"
              checked={refreshValues.smart_category_reconciliation_enabled}
              onChange={(e) => setRefreshForm({ ...refreshValues, smart_category_reconciliation_enabled: e.target.checked })}
            />
            <span>
              Periodic smart-category reconciliation
              <span className="block text-muted-foreground">Run the full-pool safety check every 15 minutes. The interval is fixed.</span>
            </span>
          </label>
        )}
        {refreshValues && (
          <div className="mt-3 space-y-2 border-t border-border pt-3">
            <h4 className="text-sm font-semibold">Episode list preloading</h4>
            <p className="text-xs text-muted-foreground leading-relaxed">
              This is on by default. The app gradually fetches episode lists for shows nobody has opened yet; set Shows per batch to 0 to turn it off. Opening a show still loads
              its episodes immediately. Requests run one at a time per provider with a gap between requests; a
              provider is paused for the current batch after three consecutive failures or when it enters backoff.
            </p>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-x-4 gap-y-2">
              <label className="flex items-center gap-1.5 text-xs">
                Shows per batch
                <input className={inputCls('w-16')} type="number" min={0} max={500} step="10"
                  value={refreshValues.trickle_batch}
                  onChange={(e) => setRefreshForm({ ...refreshValues, trickle_batch: e.target.value })} />
              </label>
              <label className="flex items-center gap-1.5 text-xs">
                Pause between batches (min)
                <input className={inputCls('w-16')} type="number" min={5} max={1440} step="5"
                  value={refreshValues.trickle_pause_minutes}
                  onChange={(e) => setRefreshForm({ ...refreshValues, trickle_pause_minutes: e.target.value })} />
              </label>
              <label className="flex items-center gap-1.5 text-xs">
                Gap between requests (sec)
                <input className={inputCls('w-16')} type="number" min={1} max={60} step="1"
                  value={refreshValues.trickle_spacing_seconds}
                  onChange={(e) => setRefreshForm({ ...refreshValues, trickle_spacing_seconds: e.target.value })} />
              </label>
            </div>
            <p className="text-xs text-muted-foreground">Allowed: 0–500 shows (0 disables this trickle only), 5 min–24 h pause, 1–60 s gap. Defaults: 100, 15 min, 3 s.</p>
            {trickleEstimate && <p className="text-xs font-medium text-primary">{trickleEstimate}</p>}
          </div>
        )}
        <div className="flex items-center gap-1.5">
          <Button
            size="sm"
            disabled={!refreshForm || saveRefreshSettings.isPending}
            onClick={() => saveRefreshSettings.mutate()}
          >
            {saveRefreshSettings.isPending ? <Loader2 size={12} className="animate-spin" /> : 'Save'}
          </Button>
          {refreshForm && (
            <Button size="sm" variant="outline" onClick={() => setRefreshForm(null)}>Cancel</Button>
          )}
          <span className="text-xs text-muted-foreground">Leave List Sync blank to keep it manual-only.</span>
        </div>
      </SectionCard>

      <SectionCard title="Connected Instances" description="Manage connected media and Dispatcharr instances." icon={<Zap size={14} />}>
        <p className="text-xs text-muted-foreground">
          Each Dispatcharr instance (or other XC client) pulling from this pool gets its own credential pair —
          use <code className="bg-muted px-1 rounded">{window.location.origin}</code> as the server URL in that
          instance's XC-type M3U account, with the username/password below. Category access defaults to
          everything — restrict it per-client to give an end-user IPTV app (TiviMate, IPTV Smarters, etc.) its
          own limited catalog instead of the full pool, since Dispatcharr itself has no per-profile VOD split.
        </p>

        <table className="w-full text-xs">
          <thead>
            <tr className="text-muted-foreground text-left">
              <th className="pb-1 font-normal">Label</th>
              <th className="pb-1 font-normal">Credentials</th>
              <th className="pb-1 font-normal">IP allowlist</th>
              <th className="pb-1 font-normal">Category access</th>
              <th className="pb-1 font-normal">Last seen</th>
              <th className="pb-1 font-normal"></th>
            </tr>
          </thead>
          <tbody>
            {xcClientsQuery.data?.map((c) => (
              <tr key={c.id} className="border-t border-border/50 align-top">
                <td className="py-1 pr-2">
                  {c.label}
                  {!c.enabled && <span className="text-muted-foreground"> (disabled)</span>}
                </td>
                <td className="py-1 pr-2">
                  {revealedClientId === c.id ? (
                    <div className="space-y-0.5">
                      <div className="flex items-center gap-1">
                        {c.username}
                        <CopyUrlButton url={c.username} />
                      </div>
                      <div className="flex items-center gap-1">
                        {c.password}
                        <CopyUrlButton url={c.password} />
                      </div>
                    </div>
                  ) : (
                    <button className="text-muted-foreground hover:text-foreground flex items-center gap-1" onClick={() => setRevealedClientId(c.id)}>
                      <Eye size={12} /> reveal
                    </button>
                  )}
                </td>
                <td className="py-1 pr-2 text-muted-foreground">{c.ip_allowlist || '— any —'}</td>
                <td className="py-1 pr-2 text-muted-foreground align-top">
                  {expandedCategoryAccessClientId === c.id ? (
                    <div className="p-1.5 border border-border rounded space-y-1.5 w-56">
                      <div className="flex items-center gap-2 text-[10px]">
                        <button
                          className="text-primary hover:underline"
                          onClick={() => setCategoryAccessForm(new Set([...movieCategories, ...seriesCategories].map((cat) => cat.id)))}
                        >
                          Select all
                        </button>
                        <button className="text-primary hover:underline" onClick={() => setCategoryAccessForm(new Set())}>
                          Select none
                        </button>
                        <span className="text-muted-foreground ml-auto">{categoryAccessForm?.size ?? 0} selected</span>
                      </div>
                      <div className="max-h-40 overflow-y-auto space-y-0.5">
                        <p className="text-[10px] uppercase text-muted-foreground">Movies</p>
                        {movieCategories.map((cat) => (
                          <label key={cat.id} className="flex items-center gap-1">
                            <input
                              type="checkbox"
                              checked={categoryAccessForm?.has(cat.id) ?? false}
                              onChange={(e) => {
                                const next = new Set(categoryAccessForm ?? [])
                                if (e.target.checked) next.add(cat.id); else next.delete(cat.id)
                                setCategoryAccessForm(next)
                              }}
                            />
                            <span className="truncate">{cat.name}</span>
                          </label>
                        ))}
                        <p className="text-[10px] uppercase text-muted-foreground pt-1">TV Shows</p>
                        {seriesCategories.map((cat) => (
                          <label key={cat.id} className="flex items-center gap-1">
                            <input
                              type="checkbox"
                              checked={categoryAccessForm?.has(cat.id) ?? false}
                              onChange={(e) => {
                                const next = new Set(categoryAccessForm ?? [])
                                if (e.target.checked) next.add(cat.id); else next.delete(cat.id)
                                setCategoryAccessForm(next)
                              }}
                            />
                            <span className="truncate">{cat.name}</span>
                          </label>
                        ))}
                      </div>
                      <div className="flex items-center gap-1 flex-wrap">
                        <Button
                          size="sm"
                          disabled={setClientCategoryAllowlist.isPending || (categoryAccessForm?.size ?? 0) === 0}
                          title={(categoryAccessForm?.size ?? 0) === 0 ? 'Select at least one category, or use Clear for full access' : undefined}
                          onClick={() => setClientCategoryAllowlist.mutate({ id: c.id, ids: Array.from(categoryAccessForm ?? []) })}
                        >
                          Save
                        </Button>
                        <Button
                          size="sm" variant="outline" disabled={setClientCategoryAllowlist.isPending}
                          onClick={() => setClientCategoryAllowlist.mutate({ id: c.id, ids: null })}
                        >
                          Clear (allow all)
                        </Button>
                        <Button
                          size="sm" variant="outline"
                          onClick={() => { setExpandedCategoryAccessClientId(null); setCategoryAccessForm(null) }}
                        >
                          Cancel
                        </Button>
                      </div>
                    </div>
                  ) : (
                    <button
                      className="hover:text-foreground underline decoration-dotted"
                      onClick={() => {
                        setExpandedCategoryAccessClientId(c.id)
                        setCategoryAccessForm(new Set((c.category_allowlist ?? '').split(',').map((s) => s.trim()).filter(Boolean).map(Number)))
                      }}
                    >
                      {c.category_allowlist
                        ? `${c.category_allowlist.split(',').filter(Boolean).length} categor${c.category_allowlist.split(',').filter(Boolean).length === 1 ? 'y' : 'ies'}`
                        : '— all —'}
                    </button>
                  )}
                </td>
                <td className="py-1 pr-2 text-muted-foreground">
                  {c.last_seen_at ? `${new Date(Number(c.last_seen_at) * 1000).toLocaleString()} (${c.last_seen_ip})` : 'never'}
                </td>
                <td className="py-1">
                  <div className="flex items-center gap-1.5">
                    <button
                      title={c.enabled ? 'Disable' : 'Enable'}
                      className="text-muted-foreground hover:text-foreground"
                      onClick={() => toggleXcClient.mutate({ id: c.id, enabled: !c.enabled })}
                    >
                      {c.enabled ? <CheckCircle2 size={12} /> : <AlertCircle size={12} />}
                    </button>
                    <button
                      title="Regenerate secret (invalidates the old one immediately)"
                      className="text-muted-foreground hover:text-foreground"
                      onClick={() => { askConfirm(`Regenerate the credential for "${c.label}"? The old one stops working immediately.`, () => regenerateXcClient.mutate(c.id)) }}
                    >
                      <RotateCcw size={12} />
                    </button>
                    <button
                      title="Delete"
                      className="text-muted-foreground hover:text-destructive"
                      onClick={() => { askConfirm(`Delete instance "${c.label}"? It will stop being able to authenticate immediately.`, () => deleteXcClient.mutate(c.id)) }}
                    >
                      <Trash2 size={12} />
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>

        <div className="flex items-center gap-1.5 pt-2">
          <input className={inputCls('w-48')} placeholder="Label (e.g. Prod VPS 3)" value={newClientLabel} onChange={(e) => setNewClientLabel(e.target.value)} />
          <input className={inputCls('w-40')} placeholder="IP allowlist (optional)" value={newClientIpAllowlist} onChange={(e) => setNewClientIpAllowlist(e.target.value)} />
          <Button size="sm" disabled={!newClientLabel || createXcClient.isPending} onClick={() => createXcClient.mutate()}>
            {createXcClient.isPending ? <Loader2 size={12} className="animate-spin" /> : <><Plus size={12} className="mr-1" />Add</>}
          </Button>
        </div>
      </SectionCard>

      <SectionCard title="Emby / Jellyfin Library (.strm export)" description="Export and maintain media-server library links." icon={<HardDriveDownload size={14} />}>
        <p className="text-xs text-muted-foreground">
          Emby and Jellyfin can't use the Xtream (XC) API for movies and shows, but they can scan a folder. This writes your
          curated library as small <code>.strm</code> files (one stream URL each, named the way Emby/Jellyfin expect, with the
          TMDB id in the folder name) into a folder you mount into the media server. Playback still goes through VOD Manager,
          so source failover keeps working. Only items placed in an active category are exported.
        </p>
        {strmDraft && (
          <div className="space-y-2 text-xs">
            <div className="flex flex-wrap items-center gap-1.5">
              <input className={inputCls('w-72')} placeholder="Output folder inside this container, e.g. /strm" value={strmDraft.output_dir} onChange={(e) => setStrmDraft({ ...strmDraft, output_dir: e.target.value })} />
              <input className={inputCls('w-72')} placeholder="URL Emby uses to reach VOD Manager, e.g. http://192.168.1.10:8282" value={strmDraft.base_url} onChange={(e) => setStrmDraft({ ...strmDraft, base_url: e.target.value })} />
              <select className={inputCls()} value={strmDraft.xc_client_id ?? ''} onChange={(e) => setStrmDraft({ ...strmDraft, xc_client_id: e.target.value ? Number(e.target.value) : null })}>
                <option value="">Choose the XC user for the URLs…</option>
                {(xcClientsQuery.data ?? []).filter((c) => c.enabled).map((c) => <option key={c.id} value={c.id}>{c.label}{c.category_allowlist ? ' (limited categories)' : ''}</option>)}
              </select>
            </div>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
              <label className="flex items-center gap-1"><input type="checkbox" checked={strmDraft.include_movies} onChange={(e) => setStrmDraft({ ...strmDraft, include_movies: e.target.checked })} />Movies</label>
              <label className="flex items-center gap-1"><input type="checkbox" checked={strmDraft.include_series} onChange={(e) => setStrmDraft({ ...strmDraft, include_series: e.target.checked })} />TV Shows</label>
              <label className="flex items-center gap-1" title="Items without a confirmed TMDB id are skipped by default, because Emby matches them poorly. Turn this on to put them in an Unmatched folder instead."><input type="checkbox" checked={strmDraft.include_unmatched} onChange={(e) => setStrmDraft({ ...strmDraft, include_unmatched: e.target.checked })} />Include items with no TMDB id</label>
              <label className="flex items-center gap-1" title="Delete .strm files for items that are no longer in the library (only .strm files this export manages are ever removed)."><input type="checkbox" checked={strmDraft.mirror} onChange={(e) => setStrmDraft({ ...strmDraft, mirror: e.target.checked })} />Remove files for items that left the library</label>
              <label className="flex items-center gap-1">Auto-export every
                <input className={inputCls('w-14')} type="number" min={0} value={strmDraft.interval_hours} onChange={(e) => setStrmDraft({ ...strmDraft, interval_hours: Math.max(0, Number(e.target.value) || 0) })} />
                hrs (0 = manual only)
              </label>
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <Button size="sm" variant="outline" disabled={saveStrmSettings.isPending} onClick={() => saveStrmSettings.mutate(strmDraft)}>
                {saveStrmSettings.isPending ? <Loader2 size={12} className="animate-spin" /> : 'Save settings'}
              </Button>
              <Button size="sm" variant="outline" disabled={runStrmExport.isPending || !!strmQuery.data?.status.running} onClick={() => runStrmExport.mutate({ dryRun: true })}>
                Preview
              </Button>
              <Button size="sm" disabled={runStrmExport.isPending || !!strmQuery.data?.status.running} onClick={() => runStrmExport.mutate({ dryRun: false })}>
                {runStrmExport.isPending || strmQuery.data?.status.running ? <Loader2 size={12} className="animate-spin mr-1" /> : <HardDriveDownload size={12} className="mr-1" />}Export now
              </Button>
            </div>
            {strmError && <p className="text-destructive">{strmError}</p>}
            {strmPreview && (
              <p className="text-muted-foreground">
                {strmPreview.dry_run ? 'Preview — nothing written: ' : 'Exported: '}
                {strmPreview.movies} movie(s), {strmPreview.episodes} episode(s) across {strmPreview.series} show(s) —
                {' '}{strmPreview.written} new, {strmPreview.updated} updated, {strmPreview.unchanged} unchanged, {strmPreview.removed} removed
                {strmPreview.skipped_no_tmdb > 0 ? `; ${strmPreview.skipped_no_tmdb} skipped (no TMDB id)` : ''}.
              </p>
            )}
            {strmQuery.data?.status.last_error && <p className="text-destructive">Last scheduled/manual export failed: {strmQuery.data.status.last_error}</p>}
            {strmQuery.data?.status.last_run_at && !strmQuery.data.status.last_error && (
              <p className="text-muted-foreground">Last export: {new Date(strmQuery.data.status.last_run_at * 1000).toLocaleString()}.</p>
            )}
            <p className="text-muted-foreground">
              Use a dedicated XC user (Connected Instances above) — its username and password are written into every .strm file. If you give it an IP
              allowlist, include the media server's address. Mount the output folder into both this container and Emby/Jellyfin, then add its
              <code> Movies</code> and <code> Shows</code> folders as libraries.
            </p>
          </div>
        )}
      </SectionCard>

      <SectionCard title="Dispatcharr Connections" description="Manage Dispatcharr instances and synchronized accounts." icon={<Zap size={14} />}>
        <p className="text-xs text-muted-foreground">
          Who VOD & DVR Manager itself reaches out to — the other side of Connected Instances above (who's allowed to
          reach in). Used to push each provider's stream limit into Dispatcharr's own connection accounting, and
          to check real-time live-TV viewer counts for the shared-connection-limit coordination below.
        </p>

        <div className="border border-border rounded p-2 space-y-1.5">
          <p className="text-xs font-medium">Connect a new instance (automated)</p>
          <p className="text-xs text-muted-foreground">
            Give it that instance's own admin API token — VOD & DVR Manager creates its client credentials and the
            Dispatcharr-side M3U account for you. All that's left afterward is on Dispatcharr's own side: enable
            VOD on the new account and pick which groups to turn on, same as any other source.
          </p>
          <div className="flex items-center gap-1.5 flex-wrap">
            <input className={inputCls('w-24')} placeholder="Label" value={connectLabel} onChange={(e) => setConnectLabel(e.target.value)} />
            <input className={inputCls('w-36')} placeholder="http://host:port" value={connectUrl} onChange={(e) => setConnectUrl(e.target.value)} />
            <input className={inputCls('w-36')} placeholder="Admin API token" value={connectToken} onChange={(e) => setConnectToken(e.target.value)} />
            <input
              className={inputCls('w-44')} placeholder="VOD & DVR Manager's URL, as reachable from that instance"
              value={connectPublicUrl} onChange={(e) => setConnectPublicUrl(e.target.value)}
              title="e.g. host.docker.internal:8282 for a co-located instance, or the public tunnel URL for a remote one — not always the same as what you're viewing this page at"
            />
            <Button
              size="sm"
              disabled={!connectLabel || !connectUrl || !connectToken || !connectPublicUrl || connectInstance.isPending}
              onClick={() => { setConnectResult(null); connectInstance.mutate() }}
            >
              {connectInstance.isPending ? <Loader2 size={12} className="animate-spin mr-1" /> : <Zap size={12} className="mr-1" />}
              Connect
            </Button>
          </div>
          {connectResult && <p className="text-xs text-muted-foreground">{connectResult}</p>}
        </div>

        <p className="text-xs font-medium pt-1">Manual / existing connections</p>
        <table className="w-full text-xs">
          <thead>
            <tr className="text-muted-foreground text-left">
              <th className="pb-1 font-normal">Label</th>
              <th className="pb-1 font-normal">URL</th>
              <th className="pb-1 font-normal">Token</th>
              <th className="pb-1 font-normal">VOD-relay account ID</th>
              <th className="pb-1 font-normal">DVR</th>
              <th className="pb-1 font-normal">Providers</th>
              <th className="pb-1 font-normal"></th>
            </tr>
          </thead>
          <tbody>
            {dispatcharrConnectionsQuery.data?.map((c) => {
              const dvrProvider = providersQuery.data?.find((p) => p.provider_type === 'dispatcharr_dvr' && p.dispatcharr_connection_id === c.id)
              return (
              <tr key={c.id} className="border-t border-border/50">
                <td className="py-1 pr-2">
                  <input
                    className={inputCls('w-24')} defaultValue={c.label} key={c.label}
                    onBlur={(e) => { const v = e.target.value.trim(); if (v && v !== c.label) updateDispatcharrConnection.mutate({ id: c.id, label: v }) }}
                  />
                </td>
                <td className="py-1 pr-2">
                  <input
                    className={inputCls('w-40')} defaultValue={c.url} key={c.url}
                    onBlur={(e) => { const v = e.target.value.trim(); if (v && v !== c.url) updateDispatcharrConnection.mutate({ id: c.id, url: v }) }}
                  />
                </td>
                <td className="py-1 pr-2">
                  {revealedConnId === c.id && revealedConnToken ? (
                    <div className="flex items-center gap-1">
                      {revealedConnToken}
                      <CopyUrlButton url={revealedConnToken} />
                    </div>
                  ) : (
                    <button
                      className="text-muted-foreground hover:text-foreground flex items-center gap-1 disabled:opacity-50"
                      disabled={!c.has_token || revealDispatcharrConnectionToken.isPending}
                      onClick={() => revealDispatcharrConnectionToken.mutate(c.id)}
                    >
                      <Eye size={12} /> {c.has_token ? 'reveal' : 'none set'}
                    </button>
                  )}
                </td>
                <td className="py-1 pr-2">
                  <div className="flex items-center gap-1">
                    <input
                      className={inputCls('w-20')} type="number" placeholder="acct id"
                      defaultValue={c.vod_relay_account_id ?? ''} key={c.vod_relay_account_id}
                      onBlur={(e) => {
                        const v = e.target.value.trim()
                        if (!v) { if (c.vod_relay_account_id != null) updateDispatcharrConnection.mutate({ id: c.id, clear_vod_relay_account_id: true }); return }
                        const n = Number(v)
                        if (n !== c.vod_relay_account_id) updateDispatcharrConnection.mutate({ id: c.id, vod_relay_account_id: n })
                      }}
                    />
                    {c.vod_relay_account_id == null && (
                      <span
                        className="text-destructive flex items-center gap-1"
                        title="No VOD-relay account set — this connection receives no provider syncs and no shared-connection-limit coordination. Enter the Dispatcharr-side M3U account ID above, or delete this and use 'Connect a new instance (automated)' instead."
                      >
                        <AlertCircle size={12} /> not syncing
                      </span>
                    )}
                  </div>
                </td>
                <td className="py-1 pr-2">
                  <Button
                    size="sm" variant="outline"
                    onClick={() => {
                      setDvrModalForm({
                        dvr_local_path: dvrProvider?.dvr_local_path ?? '',
                        dvr_movie_category_id: dvrProvider?.dvr_movie_category_id ? String(dvrProvider.dvr_movie_category_id) : '',
                        dvr_series_category_id: dvrProvider?.dvr_series_category_id ? String(dvrProvider.dvr_series_category_id) : '',
                        priority: dvrProvider ? String(dvrProvider.priority) : '0',
                        dvr_delete_after_copy: !!dvrProvider?.dvr_delete_after_copy,
                      })
                      setDvrModalConnectionId(c.id)
                    }}
                  >
                    <CalendarClock size={12} className="mr-1" /> {dvrProvider ? 'DVR ✓' : 'Enable DVR'}
                  </Button>
                </td>
                <td className="py-1 pr-2">
                  <Button
                    size="sm" variant="outline"
                    disabled={!c.vod_relay_account_id}
                    title={c.vod_relay_account_id ? 'Read real upstream logins already configured in Dispatcharr and import them as providers here' : 'Set a VOD-relay account ID first'}
                    onClick={() => { setRecheckResult(null); setDiscoverSelectedIds(new Set()); setDiscoverModalConnectionId(c.id) }}
                  >
                    <RefreshCw size={12} className="mr-1" /> Discover
                  </Button>
                </td>
                <td className="py-1">
                  <button
                    title="Delete connection"
                    className="text-muted-foreground hover:text-destructive"
                    onClick={() => { askConfirm(`Delete Dispatcharr connection "${c.label}"? Provider sync/coordination against it will stop.`, () => deleteDispatcharrConnection.mutate(c.id)) }}
                  >
                    <Trash2 size={12} />
                  </button>
                </td>
              </tr>
              )
            })}
          </tbody>
        </table>
        <div className="flex items-center gap-1.5 pt-2">
          <input className={inputCls('w-28')} placeholder="Label" value={newConnLabel} onChange={(e) => setNewConnLabel(e.target.value)} />
          <input className={inputCls('w-40')} placeholder="http://host:port" value={newConnUrl} onChange={(e) => setNewConnUrl(e.target.value)} />
          <input className={inputCls('w-40')} placeholder="API token" value={newConnToken} onChange={(e) => setNewConnToken(e.target.value)} />
          <Button size="sm" disabled={!newConnLabel || !newConnUrl || !newConnToken || createDispatcharrConnection.isPending} onClick={() => createDispatcharrConnection.mutate()}>
            {createDispatcharrConnection.isPending ? <Loader2 size={12} className="animate-spin" /> : <><Plus size={12} className="mr-1" />Add</>}
          </Button>
        </div>
      </SectionCard>

      {dvrModalConnectionId != null && (() => {
        const connection = dispatcharrConnectionsQuery.data?.find((c) => c.id === dvrModalConnectionId)
        const dvrProvider = providersQuery.data?.find((p) => p.provider_type === 'dispatcharr_dvr' && p.dispatcharr_connection_id === dvrModalConnectionId)
        return (
        <Modal onClose={() => setDvrModalConnectionId(null)} maxWidth="max-w-lg">
          <div className="p-5 space-y-3">
            <h2 className="text-base font-semibold">DVR — {connection?.label}</h2>
            <p className="text-sm text-muted-foreground">
              Pulls finished recordings from this Dispatcharr connection into the pool, and lets people schedule new
              ones (Scheduled tab, or their own self-service portal).
            </p>
            <div className="space-y-2">
              <input
                className={inputCls('w-full')}
                placeholder="Local/NFS path (optional -- e.g. /mnt/dispatcharr-recordings)"
                value={dvrModalForm.dvr_local_path}
                onChange={(e) => setDvrModalForm({ ...dvrModalForm, dvr_local_path: e.target.value })}
                title="Where this Dispatcharr instance's recordings folder is mounted inside this container -- a same-host shared volume or an NFS mount both work the same way here, since either just looks like a local path once mounted in. Leave blank for a Dispatcharr instance on a separate host with no shared mount: recordings are downloaded over its API instead, one copy per recording, a little slower but needs no shared filesystem at all."
              />
              <div className="flex items-center gap-1.5">
                <select
                  className={inputCls('flex-1')}
                  value={dvrModalForm.dvr_movie_category_id}
                  onChange={(e) => setDvrModalForm({ ...dvrModalForm, dvr_movie_category_id: e.target.value })}
                  title="Recorded movies are placed here automatically on import"
                >
                  <option value="">Movie category (optional)…</option>
                  {movieCategories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                </select>
                <select
                  className={inputCls('flex-1')}
                  value={dvrModalForm.dvr_series_category_id}
                  onChange={(e) => setDvrModalForm({ ...dvrModalForm, dvr_series_category_id: e.target.value })}
                  title="Recorded TV episodes' series are placed here automatically on import"
                >
                  <option value="">TV category (optional)…</option>
                  {seriesCategories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                </select>
                <input
                  className={inputCls('w-20')}
                  type="number"
                  placeholder="Priority"
                  value={dvrModalForm.priority}
                  onChange={(e) => setDvrModalForm({ ...dvrModalForm, priority: e.target.value })}
                  title="Only matters if the same movie/episode also comes from another provider -- higher priority streams first"
                />
              </div>
              <label
                className="flex items-center gap-1.5 text-sm cursor-pointer"
                title="Off by default. Once a recording has an independently verified copy in VOD & DVR Manager's own storage (an actual local copy either way -- Local/NFS path recordings get copied out of the shared mount first, download-mode recordings already are one), deletes the original from Dispatcharr to free its disk space. Verified by comparing file size against what Dispatcharr itself reports before anything is deleted -- never deletes without a confirmed independent copy. Turning this on also gradually cleans up recordings already imported before this setting existed, a few per import pass, not all at once."
              >
                <input
                  type="checkbox"
                  checked={dvrModalForm.dvr_delete_after_copy}
                  onChange={(e) => setDvrModalForm({ ...dvrModalForm, dvr_delete_after_copy: e.target.checked })}
                />
                Delete from Dispatcharr once safely copied
              </label>
            </div>
            <div className="flex items-center justify-between pt-1">
              {dvrProvider ? (
                <button
                  className="text-xs text-destructive hover:underline flex items-center gap-1"
                  onClick={() => askConfirm(
                    `Disable DVR for "${connection?.label}"? Its recording rules, upcoming recordings, per-person limits, and portal accounts will all be removed.`,
                    () => disableDvrForConnection.mutate(dvrModalConnectionId)
                  )}
                >
                  <Trash2 size={12} /> Disable DVR
                </button>
              ) : <span />}
              <div className="flex items-center gap-1.5">
                {dvrProvider && (
                  <Button
                    size="sm" variant="outline"
                    onClick={() => {
                      setRecordingProfilesProviderId(dvrProvider.id)
                      setRecordingProfileForm(blankRecordingProfileForm)
                      setEpgSearchTitle('')
                      epgSearch.reset()
                      setRecordingProfileResult(null)
                      setRecordingProfileError(null)
                      setActiveTab('dvr')
                      setDvrModalConnectionId(null)
                    }}
                  >
                    Manage Recordings
                  </Button>
                )}
                <Button
                  size="sm" disabled={enableDvrForConnection.isPending}
                  onClick={() => enableDvrForConnection.mutate(dvrModalConnectionId)}
                >
                  {enableDvrForConnection.isPending ? <Loader2 size={12} className="animate-spin" /> : (dvrProvider ? 'Save' : 'Enable DVR')}
                </Button>
              </div>
            </div>
          </div>
        </Modal>
        )
      })()}

      {discoverModalConnectionId != null && (() => {
        const connection = dispatcharrConnectionsQuery.data?.find((c) => c.id === discoverModalConnectionId)
        return (
        <Modal onClose={() => setDiscoverModalConnectionId(null)} maxWidth="max-w-2xl">
          <div className="p-5 space-y-3">
            <h2 className="text-base font-semibold">Discover Providers — {connection?.label}</h2>
            <p className="text-sm text-muted-foreground">
              Real upstream XC logins Dispatcharr already has configured on this connection — one entry per Dispatcharr
              "profile", since a single Dispatcharr account can represent several separate real logins that way, each
              independently capped. Pick which ones to import as providers here — credentials, base URL, and max
              streams all come straight from Dispatcharr, nothing to retype. Re-running this later (or clicking
              "Re-check credentials" below) picks up any password Dispatcharr's own copy has since rotated to, without
              touching anything else you've set here (priority, category exclusions, etc.).
            </p>
            {discoverAccountsQuery.isLoading && <p className="text-sm text-muted-foreground">Loading…</p>}
            {discoverAccountsQuery.isError && (
              <p className="text-sm text-destructive">Couldn't reach Dispatcharr — check the connection's URL/token above.</p>
            )}
            {discoverAccountsQuery.data && discoverAccountsQuery.data.length === 0 && (
              <p className="text-sm text-muted-foreground">No real upstream XC accounts found on this connection.</p>
            )}
            {!!discoverAccountsQuery.data?.length && (
              <label className="flex items-center gap-2 text-sm py-1 border-b border-border/50 pb-2">
                <input
                  type="checkbox"
                  checked={discoverAccountsQuery.data.every((a) => a.credentials_unparseable || discoverSelectedIds.has(discoverKey(a)))}
                  onChange={(e) => {
                    if (e.target.checked) {
                      setDiscoverSelectedIds(new Set(discoverAccountsQuery.data!.filter((a) => !a.credentials_unparseable).map(discoverKey)))
                    } else {
                      setDiscoverSelectedIds(new Set())
                    }
                  }}
                />
                <span className="font-medium">Select all valid logins</span>
              </label>
            )}
            {!!discoverAccountsQuery.data?.length && (
              <div className="space-y-1 max-h-80 overflow-y-auto border border-border rounded p-2">
                {discoverAccountsQuery.data.map((a) => (
                  <label key={discoverKey(a)} className={`flex items-center gap-2 text-sm py-1 ${a.credentials_unparseable ? 'opacity-50' : ''}`}>
                    <input
                      type="checkbox"
                      disabled={a.credentials_unparseable}
                      checked={discoverSelectedIds.has(discoverKey(a))}
                      onChange={(e) => {
                        const next = new Set(discoverSelectedIds)
                        if (e.target.checked) next.add(discoverKey(a)); else next.delete(discoverKey(a))
                        setDiscoverSelectedIds(next)
                      }}
                    />
                    <span className="flex-1">
                      <span className="font-medium">{a.name}</span>{' '}
                      <span className="text-muted-foreground">
                        {a.credentials_unparseable
                          ? "couldn't determine real credentials — configure manually"
                          : <>{a.username} · max {a.max_streams || 'unlimited'}</>}
                      </span>
                    </span>
                    {a.already_linked && <span className="text-muted-foreground text-xs">already imported</span>}
                  </label>
                ))}
              </div>
            )}
            {recheckResult && <p className="text-sm text-muted-foreground">{recheckResult}</p>}
            <label
              className="flex items-center gap-1.5 text-xs text-muted-foreground"
              title="New providers are imported automatically once active, before you can set up Exclude Categories. Add them inactive, set up the exclusions, then activate each one. Providers you have already imported keep their current state."
            >
              <input type="checkbox" checked={discoverStartInactive} onChange={(e) => setDiscoverStartInactive(e.target.checked)} />
              Add new providers as inactive
            </label>
            <div className="flex items-center gap-1.5">
              <Button
                size="sm" variant="outline"
                disabled={recheckDiscoveredCredentials.isPending}
                onClick={() => recheckDiscoveredCredentials.mutate()}
              >
                {recheckDiscoveredCredentials.isPending ? <Loader2 size={12} className="animate-spin mr-1" /> : <RefreshCw size={12} className="mr-1" />}
                Re-check credentials
              </Button>
              <Button
                size="sm"
                disabled={!discoverSelectedIds.size || importDiscoveredAccounts.isPending}
                onClick={() => importDiscoveredAccounts.mutate()}
              >
                {importDiscoveredAccounts.isPending ? <Loader2 size={12} className="animate-spin mr-1" /> : null}
                Import selected ({discoverSelectedIds.size})
              </Button>
              <Button
                size="sm" variant="outline"
                disabled={discoverSelectedIds.size < 2}
                onClick={() => setGroupSubAccountsOpen((v) => !v)}
              >
                Group into sub-accounts ({discoverSelectedIds.size})
              </Button>
            </div>
            {groupSubAccountsOpen && (
              <div className="border border-border rounded p-3 space-y-2">
                <p className="text-xs text-muted-foreground">
                  Group the {discoverSelectedIds.size} selected profiles into one provider's sub-accounts instead of{' '}
                  {discoverSelectedIds.size} separate provider rows — matching credential limits/failover, one place
                  to import/curate the catalog.
                </p>
                <label className="flex items-center gap-1.5 text-sm">
                  <input
                    type="radio" name="group-target" checked={groupTargetProviderId === ''}
                    onChange={() => setGroupTargetProviderId('')}
                  />
                  New provider named
                  <input
                    type="text"
                    className="h-7 text-sm flex-1 bg-background border border-border rounded px-1.5" placeholder="e.g. Infinity"
                    value={groupNewProviderName}
                    onChange={(e: React.ChangeEvent<HTMLInputElement>) => { setGroupNewProviderName(e.target.value); setGroupTargetProviderId('') }}
                  />
                </label>
                <label className="flex items-center gap-1.5 text-sm">
                  <input
                    type="radio" name="group-target" checked={groupTargetProviderId !== ''}
                    onChange={() => setGroupTargetProviderId(providersQuery.data?.[0]?.id ?? '')}
                  />
                  Existing provider
                  <select
                    className="h-7 text-sm flex-1 bg-background border border-border rounded px-1.5"
                    value={groupTargetProviderId}
                    onChange={(e) => setGroupTargetProviderId(e.target.value ? Number(e.target.value) : '')}
                  >
                    <option value="">Select…</option>
                    {providersQuery.data?.map((p) => (
                      <option key={p.id} value={p.id}>{p.name}</option>
                    ))}
                  </select>
                </label>
                <div className="flex justify-end gap-1.5">
                  <Button size="sm" variant="outline" onClick={() => setGroupSubAccountsOpen(false)}>Cancel</Button>
                  <Button
                    size="sm"
                    disabled={
                      groupIntoSubAccounts.isPending ||
                      (groupTargetProviderId === '' && !groupNewProviderName.trim()) ||
                      (groupTargetProviderId !== '' && !groupTargetProviderId)
                    }
                    onClick={() => groupIntoSubAccounts.mutate()}
                  >
                    {groupIntoSubAccounts.isPending ? <Loader2 size={12} className="animate-spin mr-1" /> : null}
                    Group
                  </Button>
                </div>
              </div>
            )}
          </div>
        </Modal>
        )
      })()}

      <SectionCard title="Backup & Restore" description="Protect and restore application data." icon={<HardDriveDownload size={14} />}>
        <p className="text-xs text-muted-foreground">
          Each piece can be backed up, restored, or reset independently — e.g. wipe a corrupt
          database without touching saved credentials, or roll back just the config.
        </p>
        <input ref={restoreFileInputRef} type="file" className="hidden" onChange={handleRestoreFileChosen} />
        <table className="w-full text-xs">
          <tbody>
            {(backupComponentsQuery.data ?? []).map((c) => (
              <tr key={c.id} className="border-t border-border/50">
                <td className="py-1.5 pr-2">
                  <div>{c.label}</div>
                  <div className="text-muted-foreground">
                    {c.exists
                      ? `${formatBytes(c.size_bytes)}${c.modified_at ? ` · updated ${new Date(c.modified_at * 1000).toLocaleString()}` : ''}`
                      : 'not created yet'}
                  </div>
                </td>
                <td className="py-1.5 text-right whitespace-nowrap">
                  <Button
                    size="sm" variant="outline" className="gap-1"
                    disabled={!c.exists || backupBusyId === c.id}
                    onClick={() => downloadBackup(c)}
                  >
                    {backupBusyId === c.id ? <Loader2 size={12} className="animate-spin" /> : <Download size={12} />}
                    Download
                  </Button>
                  {' '}
                  <Button
                    size="sm" variant="outline" className="gap-1"
                    disabled={restoreBackup.isPending}
                    onClick={() => { setRestoreTargetId(c.id); restoreFileInputRef.current?.click() }}
                  >
                    <Upload size={12} /> Restore
                  </Button>
                  {' '}
                  <Button
                    size="sm" variant="outline" className="gap-1 text-destructive"
                    disabled={resetBackup.isPending}
                    onClick={() => askConfirm(
                      `Reset "${c.label}" to a fresh empty state? The current file is moved to a timestamped backup on disk first, not deleted.`,
                      () => resetBackup.mutate(c.id)
                    )}
                  >
                    <RotateCcw size={12} /> Reset
                  </Button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </SectionCard>

      <SectionCard title="Diagnostics" description="Inspect system health and troubleshooting details." icon={<Stethoscope size={14} />}>
        <p className="text-xs text-muted-foreground">
          Downloads this app's own log history with provider credentials, hostnames, and IP addresses
          scrubbed — safe to share when reporting a bug or asking for help.
        </p>
        <Button size="sm" variant="outline" className="gap-1" disabled={diagnosticsBusy} onClick={downloadDiagnostics}>
          {diagnosticsBusy ? <Loader2 size={12} className="animate-spin" /> : <Download size={12} />}
          Download Diagnostic Logs
        </Button>
      </SectionCard>
      </>
      )}

      {activeTab === 'recovery' && (
      <>
      <SectionCard title="Stream Recovery" description="Review and recover interrupted stream activity." icon={<Activity size={14} />}>
        <p className="text-xs text-muted-foreground">
          Movies are hidden from client VOD listings only after every active playable source repeatedly fails.
          Test an individual provider copy below. A successful stream immediately restores the movie; a failed test leaves it blocked.
        </p>
        <div className="flex items-center gap-2 pt-1">
          <Button size="sm" variant="outline" className="gap-1" disabled={blockedMoviesQuery.isFetching} onClick={() => blockedMoviesQuery.refetch()}>
            {blockedMoviesQuery.isFetching ? <Loader2 size={12} className="animate-spin" /> : <RefreshCw size={12} />}
            Refresh
          </Button>
          <span className="text-[11px] text-muted-foreground">
            {blockedMoviesQuery.data?.length ?? 0} blocked movie{blockedMoviesQuery.data?.length === 1 ? '' : 's'}
          </span>
        </div>
        {blockedMoviesQuery.isLoading && <p className="text-xs text-muted-foreground">Loading blocked movies…</p>}
        {blockedMoviesQuery.isError && <p className="text-xs text-destructive">Could not load stream recovery. Refresh and try again.</p>}
        {!blockedMoviesQuery.isLoading && !blockedMoviesQuery.isError && !blockedMoviesQuery.data?.length && (
          <p className="text-xs text-muted-foreground">No movies are currently blocked.</p>
        )}
        <div className="space-y-2">
          {blockedMoviesQuery.data?.map((movie) => (
            <div key={movie.id} className="rounded-lg border border-destructive/30 bg-destructive/5 overflow-hidden">
              <div className="flex gap-3 p-3">
                <PosterThumb url={movie.poster_url} item={{ kind: 'movie', id: movie.id }} className="w-10 h-14 rounded object-cover shrink-0" fallback={<div className="w-10 h-14 rounded bg-muted flex items-center justify-center"><Film size={15} className="text-muted-foreground" /></div>} />
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-semibold truncate">{movie.name}{movie.year ? ` (${movie.year})` : ''}</p>
                  <p className="text-[11px] text-destructive">Blocked {movie.stream_blocked_at ? new Date(Number(movie.stream_blocked_at) * 1000).toLocaleString() : 'after all sources failed'}</p>
                  <div className="mt-2 space-y-1.5">
                    {movie.sources.map((source) => {
                      const ext = source.container_extension || 'mp4'
                      return (
                        <div key={source.source_id} className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs rounded border border-border/60 bg-card px-2 py-1.5">
                          <span className="font-medium">{source.provider_name}</span>
                          <span className="text-destructive">Failed {source.consecutive_failures}×</span>
                          {source.last_failed_at && <span className="text-muted-foreground">last {new Date(Number(source.last_failed_at) * 1000).toLocaleString()}</span>}
                          <span className="ml-auto flex items-center gap-1 text-primary">
                            <PlayButton
                              url={buildPreviewSourceUrl('movie', source.source_id, ext, xcCredentialsQuery.data)}
                              transcodedUrl={buildTranscodedPreviewSourceUrl('movie', source.source_id, xcCredentialsQuery.data)}
                              hlsUrl={buildHlsPreviewSourceUrl('movie', source.source_id, xcCredentialsQuery.data)}
                              title={`${movie.name} — ${source.provider_name}`}
                            />
                            <span className="text-[11px]">Test source</span>
                          </span>
                        </div>
                      )
                    })}
                  </div>
                  {!xcCredentialsQuery.data && <p className="mt-2 text-[11px] text-destructive">Add an enabled Connected Instance before testing a source.</p>}
                </div>
              </div>
            </div>
          ))}
        </div>
      </SectionCard>
      </>
      )}

      {activeTab === 'metadata' && (
      <>
      <SectionCard title="Metadata Review" description="Review titles needing metadata attention." icon={<Search size={14} />} collapsible={false}>
        <p className="text-xs text-muted-foreground">
          Review active titles missing a usable TMDB identity or compare same-title items that may already exist in the catalog.
        </p>
        <div className="flex items-center gap-1.5 pt-1">
          <Button size="sm" variant={metadataReviewView === 'identity' ? 'default' : 'outline'} onClick={() => { setMetadataReviewView('identity'); setMetadataSelected(new Set()) }}>Missing identity</Button>
          <Button size="sm" variant={metadataReviewView === 'matches' ? 'default' : 'outline'} onClick={() => { setMetadataReviewView('matches'); setMetadataSelected(new Set()) }}>Existing matches</Button>
          <Button
            size="sm"
            variant={metadataContentType === 'movie' ? 'default' : 'outline'}
            onClick={() => { setMetadataContentType('movie'); setMetadataSelected(new Set()) }}
          >
            Movies{metadataReviewView === 'matches' ? '' : ` (${metadataHideAdult ? metadataReviewQuery.data?.movies.filter((item) => !item.is_adult).length ?? 0 : metadataReviewQuery.data?.movies.length ?? 0})`}
          </Button>
          <Button
            size="sm"
            variant={metadataContentType === 'series' ? 'default' : 'outline'}
            onClick={() => { setMetadataContentType('series'); setMetadataSelected(new Set()) }}
          >
            TV Shows{metadataReviewView === 'matches' ? '' : ` (${metadataHideAdult ? metadataReviewQuery.data?.series.filter((item) => !item.is_adult).length ?? 0 : metadataReviewQuery.data?.series.length ?? 0})`}
          </Button>
          {metadataReviewView === 'identity' && <Button size="sm" variant="outline" disabled={metadataReviewQuery.isFetching} onClick={() => metadataReviewQuery.refetch()}>
            {metadataReviewQuery.isFetching ? <Loader2 size={12} className="animate-spin" /> : <RefreshCw size={12} />}
            <span className="ml-1">Refresh</span>
          </Button>}
        </div>
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground rounded border border-border/60 bg-muted/20 px-2.5 py-2">
          <span><strong className="text-foreground">Missing identity:</strong> no usable TMDB ID, with or without a year, or an ambiguous year held for review. A same-title row elsewhere is only a candidate until the year/identity is safe to copy.</span>
        </div>
        <label className="flex items-center gap-2 text-xs text-muted-foreground cursor-pointer">
          <input
            type="checkbox"
            checked={metadataHideAdult}
            onChange={(e) => { setMetadataHideAdult(e.target.checked); setMetadataSelected(new Set()) }}
          />
          Hide adult titles
          {metadataHideAdult && <span>({filteredMetadataItems.length} of {metadataItems.length})</span>}
        </label>
        {metadataReviewView === 'matches' ? <PossibleMetadataMatches contentType={metadataContentType} hideAdult={metadataHideAdult} /> : <>
        {metadataReviewQuery.isLoading && <p className="text-xs text-muted-foreground">Loading review queue…</p>}
        {metadataReviewQuery.isError && <p className="text-xs text-destructive">Could not load the metadata review queue.</p>}
        {metadataReviewQuery.data && (
          <>
            {filteredMetadataItems.length === 0 ? (
              <p className="text-xs text-muted-foreground pt-1">{metadataHideAdult ? 'No non-adult titles match this review queue.' : 'Clean — no active titles need identity review.'}</p>
            ) : (
              <>
                <div className="flex items-center gap-2 flex-wrap rounded border border-primary/30 bg-primary/5 px-2 py-1.5 text-xs">
                  <button
                    className="text-primary hover:underline"
                    onClick={() => setMetadataSelected(new Set(filteredMetadataItems.map((i) => i.id)))}
                  >
                    Select all
                  </button>
                  <button className="text-muted-foreground hover:underline" onClick={() => setMetadataSelected(new Set())}>Clear</button>
                  <span className="text-muted-foreground">{metadataSelected.size} selected</span>
                  <Button
                    size="sm" variant="outline" className="h-7 text-xs ml-auto text-destructive"
                    disabled={metadataSelected.size === 0 || archiveMetadata.isPending || metadataUserMerge.starting || !!metadataUserMerge.job?.running}
                    onClick={() => askConfirm(
                      `Archive ${metadataSelected.size} selected ${metadataContentType === 'movie' ? 'movie' : 'TV show'}${metadataSelected.size === 1 ? '' : 's'}? This removes them from categories and hides them from the active pool.`,
                      () => archiveMetadata.mutate(Array.from(metadataSelected)),
                    )}
                  >
                    {archiveMetadata.isPending ? <Loader2 size={11} className="animate-spin mr-1" /> : <Archive size={11} className="mr-1" />}
                    Archive selected
                  </Button>
                  <Button
                    size="sm" variant="outline" className="h-7 text-xs"
                    disabled={metadataSelected.size === 0 || metadataBulkAi.starting || !!metadataBulkAi.job?.running || metadataUserMerge.starting || !!metadataUserMerge.job?.running}
                    title="Searches TMDB for each selected title and applies a year + TMDB ID only when AI is highly confident. Other titles remain for manual review."
                    onClick={() => metadataBulkAi.start({ content_type: metadataContentType, ids: Array.from(metadataSelected) })}
                  >
                    {metadataBulkAi.starting || metadataBulkAi.job?.running ? <Loader2 size={11} className="animate-spin mr-1" /> : <Sparkles size={11} className="mr-1" />}
                    Resolve selected with AI ({metadataSelected.size})
                  </Button>
                  {metadataReviewView === 'identity' && <Button
                    size="sm" variant="outline" className="h-7 text-xs border-primary/50"
                    disabled={metadataSelected.size === 0 || metadataUserMerge.starting || !!metadataUserMerge.job?.running || metadataBulkAi.starting || !!metadataBulkAi.job?.running}
                    title="For each selected title, apply the TMDB result only when the filtered search returns exactly one candidate. Titles with no or multiple results stay unchanged."
                    onClick={() => askConfirm(
                      `User Merge will search ${metadataSelected.size} selected titles and apply the TMDB result only when exactly one candidate is found. Titles with no or multiple results will be skipped. Continue?`,
                      () => metadataUserMerge.start({ content_type: metadataContentType, ids: Array.from(metadataSelected) }),
                    )}
                  >
                    {metadataUserMerge.starting || metadataUserMerge.job?.running ? <Loader2 size={11} className="animate-spin mr-1" /> : <ArrowRightLeft size={11} className="mr-1" />}
                    User Merge ({metadataSelected.size})
                  </Button>}
                </div>
                {metadataBulkAi.startError && <p className="text-xs text-destructive">{metadataBulkAi.startError}</p>}
                {metadataBulkAi.job && <BulkAiJobSummary job={metadataBulkAi.job} labelFor={(r) => r.name ?? `#${r.id}`} />}
                {metadataUserMerge.startError && <p className="text-xs text-destructive">{metadataUserMerge.startError}</p>}
                {metadataUserMerge.progressError && <p className="text-xs text-destructive">{metadataUserMerge.progressError}</p>}
                {metadataUserMerge.job && <BulkAiJobSummary
                  job={metadataUserMerge.job}
                  labelFor={(r) => r.name ?? `#${r.id}`}
                  workingLabel="Applying user-approved matches"
                  completedLabel="merged/applied"
                  skipExplanation="User Merge applies only when the filtered TMDB search returns exactly one candidate; other titles remain unchanged."
                />}
                <ul className="divide-y divide-border/50">
                  {filteredMetadataItems.map((item) => (
                    <Fragment key={item.id}>
                      <li className="pt-1.5 -mb-1.5">
                        <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
                          <input
                            type="checkbox"
                            checked={metadataSelected.has(item.id)}
                            onChange={() => setMetadataSelected((selected) => {
                              const next = new Set(selected)
                              if (next.has(item.id)) next.delete(item.id); else next.add(item.id)
                              return next
                            })}
                          />
                          Select
                        </label>
                      </li>
                      <NeedsReviewRow contentType={metadataContentType} item={item} qc={qc} xcCredentials={xcCredentialsQuery.data} extraInvalidateKey="vod-metadata-review" />
                    </Fragment>
                  ))}
                </ul>
              </>
            )}
          </>
        )}
        </>}
      </SectionCard>
      <SectionCard title="Incorrect TMDB IDs" description="Review catalog items with TMDB lookups that need correction." icon={<Search size={14} />}>
        <p className="text-xs text-muted-foreground">
          Titles whose stored TMDB ID TMDB itself has confirmed no longer exists (a 404 on lookup) — different from
          Metadata Review above, which is for titles with no TMDB identity at all. Search TMDB and select the exact
          result to replace the bad ID.
        </p>
        <div className="flex items-center gap-1.5 pt-1">
          <Button
            size="sm"
            variant={tmdbFailuresContentType === 'movie' ? 'default' : 'outline'}
            onClick={() => { setTmdbFailuresContentType('movie'); setTmdbFailuresSelected(new Set()) }}
          >
            Movies{tmdbFailuresQuery.data?.movies.length ? ` (${tmdbFailuresQuery.data.movies.length})` : ''}
          </Button>
          <Button
            size="sm"
            variant={tmdbFailuresContentType === 'series' ? 'default' : 'outline'}
            onClick={() => { setTmdbFailuresContentType('series'); setTmdbFailuresSelected(new Set()) }}
          >
            TV Shows{tmdbFailuresQuery.data?.series.length ? ` (${tmdbFailuresQuery.data.series.length})` : ''}
          </Button>
          <Button size="sm" variant="outline" disabled={tmdbFailuresQuery.isFetching} onClick={() => tmdbFailuresQuery.refetch()}>
            {tmdbFailuresQuery.isFetching ? <Loader2 size={12} className="animate-spin" /> : <RefreshCw size={12} />}
            <span className="ml-1">Refresh</span>
          </Button>
        </div>
        {tmdbFailuresQuery.isLoading && <p className="text-xs text-muted-foreground">Loading review queue…</p>}
        {tmdbFailuresQuery.isError && <p className="text-xs text-destructive">Could not load the incorrect TMDB ID queue.</p>}
        {tmdbFailuresQuery.data && (
          <>
            {tmdbFailuresItems.length === 0 ? (
              <p className="text-xs text-muted-foreground pt-1">Clean — no stored TMDB IDs are currently confirmed invalid.</p>
            ) : (
              <>
                <div className="flex items-center gap-2 flex-wrap rounded border border-primary/30 bg-primary/5 px-2 py-1.5 text-xs">
                  <button
                    className="text-primary hover:underline"
                    onClick={() => setTmdbFailuresSelected(new Set(tmdbFailuresItems.map((i) => i.id)))}
                  >
                    Select all
                  </button>
                  <button className="text-muted-foreground hover:underline" onClick={() => setTmdbFailuresSelected(new Set())}>Clear</button>
                  <span className="text-muted-foreground">{tmdbFailuresSelected.size} selected</span>
                  <Button
                    size="sm" variant="outline" className="h-7 text-xs ml-auto"
                    disabled={tmdbFailuresSelected.size === 0 || tmdbFailuresBulkAi.starting || !!tmdbFailuresBulkAi.job?.running}
                    title="Searches TMDB for each selected title and replaces the invalid ID only when AI is highly confident."
                    onClick={() => tmdbFailuresBulkAi.start({ content_type: tmdbFailuresContentType, ids: Array.from(tmdbFailuresSelected) })}
                  >
                    {tmdbFailuresBulkAi.starting || tmdbFailuresBulkAi.job?.running ? <Loader2 size={11} className="animate-spin mr-1" /> : <Sparkles size={11} className="mr-1" />}
                    Resolve selected with AI ({tmdbFailuresSelected.size})
                  </Button>
                </div>
                {tmdbFailuresBulkAi.startError && <p className="text-xs text-destructive">{tmdbFailuresBulkAi.startError}</p>}
                {tmdbFailuresBulkAi.job && <BulkAiJobSummary job={tmdbFailuresBulkAi.job} labelFor={(r) => r.name ?? `#${r.id}`} />}
                <ul className="divide-y divide-border/50">
                  {tmdbFailuresItems.map((item) => (
                    <Fragment key={item.id}>
                      <li className="pt-1.5 -mb-1.5">
                        <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
                          <input
                            type="checkbox"
                            checked={tmdbFailuresSelected.has(item.id)}
                            onChange={() => setTmdbFailuresSelected((selected) => {
                              const next = new Set(selected)
                              if (next.has(item.id)) next.delete(item.id); else next.add(item.id)
                              return next
                            })}
                          />
                          Select
                        </label>
                      </li>
                      <NeedsReviewRow contentType={tmdbFailuresContentType} item={item} qc={qc} xcCredentials={xcCredentialsQuery.data} extraInvalidateKey="vod-tmdb-lookup-failures" />
                    </Fragment>
                  ))}
                </ul>
              </>
            )}
          </>
        )}
      </SectionCard>
      <SectionCard title="Suspect TMDB IDs" description="Placeholder IDs shared by unrelated titles." icon={<Search size={14} />}>
        <p className="text-xs text-muted-foreground">
          Some providers stamp one fake TMDB ID (like 999999) on hundreds of unrelated titles. Auto-merge ignores these IDs, so
          nothing is merged on them. Clearing an ID removes it from every listed title so they can be re-matched normally.
        </p>
        {(['movie', 'series'] as const).map((ct) => {
          const groups = (ct === 'movie' ? suspectTmdbQuery.data?.movies : suspectTmdbQuery.data?.series) ?? []
          return (
            <div key={ct} className="pt-2 space-y-1">
              <div className="flex items-center gap-2 text-xs font-medium">
                {ct === 'movie' ? 'Movies' : 'TV Shows'} <span className="text-muted-foreground">({groups.length} suspect ID{groups.length === 1 ? '' : 's'})</span>
                {groups.length > 1 && (
                  <Button size="sm" variant="outline" disabled={clearSuspectTmdb.isPending}
                    onClick={() => { if (window.confirm(`Clear all ${groups.length} suspect TMDB IDs on ${ct === 'movie' ? 'movies' : 'TV shows'}?`)) clearSuspectTmdb.mutate({ content_type: ct, tmdb_ids: groups.map((g) => g.tmdb_id) }) }}>
                    Clear all
                  </Button>
                )}
              </div>
              {groups.length === 0 && <p className="text-xs text-muted-foreground">None found.</p>}
              <ul className="space-y-1 text-xs">
                {groups.map((g) => (
                  <li key={g.tmdb_id} className="flex items-start justify-between gap-2 border-b border-border pb-1">
                    <span className="min-w-0">
                      <span className="font-mono">{g.tmdb_id}</span>{' '}
                      <span className="text-muted-foreground">
                        — {g.count.toLocaleString()} title{g.count === 1 ? '' : 's'} · {g.reason === 'placeholder' ? 'placeholder ID' : 'many unrelated titles'}
                      </span>
                      <span className="block text-muted-foreground truncate">
                        e.g. {g.sample.slice(0, 4).map((i) => i.name).join(', ')}{g.count > 4 ? '…' : ''}
                      </span>
                    </span>
                    <Button size="sm" variant="outline" disabled={clearSuspectTmdb.isPending}
                      onClick={() => { if (window.confirm(`Clear TMDB ID ${g.tmdb_id} from ${g.count} title(s)?`)) clearSuspectTmdb.mutate({ content_type: ct, tmdb_ids: [g.tmdb_id] }) }}>
                      Clear ID
                    </Button>
                  </li>
                ))}
              </ul>
            </div>
          )
        })}
      </SectionCard>
      </>
      )}

      {activeTab === 'curation' && (
      <>
      <SectionCard title="Rich Metadata (posters, genre, cast)" description="Fetch poster, genre, description, and cast details in the background." icon={<Sparkles size={14} />}>
        <div className="flex items-center gap-1.5">
          <Button size="sm" disabled={!!enrichProgress?.running || startBulkEnrich.isPending} onClick={() => startBulkEnrich.mutate(false)}>
            {enrichProgress?.running ? <Loader2 size={12} className="animate-spin mr-1" /> : <Sparkles size={12} className="mr-1" />}
            {enrichProgress?.running ? 'Enriching…' : 'Bulk Enrich All'}
          </Button>
          <Button
            size="sm" variant="outline" disabled={!!enrichProgress?.running || startBulkEnrich.isPending}
            title="Re-fetches every movie/series from its provider even if it was already enriched -- use this once after an update adds new captured fields (e.g. rating, release date, bitrate), so existing items backfill them right away instead of waiting out the normal freshness window."
            onClick={() => askConfirm('Re-enrich the ENTIRE pool from scratch, ignoring the normal freshness window? This re-fetches every movie/series from its provider, not just what changed.', () => startBulkEnrich.mutate(true))}
          >
            <RefreshCw size={12} className="mr-1" /> Force Re-Enrich All
          </Button>
          {enrichProgress && !enrichProgress.running && enrichProgress.started_at && enrichProgress.finished_at && (
            <span className="text-xs text-muted-foreground">took {Math.round(enrichProgress.finished_at - enrichProgress.started_at)}s</span>
          )}
        </div>
        {enrichProgress && enrichProgress.running && enrichProgress.providers_backing_off.length > 0 && (
          <p className="text-xs text-amber-500">
            Backing off {enrichProgress.providers_backing_off.map((b) => {
              const name = providersQuery.data?.find((p) => p.id === b.provider_id)?.name ?? `provider ${b.provider_id}`
              return `${name} (~${Math.ceil(b.seconds_remaining)}s)`
            }).join(', ')} — it looked rate-limited/blocked, so requests to it are paused rather than retried immediately. Already-enriched items are unaffected; skipped ones are retried automatically once the pause ends.
          </p>
        )}
        {enrichProgress && enrichProgress.running && enrichProgress.providers_throttled.length > 0 && (
          <p className="text-xs text-muted-foreground">
            Running at reduced concurrency for {enrichProgress.providers_throttled.map((t) => {
              const name = providersQuery.data?.find((p) => p.id === t.provider_id)?.name ?? `provider ${t.provider_id}`
              return `${name} (${t.concurrency}/${t.max_concurrency})`
            }).join(', ')} after recent errors — eases back up automatically as requests keep succeeding.
          </p>
        )}
        {enrichProgress && (enrichProgress.running || enrichProgress.finished_at) && (
          <div className="space-y-1.5">
            {(() => {
              // Real bug found live: unclamped, so movies_done could exceed
              // the movies_total snapshot taken when the run started (new
              // items land mid-run on a real catalog that's still importing/
              // syncing) and read "101%" -- same Math.min(100, ...) guard
              // the playback-progress bar already uses elsewhere.
              const mPct = enrichProgress.movies_total ? Math.min(100, Math.round((enrichProgress.movies_done / enrichProgress.movies_total) * 100)) : 100
              const sPct = enrichProgress.series_total ? Math.min(100, Math.round((enrichProgress.series_done / enrichProgress.series_total) * 100)) : 100
              return (
                <>
                  <div>
                    <div className="flex items-center justify-between text-[11px] text-muted-foreground mb-0.5">
                      <span>Movies</span>
                      <span className="tabular-nums">{enrichProgress.movies_done.toLocaleString()} / {enrichProgress.movies_total.toLocaleString()}{enrichProgress.movies_errors > 0 && ` (${enrichProgress.movies_errors} errors)`}{enrichProgress.movies_backoff_skipped > 0 && ` (${enrichProgress.movies_backoff_skipped} paused for backoff)`}</span>
                    </div>
                    <div className="h-1.5 rounded-full bg-secondary overflow-hidden"><div className="h-full bg-primary" style={{ width: `${mPct}%` }} /></div>
                  </div>
                  <div>
                    <div className="flex items-center justify-between text-[11px] text-muted-foreground mb-0.5">
                      <span>Series</span>
                      <span className="tabular-nums">{enrichProgress.series_done.toLocaleString()} / {enrichProgress.series_total.toLocaleString()}{enrichProgress.series_errors > 0 && ` (${enrichProgress.series_errors} errors)`}{enrichProgress.series_backoff_skipped > 0 && ` (${enrichProgress.series_backoff_skipped} paused for backoff)`}</span>
                    </div>
                    <div className="h-1.5 rounded-full bg-secondary overflow-hidden"><div className="h-full bg-primary" style={{ width: `${sPct}%` }} /></div>
                  </div>
                </>
              )
            })()}
          </div>
        )}
      </SectionCard>
      <SectionCard title="Episode discovery" description="Fetch missing provider episode listings on the separate trickle schedule. Catalog enrichment does not make these provider requests." icon={<List size={14} />}>
        <div className="flex items-center gap-2">
          {episodeDiscovery?.running ? (
            <Button size="sm" variant="outline" disabled={cancelEpisodeDiscovery.isPending} onClick={() => cancelEpisodeDiscovery.mutate()}>
              Cancel episode discovery
            </Button>
          ) : <span className="text-xs text-muted-foreground">Waiting for the next scheduled tick.</span>}
          {episodeDiscovery?.finished_at && !episodeDiscovery.running && (
            <span className="text-xs text-muted-foreground">{episodeDiscovery.cancelled ? 'Stopped' : 'Last tick complete'}</span>
          )}
        </div>
        {episodeDiscovery && (episodeDiscovery.running || episodeDiscovery.finished_at) && (() => {
          const pct = episodeDiscovery.series_sources_total
            ? Math.min(100, Math.round(episodeDiscovery.series_sources_done / episodeDiscovery.series_sources_total * 100)) : 100
          return (
            <div className="mt-2 space-y-1">
              <div className="flex justify-between text-[11px] text-muted-foreground">
                <span>{episodeDiscovery.running ? 'Discovering provider episodes' : 'Last tick'}</span>
                <span className="tabular-nums">
                  {episodeDiscovery.series_sources_done.toLocaleString()} / {episodeDiscovery.series_sources_total.toLocaleString()} sources
                  {episodeDiscovery.series_errors ? ` · ${episodeDiscovery.series_errors} errors` : ''}
                  {episodeDiscovery.series_backoff_skipped ? ` · ${episodeDiscovery.series_backoff_skipped} paused (provider backoff)` : ''}
                </span>
              </div>
              <div className="h-1.5 rounded-full bg-secondary overflow-hidden"><div className="h-full bg-cyan-500" style={{ width: `${pct}%` }} /></div>
            </div>
          )
        })()}
      </SectionCard>
      <SectionCard title="Sync History" description="Review what each provider import added or changed. Deleting a report never changes your catalog." icon={<List size={14} />}>
        <div className="flex items-center gap-2">
          <Button size="sm" variant="outline" disabled={!syncHistorySelected.size || deleteSyncHistory.isPending}
            onClick={() => askConfirm(`Delete ${syncHistorySelected.size} sync report${syncHistorySelected.size === 1 ? '' : 's'}? Catalog content will not be changed.`, () => deleteSyncHistory.mutate(Array.from(syncHistorySelected)))}>
            {deleteSyncHistory.isPending ? <Loader2 size={12} className="animate-spin mr-1" /> : <Trash2 size={12} className="mr-1" />}Delete selected reports
          </Button>
          <span className="text-xs text-muted-foreground">{syncHistorySelected.size} selected</span>
        </div>
        <div className="overflow-x-auto rounded border border-border/60">
          <table className="w-full text-xs">
            <thead className="text-left text-muted-foreground bg-muted/20">
              <tr>
                <th className="p-2 w-8">
                  <input type="checkbox" title="Select all reports" aria-label="Select all reports" disabled={!syncHistoryQuery.data?.length}
                    checked={!!syncHistoryQuery.data?.length && syncHistoryQuery.data.every((run) => syncHistorySelected.has(run.id))}
                    onChange={(event) => setSyncHistorySelected(event.target.checked ? new Set((syncHistoryQuery.data ?? []).map((run) => run.id)) : new Set())} />
                </th>
                <th className="p-2">Run</th><th className="p-2">Provider</th><th className="p-2">Status</th><th className="p-2">Changes</th><th className="p-2">Duration</th>
              </tr>
            </thead>
            <tbody>
              {(syncHistoryQuery.data ?? []).map((run) => (
                <Fragment key={run.id}>
                  <tr className="border-t border-border/40 hover:bg-muted/10">
                    <td className="p-2">
                      <input type="checkbox" aria-label={`Select report ${run.id}`} checked={syncHistorySelected.has(run.id)}
                        onChange={() => setSyncHistorySelected((current) => { const next = new Set(current); if (next.has(run.id)) next.delete(run.id); else next.add(run.id); return next })} />
                    </td>
                    <td className="p-2">
                      <button className="text-primary hover:underline" onClick={() => setSyncHistoryOpen(syncHistoryOpen === run.id ? null : run.id)}>
                        {new Date(Number(run.queued_at) * 1000).toLocaleString()}
                      </button>
                    </td>
                    <td className="p-2">{run.provider_name}</td>
                    <td className="p-2">{run.status}</td>
                    <td className="p-2 tabular-nums">{run.event_count}</td>
                    <td className="p-2 tabular-nums">
                      <span>{syncDuration(run.import_started_at, run.ready_at ?? run.import_finished_at)}</span>
                      {run.enrichment_started_at && run.enrichment_finished_at && (
                        <span className="block text-[10px] text-muted-foreground">enrich {syncDuration(run.enrichment_started_at, run.enrichment_finished_at)}</span>
                      )}
                    </td>
                  </tr>
                  {syncHistoryOpen === run.id && (
                    <tr className="border-t border-border/20 bg-muted/5">
                      <td colSpan={6} className="p-3">
                        {syncHistoryDetailQuery.isLoading ? <span className="text-muted-foreground">Loading report…</span>
                          : syncHistoryDetailQuery.isError ? <span className="text-destructive">Could not load this report. Refresh and try again.</span>
                          : syncHistoryDetailQuery.data && (() => {
                            const detail = syncHistoryDetailQuery.data
                            const summaryEntries = Object.entries(detail.summary ?? {}).filter(([key, value]) => !['provider', 'catalog_changed', 'post_import_enrichment_queued'].includes(key) && typeof value !== 'object' && value !== null)
                            const events = detail.events ?? []
                            const movieEvents = events.filter((event) => event.content_type === 'movie')
                            const seriesEvents = events.filter((event) => event.content_type === 'series')
                            const visibleEvents = syncHistoryEventTab === 'movie' ? movieEvents : seriesEvents
                            return (
                              <div className="space-y-3">
                                {detail.error && <div className="text-destructive">Import failed: {detail.error}</div>}
                                <div className="grid gap-2 sm:grid-cols-2">
                                  {[
                                    ['Total', syncDuration(detail.import_started_at, detail.ready_at ?? detail.import_finished_at)],
                                    ['Import', syncDuration(detail.import_started_at, detail.import_finished_at)],
                                  ].map(([label, value]) => (
                                    <div key={label} className="rounded border border-border/50 bg-background/40 px-2 py-1.5">
                                      <div className="text-[10px] uppercase tracking-wide text-muted-foreground">{label}</div>
                                      <div className="font-semibold tabular-nums">{value}</div>
                                    </div>
                                  ))}
                                </div>
                                <div className="rounded border border-border/50 bg-background/30 p-2">
                                  <div className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">What this run did</div>
                                  {summaryEntries.length ? (
                                    <div className="grid gap-x-4 gap-y-1 sm:grid-cols-3">
                                      {summaryEntries.map(([key, value]) => (
                                        <div key={key} className="flex justify-between gap-2"><span className="text-muted-foreground">{syncLabel(key)}</span><span className="font-medium tabular-nums">{String(value)}</span></div>
                                      ))}
                                    </div>
                                  ) : <div className="text-muted-foreground">No summary counters were recorded.</div>}
                                </div>
                                <div className="space-y-1.5">
                                  <div className="text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">Catalog changes</div>
                                  <div className="flex items-center gap-1 border-b border-border/50">
                                    {([['movie', 'Movies', movieEvents.length], ['series', 'Series', seriesEvents.length]] as const).map(([tab, label, count]) => (
                                      <button key={tab} type="button"
                                        className={`border-b-2 px-2.5 py-1.5 text-xs font-medium transition-colors ${syncHistoryEventTab === tab ? 'border-primary text-foreground' : 'border-transparent text-muted-foreground hover:text-foreground'}`}
                                        onClick={() => setSyncHistoryEventTab(tab)}>
                                        {label} <span className="ml-1 tabular-nums text-[10px]">{count.toLocaleString()}</span>
                                      </button>
                                    ))}
                                  </div>
                                  {visibleEvents.length ? (
                                    <ul className="max-h-80 space-y-1.5 overflow-y-auto">
                                      {visibleEvents.map((event) => (
                                        <li key={event.id} className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded border border-border/40 bg-background/25 px-2 py-1.5">
                                          <span className="font-medium">{event.title}{event.year ? ` (${event.year})` : ''}</span>
                                          <span className="text-cyan-300">{syncLabel(event.action)}</span>
                                          <span className="text-muted-foreground">{syncEventDescription(event)}</span>
                                          <Button size="sm" variant="ghost" className="ml-auto h-6 px-1.5 text-[10px]" onClick={() => setActiveTab(event.content_type === 'movie' ? 'movies' : 'series')}>
                                            Open {event.content_type === 'movie' ? 'Movies' : 'TV Shows'}
                                          </Button>
                                        </li>
                                      ))}
                                    </ul>
                                  ) : <div className="rounded border border-dashed border-border/60 p-2 text-muted-foreground">No {syncHistoryEventTab === 'movie' ? 'movie' : 'series'} cards changed in this run.</div>}
                                </div>
                              </div>
                            )
                          })()}
                      </td>
                    </tr>
                  )}
                </Fragment>
              ))}
              {!syncHistoryQuery.data?.length && <tr><td colSpan={6} className="p-3 text-muted-foreground">No sync reports yet.</td></tr>}
            </tbody>
          </table>
        </div>
      </SectionCard>
      </>
      )}

      {activeTab === 'config' && (
      <>
      <AirDateBackfillCard />
      <SectionCard title="Title & Metadata Rules" description="Control automatic title cleanup and metadata behavior." icon={<Zap size={14} />}>
        <p className="text-xs text-muted-foreground">
          Find/replace applied to imported text, e.g. stripping a provider's own quality-tier prefix ("4K: Movie" → "Movie").
          Matches plain text by default (safest for the common case — a stray regex character like "|" can't accidentally
          mean something else); check "Regex" for pattern matching. Runs automatically on new imports/enrichment; use
          "Apply to pool" to re-run against everything already imported.
        </p>
        <ul className="text-xs space-y-1">
          {metadataRulesQuery.data?.map((r) => (
            <li key={r.id} className={`flex items-center justify-between gap-2 ${!r.is_active ? 'opacity-50' : ''}`}>
              <span className="font-mono">
                [{r.content_type}] {r.field}: {r.is_regex ? `/${r.pattern}/` : `"${r.pattern}"`} → "{r.replacement}"
              </span>
              <span className="flex items-center gap-1.5 shrink-0">
                <button
                  className="text-muted-foreground hover:text-foreground"
                  title={r.is_active ? 'Disable rule' : 'Enable rule'}
                  onClick={() => toggleRuleActive.mutate({ id: r.id, active: !r.is_active })}
                >
                  {r.is_active ? 'On' : 'Off'}
                </button>
                <button className="text-muted-foreground hover:text-destructive" title="Delete rule" onClick={() => deleteRule.mutate(r.id)}>
                  <Trash2 size={12} />
                </button>
              </span>
            </li>
          ))}
        </ul>
        <div className="flex flex-wrap items-center gap-1.5 pt-1">
          <select className={inputCls()} value={ruleForm.content_type} onChange={(e) => setRuleForm({ ...ruleForm, content_type: e.target.value as typeof ruleForm.content_type })}>
            <option value="both">Movies & Series</option>
            <option value="movie">Movies only</option>
            <option value="series">Series only</option>
          </select>
          <select className={inputCls()} value={ruleForm.field} onChange={(e) => setRuleForm({ ...ruleForm, field: e.target.value as typeof ruleForm.field })}>
            {REWRITABLE_FIELDS.map((f) => <option key={f} value={f}>{f}</option>)}
          </select>
          <input
            className={inputCls('w-40')}
            placeholder={ruleForm.is_regex ? 'regex pattern, e.g. ^4K:\\s*' : 'text to find, e.g. EN| '}
            value={ruleForm.pattern}
            onChange={(e) => setRuleForm({ ...ruleForm, pattern: e.target.value })}
          />
          <input className={inputCls('w-24')} placeholder="replacement" value={ruleForm.replacement} onChange={(e) => setRuleForm({ ...ruleForm, replacement: e.target.value })} />
          <label className="flex items-center gap-1 text-xs text-muted-foreground cursor-pointer">
            <input type="checkbox" checked={ruleForm.is_regex} onChange={(e) => setRuleForm({ ...ruleForm, is_regex: e.target.checked })} />
            Regex
          </label>
          <Button size="sm" disabled={!ruleForm.pattern || addRule.isPending} onClick={() => addRule.mutate()}>
            <Plus size={12} className="mr-1" /> Add rule
          </Button>
        </div>
        {ruleForm.pattern.trim() && (
          <p className="text-xs text-muted-foreground">
            {rulePreviewQuery.isFetching
              ? 'Checking against the pool…'
              : rulePreviewQuery.data
                ? (
                    <>
                      Would match <span className="font-medium text-foreground">{rulePreviewQuery.data.match_count}</span> of {rulePreviewQuery.data.total_pool} items.
                      {!!rulePreviewQuery.data.samples.length && (
                        <span className="block font-mono mt-0.5">
                          {rulePreviewQuery.data.samples.slice(0, 3).map((s) => `"${s.before}" → "${s.after}"`).join('  ·  ')}
                        </span>
                      )}
                    </>
                  )
                : null}
          </p>
        )}
        <div className="flex items-center gap-1.5">
          <Button size="sm" variant="outline" disabled={applyRules.isPending} onClick={() => applyRules.mutate({ contentType: 'movie', force: false })}>Apply to movie pool</Button>
          <Button size="sm" variant="outline" disabled={applyRules.isPending} onClick={() => applyRules.mutate({ contentType: 'series', force: false })}>Apply to series pool</Button>
          {applyRulesResult && <span className="text-xs text-muted-foreground">{applyRulesResult}</span>}
        </div>
      </SectionCard>
      </>
      )}

      {activeTab === 'providers' && (
      <>
      <SectionCard title="Providers" description="Manage provider accounts, limits, and catalog access." icon={<RefreshCw size={14} />}>
        <p className="text-sm text-muted-foreground">
          Every catalog source feeding the pool -- Xtream Codes, Plex, Emby, Jellyfin, or a folder of your own files (local, SMB or NFS mount). (DVR is enabled per Dispatcharr
          connection in Configuration, not added here.)
        </p>
        <div className="overflow-x-auto rounded-xl border border-border">
        <table className="w-full text-xs min-w-[1100px]">
          <thead>
            <tr className="text-muted-foreground text-left bg-secondary/50">
              <th className="py-2.5 px-2 font-bold text-[10.5px] uppercase tracking-wide">Name</th>
              <th className="py-2.5 px-2 font-bold text-[10.5px] uppercase tracking-wide">Base URL</th>
              <th className="py-2.5 px-2 font-bold text-[10.5px] uppercase tracking-wide" title="Imported (in the pool) / the provider's own reported total, as of its last import pass — a gap between them can mean items are stuck (Needs Review, blank names) or the provider's list changed since. XC providers only; Plex/Emby import differently and don't report this.">Movies (Imported / Provider)</th>
              <th className="py-2.5 px-2 font-bold text-[10.5px] uppercase tracking-wide" title="Distinct series this provider carries (episodes are fetched later by enrichment). Imported (in the pool) / the provider's own reported total, as of its last import pass — XC providers only.">Series (Imported / Provider)</th>
              <th className="py-2.5 px-2 font-bold text-[10.5px] uppercase tracking-wide" title="Total episode files from this provider — a different number than Series by design (one series can have many episodes)">Episodes</th>
              <th className="py-2.5 px-2 font-bold text-[10.5px] uppercase tracking-wide" title="Higher number wins when multiple providers carry the same title">Priority</th>
              <th className="py-2.5 px-2 font-bold text-[10.5px] uppercase tracking-wide">Max Streams</th>
              <th className="py-2.5 px-2 font-bold text-[10.5px] uppercase tracking-wide" title="How many Dispatcharr connections have a synced profile for this provider">Synced</th>
              <th className="py-2.5 px-2 font-bold text-[10.5px] uppercase tracking-wide" title="Real total connection cap for this provider, shared across every linked live-TV account (on any Dispatcharr instance) plus our own VOD usage — VOD will fail over to the next provider instead of exceeding it. If another provider entry has the exact same username/password (e.g. a '5x1' account split into separate rows, one per real login), their usage is pooled together automatically, mirroring how Dispatcharr itself treats a shared login.">Shared Limit / Live Accounts</th>
              <th className="py-2.5 px-2 font-bold text-[10.5px] uppercase tracking-wide" title="Multiple real logins nested under this one provider entry (Dispatcharr M3U-profile parity) — each with its own connection limit, no combined total. Playback tries each in order, failing over to the next when one's full, same as Dispatcharr itself.">Sub-accounts</th>
              <th className="py-2.5 px-2 font-bold text-[10.5px] uppercase tracking-wide" title="Most providers work fine with the default browser User-Agent. Only set this if one blocks even that.">User-Agent Override</th>
              <th className="py-2.5 px-2 font-bold text-[10.5px] uppercase tracking-wide"></th>
            </tr>
          </thead>
          <tbody>
            {providersQuery.data?.filter((p) => p.provider_type !== 'dispatcharr_dvr').map((p) => (
              <tr key={p.id} className={`border-t border-border hover:bg-secondary/30 transition-colors ${!p.is_active ? 'opacity-50' : ''}`}>
                <td className="py-2 px-2">
                  <span className="flex items-center gap-1.5 flex-wrap">
                    <input
                      className={inputCls('w-24')}
                      defaultValue={p.name}
                      key={p.name}
                      title="Rename provider"
                      onBlur={(e) => {
                        const v = e.target.value.trim()
                        if (v && v !== p.name) setProviderName.mutate({ id: p.id, name: v })
                      }}
                    />
                    {p.provider_type !== 'xc' && (
                      <Chip>
                        {PROVIDER_TYPE_LABELS[p.provider_type]}
                        {p.provider_type === 'library' && p.library_backend !== 'local' && ` (${p.library_backend})`}
                      </Chip>
                    )}
                    <StatusPill tone={p.is_active ? 'success' : 'destructive'} label={p.is_active ? 'Active' : 'Inactive'} />
                  </span>
                </td>
                <td className="py-1 pr-2">
                  <input
                    className={inputCls('w-40')}
                    defaultValue={p.base_url}
                    key={p.base_url}
                    title="Base URL"
                    onBlur={(e) => {
                      const v = e.target.value.trim()
                      if (v && v !== p.base_url) setProviderBaseUrl.mutate({ id: p.id, base_url: v })
                    }}
                  />
                </td>
                <td className="py-1 pr-2 text-muted-foreground">
                  {p.movie_count.toLocaleString()}{p.last_movie_provider_total != null && ` / ${p.last_movie_provider_total.toLocaleString()}`}
                </td>
                <td className="py-1 pr-2 text-muted-foreground">
                  {p.series_count.toLocaleString()}{p.last_series_provider_total != null && ` / ${p.last_series_provider_total.toLocaleString()}`}
                </td>
                <td className="py-1 pr-2 text-muted-foreground">{p.episode_count.toLocaleString()}</td>
                <td className="py-1 pr-2">
                  <input
                    className={inputCls('w-14')}
                    type="number"
                    defaultValue={p.priority}
                    key={p.priority}
                    onBlur={(e) => {
                      const v = Number(e.target.value) || 0
                      if (v !== p.priority) setProviderPriority.mutate({ id: p.id, priority: v })
                    }}
                  />
                </td>
                <td className="py-1 pr-2">
                  <input
                    className={inputCls('w-14')}
                    type="number"
                    title="Max streams (0 = unlimited)"
                    defaultValue={p.max_streams}
                    key={p.max_streams}
                    onBlur={(e) => {
                      const v = Number(e.target.value) || 0
                      if (v !== p.max_streams) setProviderMaxStreams.mutate({ id: p.id, max_streams: v })
                    }}
                  />
                </td>
                <td className="py-1 pr-2 text-muted-foreground">{p.synced_connection_count || '—'}</td>
                <td className="py-1 pr-2">
                  <span className="flex items-center gap-1.5">
                    <input
                      className={inputCls('w-14')}
                      type="number"
                      placeholder="limit"
                      title="Real total connection cap for this provider, shared across every linked live-TV account plus our own VOD usage. Pooled automatically with any other provider entry sharing the exact same username/password."
                      defaultValue={p.shared_connection_limit ?? ''}
                      key={`limit-${p.shared_connection_limit}`}
                      onBlur={(e) => {
                        const v = Number(e.target.value) || 0
                        if (v !== (p.shared_connection_limit ?? 0)) setProviderSharedLimit.mutate({ id: p.id, shared_connection_limit: v })
                      }}
                    />
                    <button
                      className="text-muted-foreground hover:text-foreground underline decoration-dotted"
                      onClick={() => setExpandedLiveAccountsProviderId(expandedLiveAccountsProviderId === p.id ? null : p.id)}
                    >
                      {p.live_account_count} live acct{p.live_account_count === 1 ? '' : 's'}
                    </button>
                  </span>
                  {expandedLiveAccountsProviderId === p.id && (
                    <div className="mt-1 p-1.5 border border-border rounded space-y-1">
                      {providerLiveAccountsQuery.data?.map((la) => (
                        <div key={la.id} className="flex items-center gap-1.5">
                          <span>
                            {la.connection_label}: acct #{la.dispatcharr_account_id}
                            {la.dispatcharr_profile_id != null && <> · profile #{la.dispatcharr_profile_id}</>}
                          </span>
                          <button className="text-muted-foreground hover:text-destructive" onClick={() => removeProviderLiveAccount.mutate(la.id)}>
                            <X size={10} />
                          </button>
                        </div>
                      ))}
                      <div className="flex items-center gap-1">
                        <select
                          className={inputCls('w-24')}
                          value={newLiveAccountConnId}
                          onChange={(e) => { setNewLiveAccountConnId(e.target.value); setNewLiveAccountProfileId('') }}
                        >
                          <option value="">connection…</option>
                          {dispatcharrConnectionsQuery.data?.map((c) => <option key={c.id} value={c.id}>{c.label}</option>)}
                        </select>
                        <input
                          className={inputCls('w-16')} type="number" placeholder="acct id" value={newLiveAccountAcctId}
                          onChange={(e) => { setNewLiveAccountAcctId(e.target.value); setNewLiveAccountProfileId('') }}
                        />
                        <select
                          className={inputCls('w-32')}
                          value={newLiveAccountProfileId}
                          onChange={(e) => setNewLiveAccountProfileId(e.target.value)}
                          disabled={!accountProfilesQuery.data?.length}
                          title="Optional -- scope this link to ONE Dispatcharr profile instead of the whole account. Needed when this account actually bundles several separate real logins as distinct profiles; leave unset for the common case of one login shared across the whole account."
                        >
                          <option value="">
                            {accountProfilesQuery.isFetching ? 'loading profiles…' : accountProfilesQuery.data?.length ? 'whole account (all profiles)' : 'no profiles found'}
                          </option>
                          {accountProfilesQuery.data?.map((prof) => (
                            <option key={prof.id} value={prof.id}>{prof.name} (#{prof.id})</option>
                          ))}
                        </select>
                        <Button
                          size="sm"
                          disabled={!newLiveAccountConnId || !newLiveAccountAcctId || setProviderLiveAccount.isPending}
                          onClick={() => setProviderLiveAccount.mutate({
                            providerId: p.id, connectionId: Number(newLiveAccountConnId), accountId: Number(newLiveAccountAcctId),
                            profileId: newLiveAccountProfileId ? Number(newLiveAccountProfileId) : null,
                          })}
                        >
                          Add
                        </Button>
                      </div>
                    </div>
                  )}
                </td>
                <td className="py-1 pr-2 align-top">
                  <button
                    className="text-muted-foreground hover:text-foreground underline decoration-dotted"
                    onClick={() => setExpandedSubAccountsProviderId(expandedSubAccountsProviderId === p.id ? null : p.id)}
                  >
                    {p.sub_account_count} sub-acct{p.sub_account_count === 1 ? '' : 's'}
                  </button>
                  {expandedSubAccountsProviderId === p.id && (
                    <div className="mt-1 p-1.5 border border-border rounded space-y-1 w-64">
                      {providerSubAccountsQuery.data?.map((sa) => (
                        <div key={sa.id} className="flex items-center gap-1 text-xs">
                          <span className="flex-1 truncate" title={`${sa.username}`}>
                            {sa.label} ({sa.username}) · {sa.max_streams || '∞'}
                          </span>
                          <button
                            className={sa.is_active ? 'text-muted-foreground hover:text-foreground' : 'text-destructive'}
                            title={sa.is_active ? 'Active -- click to disable' : 'Disabled -- click to enable'}
                            onClick={() => updateProviderSubAccount.mutate({ id: sa.id, is_active: !sa.is_active })}
                          >
                            {sa.is_active ? 'on' : 'off'}
                          </button>
                          <button className="text-muted-foreground hover:text-destructive" onClick={() => deleteProviderSubAccount.mutate(sa.id)}>
                            <X size={10} />
                          </button>
                        </div>
                      ))}
                      <div className="space-y-1">
                        <input className={inputCls('w-full')} placeholder="Label" value={newSubAccountLabel} onChange={(e) => setNewSubAccountLabel(e.target.value)} />
                        <input className={inputCls('w-full')} placeholder="Username" value={newSubAccountUsername} onChange={(e) => setNewSubAccountUsername(e.target.value)} />
                        <input className={inputCls('w-full')} placeholder="Password" type="password" value={newSubAccountPassword} onChange={(e) => setNewSubAccountPassword(e.target.value)} />
                        <div className="flex items-center gap-1">
                          <input
                            className={inputCls('flex-1')} type="number" placeholder="max streams (0=∞)"
                            value={newSubAccountMaxStreams} onChange={(e) => setNewSubAccountMaxStreams(e.target.value)}
                          />
                          <Button
                            size="sm"
                            disabled={!newSubAccountLabel || !newSubAccountUsername || !newSubAccountPassword || createProviderSubAccount.isPending}
                            onClick={() => createProviderSubAccount.mutate({
                              providerId: p.id, label: newSubAccountLabel, username: newSubAccountUsername,
                              password: newSubAccountPassword, maxStreams: Number(newSubAccountMaxStreams) || 0,
                            })}
                          >
                            Add
                          </Button>
                        </div>
                      </div>
                    </div>
                  )}
                </td>
                <td className="py-1 pr-2">
                  <input
                    className={inputCls('w-32')}
                    placeholder="default"
                    defaultValue={p.custom_user_agent ?? ''}
                    key={p.custom_user_agent}
                    title="Overrides the default browser User-Agent for this provider only"
                    onBlur={(e) => {
                      const v = e.target.value.trim()
                      if (v !== (p.custom_user_agent ?? '')) setProviderUserAgent.mutate({ id: p.id, custom_user_agent: v })
                    }}
                  />
                  <ProviderDownloadLimits key={`${p.id}-${p.download_speed_limit_mbps}-${p.download_max_concurrent}-${p.download_pause_seconds}`} provider={p} />
                </td>
                <td className="py-1 flex items-center gap-1.5">
                  {p.provider_type !== 'library' && (
                    <Button size="sm" variant="outline" disabled={syncProvider.isPending} onClick={() => syncProvider.mutate(p.id)}>
                      Sync
                    </Button>
                  )}
                  <Button size="sm" variant="outline" disabled={importingId === p.id} onClick={() => importCatalog.mutate(p.id)}>
                    {importingId === p.id ? <Loader2 size={12} className="animate-spin mr-1" /> : <Download size={12} className="mr-1" />}
                    Import catalog
                  </Button>
                  {p.provider_type !== 'library' && (<>
                  <Button
                    size="sm" variant="outline"
                    title="Categories to auto-archive on import, as this provider itself names them"
                    onClick={() => {
                      setExcludeCategoriesProviderId(p.id)
                      setExcludeCategoriesDraft(new Set(p.import_exclude_categories))
                      setExcludeUncategorizedDraft(!!p.import_exclude_uncategorized)
                      setExcludeCategoriesPreview(null)
                      setExcludeCategoriesPreviewSaved(false)
                      setExcludeCategoriesSearch('')
                      setExcludeCategoriesShowFilter('all')
                      setExcludeCategoriesLastClickedIndex(null)
                      setExcludeCategoriesError(null)
                    }}
                  >
                    Exclude Categories{p.import_exclude_categories.length + (p.import_exclude_uncategorized ? 1 : 0) ? ` (${p.import_exclude_categories.length + (p.import_exclude_uncategorized ? 1 : 0)})` : ''}
                  </Button>
                  <label
                    className="flex items-center gap-1 text-xs text-muted-foreground cursor-pointer"
                    title="On each import, auto-creates a Smart Category for every one of this provider's own category names (skipping any in Exclude Categories) -- an existing category with the same name is reused, never duplicated."
                  >
                    <input
                      type="checkbox"
                      checked={!!p.auto_create_categories}
                      disabled={setProviderAutoCreateCategories.isPending}
                      onChange={(e) => setProviderAutoCreateCategories.mutate({ id: p.id, enabled: e.target.checked })}
                    />
                    Auto-create categories
                  </label>
                  <label
                    className="flex items-center gap-1 text-xs text-muted-foreground cursor-pointer"
                    title="A category this provider reports for the first time on a future import gets auto-archived immediately, same as Exclude Categories -- catches new categories before they land in your library instead of after. Categories already known as of today are unaffected."
                  >
                    <input
                      type="checkbox"
                      checked={!!p.archive_new_categories}
                      disabled={setProviderArchiveNewCategories.isPending}
                      onChange={(e) => setProviderArchiveNewCategories.mutate({ id: p.id, enabled: e.target.checked })}
                    />
                    Archive new categories
                  </label>
                  </>)}
                  <Button
                    size="sm" variant="outline" disabled={toggleProviderActive.isPending}
                    onClick={() => toggleProviderActive.mutate({ id: p.id, active: !p.is_active })}
                  >
                    {p.is_active ? 'Deactivate' : 'Activate'}
                  </Button>
                  <button
                    title="Delete provider"
                    className="text-muted-foreground hover:text-destructive p-1"
                    onClick={() => { askConfirm(`Delete provider "${p.name}"? Its sources for existing movies/episodes will be removed.`, () => deleteProvider.mutate(p.id)) }}
                  >
                    <Trash2 size={12} />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        </div>
        {importResult && <p className="text-xs text-muted-foreground">{importResult}</p>}
        <div className="flex flex-wrap items-center gap-1.5 pt-1">
          <select
            className={inputCls()}
            value={providerForm.provider_type}
            onChange={(e) => setProviderForm({ ...providerForm, provider_type: e.target.value as 'xc' | 'plex' | 'emby' | 'jellyfin' | 'library' })}
          >
            <option value="xc">Xtream-Codes</option>
            <option value="plex">Plex</option>
            <option value="emby">Emby</option>
            <option value="jellyfin">Jellyfin</option>
            <option value="library">Folder / SMB / SFTP / Cloud</option>
          </select>
          <input className={inputCls()} placeholder="Name" value={providerForm.name} onChange={(e) => setProviderForm({ ...providerForm, name: e.target.value })} />
          {providerForm.provider_type === 'library' && (
            <select
              className={inputCls()}
              value={providerForm.library_backend}
              onChange={(e) => setProviderForm({ ...providerForm, library_backend: e.target.value as LibraryBackend })}
              title="Where this library's files actually live"
            >
              <option value="local">Local folder / mounted path</option>
              <option value="smb">SMB / CIFS share</option>
              <option value="sftp">SFTP server</option>
              <option value="s3">S3-compatible (AWS, MinIO, Wasabi, B2, ...)</option>
              <option value="gdrive">Google Drive</option>
              <option value="dropbox">Dropbox</option>
              <option value="box">Box</option>
            </select>
          )}
          {(providerForm.provider_type !== 'library' || providerForm.library_backend === 'local') && (
            <input
              className={inputCls()}
              placeholder={providerForm.provider_type === 'plex' ? 'Base URL (e.g. https://plex.example.com)' : providerForm.provider_type === 'xc' ? 'Base URL' : providerForm.provider_type === 'library' ? 'Folder path inside the container (e.g. /mnt/media)' : 'Base URL (e.g. http://host:8096)'}
              value={providerForm.base_url}
              onChange={(e) => setProviderForm({ ...providerForm, base_url: e.target.value })}
            />
          )}
          {(providerForm.provider_type === 'xc' || (isRemoteLibrary && !isOAuthLibrary)) && (
            <input className={inputCls()} placeholder={isRemoteLibrary ? (providerForm.library_backend === 's3' ? 'Access key ID' : 'Username') : 'Username'} value={providerForm.username} onChange={(e) => setProviderForm({ ...providerForm, username: e.target.value })} />
          )}
          {providerForm.provider_type !== 'library' && <input
            className={inputCls()}
            type="password"
            placeholder={providerForm.provider_type === 'plex' ? 'Plex token (X-Plex-Token)' : providerForm.provider_type === 'xc' ? 'Password' : 'API key'}
            value={providerForm.password}
            onChange={(e) => setProviderForm({ ...providerForm, password: e.target.value })}
          />}
          {isRemoteLibrary && !isOAuthLibrary && (
            <input
              className={inputCls()}
              type="password"
              placeholder={providerForm.library_backend === 's3' ? 'Secret access key' : 'Password'}
              value={providerForm.password}
              onChange={(e) => setProviderForm({ ...providerForm, password: e.target.value })}
            />
          )}
          {(providerForm.library_backend === 'smb' || providerForm.library_backend === 'sftp') && isRemoteLibrary && (
            <input className={inputCls()} placeholder="Host (e.g. nas.local or 192.168.1.10)" value={libraryRemote.host} onChange={(e) => setLibraryRemote({ ...libraryRemote, host: e.target.value })} />
          )}
          {providerForm.library_backend === 'sftp' && isRemoteLibrary && (
            <input className={inputCls('w-20')} type="number" placeholder="Port (22)" value={libraryRemote.port} onChange={(e) => setLibraryRemote({ ...libraryRemote, port: e.target.value })} />
          )}
          {providerForm.library_backend === 'smb' && isRemoteLibrary && (
            <>
              <input className={inputCls()} placeholder="Share name (e.g. media)" value={libraryRemote.share} onChange={(e) => setLibraryRemote({ ...libraryRemote, share: e.target.value })} />
              <input className={inputCls()} placeholder="Domain/workgroup (optional)" value={libraryRemote.domain} onChange={(e) => setLibraryRemote({ ...libraryRemote, domain: e.target.value })} />
            </>
          )}
          {(providerForm.library_backend === 'smb' || providerForm.library_backend === 'sftp') && isRemoteLibrary && (
            <input className={inputCls()} placeholder="Path within the share (optional)" value={libraryRemote.path} onChange={(e) => setLibraryRemote({ ...libraryRemote, path: e.target.value })} />
          )}
          {providerForm.library_backend === 's3' && (
            <>
              <input className={inputCls()} placeholder="Bucket" value={libraryRemote.bucket} onChange={(e) => setLibraryRemote({ ...libraryRemote, bucket: e.target.value })} />
              <input className={inputCls()} placeholder="Path within bucket (optional)" value={libraryRemote.path} onChange={(e) => setLibraryRemote({ ...libraryRemote, path: e.target.value })} />
              <input className={inputCls()} placeholder="Region (optional)" value={libraryRemote.region} onChange={(e) => setLibraryRemote({ ...libraryRemote, region: e.target.value })} />
              <input className={inputCls()} placeholder="Endpoint (for non-AWS, e.g. MinIO/Wasabi/B2 URL)" value={libraryRemote.endpoint} onChange={(e) => setLibraryRemote({ ...libraryRemote, endpoint: e.target.value })} />
            </>
          )}
          {isOAuthLibrary && (
            <>
              <textarea
                className={inputCls() + ' w-full min-h-[60px] font-mono text-xs'}
                placeholder={'Paste the token JSON from running `rclone authorize ' + (providerForm.library_backend === 'gdrive' ? 'drive' : providerForm.library_backend) + '` on your own machine (opens a browser to sign in -- nothing here ever sees your real login)'}
                value={libraryRemote.token}
                onChange={(e) => setLibraryRemote({ ...libraryRemote, token: e.target.value })}
              />
              <input className={inputCls()} placeholder="Path within the remote (optional)" value={libraryRemote.path} onChange={(e) => setLibraryRemote({ ...libraryRemote, path: e.target.value })} />
            </>
          )}
          <input className={inputCls('w-24')} type="number" placeholder="Max streams" value={providerForm.max_streams} onChange={(e) => setProviderForm({ ...providerForm, max_streams: e.target.value })} />
          <input className={inputCls('w-20')} type="number" placeholder="Priority" value={providerForm.priority} onChange={(e) => setProviderForm({ ...providerForm, priority: e.target.value })} />
          <label
            className="flex items-center gap-1 text-xs text-muted-foreground"
            title="A provider that is Active is imported automatically on the scheduled refresh. Add it inactive, set up Exclude Categories, then activate it (or run Import yourself)."
          >
            <input type="checkbox" checked={providerForm.start_inactive} onChange={(e) => setProviderForm({ ...providerForm, start_inactive: e.target.checked })} />
            Add as inactive
          </label>
          <Button
            size="sm"
            disabled={
              !providerForm.name || addProvider.isPending ||
              (providerForm.provider_type !== 'library' && (!providerForm.base_url || !providerForm.password)) ||
              (providerForm.provider_type === 'xc' && !providerForm.username) ||
              (providerForm.provider_type === 'library' && providerForm.library_backend === 'local' && !providerForm.base_url) ||
              (providerForm.provider_type === 'library' && (providerForm.library_backend === 'smb' || providerForm.library_backend === 'sftp') && !libraryRemote.host) ||
              (providerForm.provider_type === 'library' && providerForm.library_backend === 's3' && !libraryRemote.bucket) ||
              (isOAuthLibrary && !libraryRemote.token)
            }
            onClick={() => addProvider.mutate()}
          >
            <Plus size={12} className="mr-1" /> Add
          </Button>
          <Button
            size="sm" variant="outline"
            title="Consolidate old manually-split provider rows (one per real login, from before native sub-account support) into one provider's sub-accounts"
            onClick={() => { setMergeModalOpen(true); setMergePrimaryId(''); setMergeOtherIds(new Set()); setMergeResult(null) }}
          >
            Merge Providers
          </Button>
        </div>
      </SectionCard>

      {mergeModalOpen && (
        <Modal onClose={() => setMergeModalOpen(false)} maxWidth="max-w-lg">
          <div className="p-5 space-y-3">
            <h2 className="text-base font-semibold">Merge providers into sub-accounts</h2>
            <p className="text-sm text-muted-foreground">
              Consolidates other provider rows into one primary provider's sub-accounts -- their content moves to the
              primary (never deleted), their real credentials become sub-accounts with their own connection limits,
              and the old rows are removed once fully merged. A source whose id happens to collide with one already
              on the primary is left in place on the old row rather than dropped -- reported below, that row won't
              be removed until you resolve it.
            </p>
            <div>
              <label className="text-xs text-muted-foreground">Primary provider (keeps this identity, gains sub-accounts)</label>
              <select className={inputCls('w-full')} value={mergePrimaryId} onChange={(e) => { setMergePrimaryId(e.target.value); setMergeOtherIds(new Set()) }}>
                <option value="">Select…</option>
                {providersQuery.data?.filter((p) => p.provider_type === 'xc').map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
              </select>
            </div>
            {mergePrimaryId && (
              <div>
                <label className="text-xs text-muted-foreground">Other providers to merge in</label>
                <div className="max-h-48 overflow-y-auto space-y-1 border border-border rounded p-2 mt-1">
                  {providersQuery.data?.filter((p) => p.provider_type === 'xc' && String(p.id) !== mergePrimaryId).map((p) => (
                    <label key={p.id} className="flex items-center gap-1.5 text-xs select-none">
                      <input
                        type="checkbox"
                        checked={mergeOtherIds.has(p.id)}
                        onChange={() => {
                          const next = new Set(mergeOtherIds)
                          if (next.has(p.id)) next.delete(p.id); else next.add(p.id)
                          setMergeOtherIds(next)
                        }}
                      />
                      {p.name}
                    </label>
                  ))}
                </div>
              </div>
            )}
            {mergeResult && (
              <div className="text-xs space-y-1 border border-border rounded p-2">
                <p>{mergeResult.sub_accounts_created} sub-account(s) created · {mergeResult.movie_sources_moved} movie source(s) + {mergeResult.episode_sources_moved} episode source(s) moved · {mergeResult.providers_removed} old provider row(s) removed</p>
                {!!(mergeResult.movie_source_collisions || mergeResult.episode_source_collisions) && (
                  <p className="text-warning">
                    {mergeResult.movie_source_collisions} movie / {mergeResult.episode_source_collisions} episode source(s) collided and stayed on the old row -- see providers_partially_merged below.
                  </p>
                )}
                {!!mergeResult.providers_partially_merged?.length && (
                  <ul className="list-disc list-inside">
                    {mergeResult.providers_partially_merged.map((p: any) => (
                      <li key={p.provider_id}>{p.name}: {p.movie_collisions} movie / {p.episode_collisions} episode collision(s) left, row not removed</li>
                    ))}
                  </ul>
                )}
              </div>
            )}
            <div className="flex justify-end gap-2 pt-2">
              <Button size="sm" variant="outline" onClick={() => setMergeModalOpen(false)}>Close</Button>
              <Button
                size="sm"
                disabled={!mergePrimaryId || !mergeOtherIds.size || mergeProviders.isPending}
                onClick={() => { askConfirm(`Merge ${mergeOtherIds.size} provider(s) into this one? Their content moves over and the old rows are removed once fully merged.`, () => mergeProviders.mutate()) }}
              >
                {mergeProviders.isPending ? <Loader2 size={12} className="animate-spin mr-1" /> : null}
                Merge
              </Button>
            </div>
          </div>
        </Modal>
      )}

      {excludeCategoriesProviderId != null && (() => {
        const selectedProvider = providersQuery.data?.find((p) => p.id === excludeCategoriesProviderId)
        const proposedNames = Array.from(excludeCategoriesDraft).sort()
        const previewIsCurrent = !!excludeCategoriesPreview
          && excludeCategoriesPreview.provider_id === excludeCategoriesProviderId
          && excludeCategoriesPreview.proposed_exclude_uncategorized === excludeUncategorizedDraft
          && JSON.stringify(excludeCategoriesPreview.proposed_category_names) === JSON.stringify(proposedNames)
        const addedNames = previewIsCurrent
          ? excludeCategoriesPreview.proposed_category_names.filter((n) => !excludeCategoriesPreview.saved_category_names.includes(n)) : []
        const allowedNames = previewIsCurrent
          ? excludeCategoriesPreview.saved_category_names.filter((n) => !excludeCategoriesPreview.proposed_category_names.includes(n)) : []
        const allNames = providerAvailableCategoriesQuery.data?.categories ?? []
        const allNamesSet = new Set(allNames)
        // Saved exclusions can outlive the provider's own category list (renamed,
        // removed, or a transient partial fetch) -- those names are invisible in
        // `visible` below but were still being counted into the selected total,
        // which is what made "Select visible (296)" saving as "314 selected"
        // look like a persistence bug when it was really stale/invisible entries.
        const staleNames = providerAvailableCategoriesQuery.data
          ? Array.from(excludeCategoriesDraft).filter((n) => !allNamesSet.has(n))
          : []
        const visible = allNames.filter((name) => {
          if (excludeCategoriesSearch && !name.toLowerCase().includes(excludeCategoriesSearch.toLowerCase())) return false
          if (excludeCategoriesShowFilter === 'selected' && !excludeCategoriesDraft.has(name)) return false
          if (excludeCategoriesShowFilter === 'unselected' && excludeCategoriesDraft.has(name)) return false
          return true
        })
        return (
        <Modal onClose={() => setExcludeCategoriesProviderId(null)} maxWidth="max-w-lg">
          <div className="p-5 space-y-3 overflow-y-auto min-h-0">
            <h2 className="text-base font-semibold">
              Exclude categories — {providersQuery.data?.find((p) => p.id === excludeCategoriesProviderId)?.name}
            </h2>
            <p className="text-sm text-muted-foreground">
              Preview category changes before saving. Saving affects future imports; cleanup of existing XC content
              requires a separate confirmation.
            </p>
            <label className="flex items-center gap-1.5 text-xs select-none border border-border rounded p-2">
              <input
                type="checkbox"
                checked={excludeUncategorizedDraft}
                onChange={(e) => setExcludeUncategorizedDraft(e.target.checked)}
              />
              Uncategorized — auto-archive movies/series this provider reports with no category at all
            </label>
            {providerAvailableCategoriesQuery.isLoading && <p className="text-xs text-muted-foreground">Loading this provider's categories…</p>}
            {providerAvailableCategoriesQuery.data && !providerAvailableCategoriesQuery.data.categories.length && (
              <p className="text-xs text-muted-foreground">No categories reported by this provider.</p>
            )}
            {!!allNames.length && (
              <>
                <div className="flex items-center gap-1.5">
                  <input
                    className={inputCls('flex-1')}
                    placeholder="Search categories…"
                    value={excludeCategoriesSearch}
                    onChange={(e) => setExcludeCategoriesSearch(e.target.value)}
                  />
                  <div className="flex items-center gap-0.5 rounded border border-border p-0.5">
                    {(['all', 'selected', 'unselected'] as const).map((f) => (
                      <button
                        key={f}
                        className={`px-1.5 py-0.5 rounded text-[10px] transition-colors ${excludeCategoriesShowFilter === f ? 'bg-accent text-foreground' : 'text-muted-foreground hover:text-foreground'}`}
                        onClick={() => setExcludeCategoriesShowFilter(f)}
                      >
                        {f === 'all' ? 'All' : f === 'selected' ? 'Selected' : 'Unselected'}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="flex items-center gap-1.5 text-xs">
                  <button
                    className="text-muted-foreground hover:text-foreground underline decoration-dotted"
                    onClick={() => setExcludeCategoriesDraft(new Set([...excludeCategoriesDraft, ...visible]))}
                  >
                    Select visible ({visible.length})
                  </button>
                  <button
                    className="text-muted-foreground hover:text-foreground underline decoration-dotted"
                    onClick={() => { const next = new Set(excludeCategoriesDraft); visible.forEach((n) => next.delete(n)); setExcludeCategoriesDraft(next) }}
                  >
                    Deselect visible ({visible.filter((n) => excludeCategoriesDraft.has(n)).length})
                  </button>
                  <span className="text-muted-foreground ml-auto">{excludeCategoriesDraft.size - staleNames.length} selected total · shift-click to select a range</span>
                </div>
                {staleNames.length > 0 && (
                  <div className="flex items-center gap-1.5 text-xs text-warning">
                    <span>
                      {staleNames.length} saved exclusion{staleNames.length === 1 ? '' : 's'} no longer reported by this provider (kept, hidden from the list above)
                    </span>
                    <button
                      className="underline decoration-dotted hover:text-foreground"
                      onClick={() => {
                        const next = new Set(excludeCategoriesDraft)
                        staleNames.forEach((n) => next.delete(n))
                        setExcludeCategoriesDraft(next)
                      }}
                    >
                      Remove stale
                    </button>
                  </div>
                )}
              </>
            )}
            <div className="max-h-64 overflow-y-auto space-y-1 border border-border rounded p-2">
              {visible.map((name, i) => (
                <label key={name} className="flex items-center gap-1.5 text-xs select-none">
                  <input
                    type="checkbox"
                    checked={excludeCategoriesDraft.has(name)}
                    onChange={() => {}}
                    onClick={(e) => {
                      const willBeChecked = !excludeCategoriesDraft.has(name)
                      const next = new Set(excludeCategoriesDraft)
                      if (e.shiftKey && excludeCategoriesLastClickedIndex != null) {
                        const [start, end] = [excludeCategoriesLastClickedIndex, i].sort((a, b) => a - b)
                        for (let j = start; j <= end; j++) {
                          if (willBeChecked) next.add(visible[j]); else next.delete(visible[j])
                        }
                      } else {
                        if (willBeChecked) next.add(name); else next.delete(name)
                      }
                      setExcludeCategoriesDraft(next)
                      setExcludeCategoriesLastClickedIndex(i)
                    }}
                  />
                  {name}
                </label>
              ))}
              {!!allNames.length && !visible.length && <p className="text-muted-foreground">No categories match.</p>}
            </div>
            {previewIsCurrent && excludeCategoriesPreview && (() => {
              const affectedSources = excludeCategoriesPreview.movie_sources_removed + excludeCategoriesPreview.series_sources_removed
              const deletedCards = excludeCategoriesPreview.movies_deleted + excludeCategoriesPreview.series_deleted
              const samples = [...excludeCategoriesPreview.sample_movies, ...excludeCategoriesPreview.sample_series]
              return (
                <div className="rounded border border-warning/50 bg-warning/10 p-3 space-y-1.5 text-xs max-h-60 overflow-y-auto">
                  <p className="font-medium">Category change preview — nothing has been deleted</p>
                  <p>{excludeCategoriesPreviewSaved ? 'Exclusions saved.' : 'Proposed exclusions have not been saved.'}</p>
                  <p>Newly excluded: {addedNames.length ? addedNames.join(', ') : 'none'}{excludeUncategorizedDraft && !excludeCategoriesPreview.saved_exclude_uncategorized ? ', Uncategorized' : ''}</p>
                  <p>Allowed again: {allowedNames.length ? allowedNames.join(', ') : 'none'}{!excludeUncategorizedDraft && excludeCategoriesPreview.saved_exclude_uncategorized ? ', Uncategorized' : ''}</p>
                  {selectedProvider?.provider_type === 'xc' ? <p>
                    {affectedSources} stored source{affectedSources === 1 ? '' : 's'} match the proposed exclusions.
                    Cleanup would remove {excludeCategoriesPreview.episode_sources_removed} episode source(s) and
                    delete {deletedCards} card{deletedCards === 1 ? '' : 's'} left with no other source.
                  </p> : <p>Existing content is not cleaned up for this provider type.</p>}
                  {!!samples.length && <p className="text-muted-foreground">Examples: {samples.join(', ')}</p>}
                  <p className="text-muted-foreground">Saving does not delete stored content. XC cleanup is a separate action.</p>
                </div>
              )
            })()}
            {excludeCategoriesError && <p className="text-xs text-destructive">{excludeCategoriesError}</p>}
            <div className="flex justify-end gap-2 pt-2 sticky bottom-0 bg-card">
              <Button size="sm" variant="outline" onClick={() => setExcludeCategoriesProviderId(null)}>Close</Button>
              {previewIsCurrent && excludeCategoriesPreviewSaved && selectedProvider?.provider_type === 'xc' && excludeCategoriesPreview && (excludeCategoriesPreview.movie_sources_removed + excludeCategoriesPreview.series_sources_removed > 0) && (
                <Button
                  size="sm"
                  disabled={applyExcludedCategoryPurge.isPending}
                  onClick={() => askConfirm('Remove the previewed sources from saved excluded categories? Cards with no remaining source will be deleted.', () => applyExcludedCategoryPurge.mutate(excludeCategoriesProviderId))}
                >
                  {applyExcludedCategoryPurge.isPending ? <Loader2 size={12} className="animate-spin" /> : 'Apply cleanup'}
                </Button>
              )}
              <Button
                size="sm"
                disabled={!selectedProvider || previewProviderCategoryExclusions.isPending || setProviderImportExcludeCategories.isPending || (previewIsCurrent && excludeCategoriesPreviewSaved)}
                onClick={() => {
                  if (previewIsCurrent && excludeCategoriesPreview) {
                    setProviderImportExcludeCategories.mutate({ id: excludeCategoriesProviderId, category_names: excludeCategoriesPreview.proposed_category_names, exclude_uncategorized: excludeCategoriesPreview.proposed_exclude_uncategorized })
                  } else if (selectedProvider?.provider_type === 'xc') {
                    previewProviderCategoryExclusions.mutate({ id: excludeCategoriesProviderId, category_names: proposedNames, exclude_uncategorized: excludeUncategorizedDraft })
                  } else {
                    setExcludeCategoriesPreview({ dry_run: true, provider_id: excludeCategoriesProviderId, saved_category_names: selectedProvider?.import_exclude_categories ?? [], saved_exclude_uncategorized: !!selectedProvider?.import_exclude_uncategorized, proposed_category_names: proposedNames, proposed_exclude_uncategorized: excludeUncategorizedDraft, movie_sources_removed: 0, series_sources_removed: 0, episode_sources_removed: 0, movies_deleted: 0, series_deleted: 0, sample_movies: [], sample_series: [] })
                    setExcludeCategoriesPreviewSaved(false)
                  }
                }}
              >
                {previewProviderCategoryExclusions.isPending || setProviderImportExcludeCategories.isPending ? <Loader2 size={12} className="animate-spin" /> : previewIsCurrent ? excludeCategoriesPreviewSaved ? 'Saved' : 'Confirm & save exclusions' : 'Preview changes'}
              </Button>
            </div>
          </div>
        </Modal>
        )
      })()}
      </>
      )}

      {activeTab === 'curation' && (
      <>
      <div className="grid gap-4 lg:grid-cols-3 items-stretch">
      <SectionCard title="Enabled Playback Languages" icon={<Play size={14} />}>
        <p className="text-xs text-muted-foreground">
          Which source languages are allowed for playback/export, right now — a live filter, not an import-time rule
          (that's "Import Language Exclusion" below). Unchecking a language immediately hides any movie/episode whose
          only source is that language from playback and the exported catalog; nothing is deleted, and re-checking it
          brings that content back instantly. A movie/series with at least one still-enabled-language source stays
          fully visible.
        </p>
        <div className="max-h-48 overflow-y-auto space-y-0.5 border border-border rounded p-2 text-xs">
          {allEnabledLanguageCodes.map((c) => (
            <label key={c.code} className="flex items-center gap-1.5 select-none">
              <input
                type="checkbox"
                checked={enabledLanguageDraft.has(c.code)}
                onChange={() => toggleEnabledLanguage(c.code)}
              />
              <span className="font-mono">{c.code}</span>
              {LANGUAGE_CODE_NAMES[c.code] && <span className="text-muted-foreground">— {LANGUAGE_CODE_NAMES[c.code]}</span>}
              <span className="text-muted-foreground ml-auto">{c.count > 0 ? `${c.count} title${c.count === 1 ? '' : 's'}` : 'not currently in pool'}</span>
            </label>
          ))}
          {allEnabledLanguageCodes.length === 0 && <p className="text-muted-foreground">No languages detected yet.</p>}
        </div>
        <Button
          size="sm"
          disabled={saveEnabledLanguages.isPending}
          onClick={() => saveEnabledLanguages.mutate([...enabledLanguageDraft])}
        >
          {saveEnabledLanguages.isPending ? <Loader2 size={12} className="animate-spin mr-1" /> : null}
          Save enabled languages
        </Button>
      </SectionCard>
      <SectionCard title="Import Language Exclusion" icon={<Trash2 size={14} />}>
        <p className="text-xs text-muted-foreground">
          Auto-archives matching movies/series the moment they're imported (or re-imported) — global across every
          provider, since the languages you don't want almost never depend on which provider it came from. Per-provider
          category exclusion is the "Exclude Categories" button on each provider above. Same rule either way: it
          archives (still browsable/playable/categorizable if you change your mind), never deletes, and never
          overrides an item you've manually un-archived.
        </p>
        {allLanguageCodes.length > 0 ? (
          <>
            <div className="flex items-center gap-1.5">
              <input
                className={inputCls('flex-1')}
                placeholder="Search languages…"
                value={languageSearch}
                onChange={(e) => setLanguageSearch(e.target.value)}
              />
              <div className="flex items-center gap-0.5 rounded border border-border p-0.5">
                {(['all', 'selected', 'unselected'] as const).map((f) => (
                  <button
                    key={f}
                    className={`px-1.5 py-0.5 rounded text-[10px] transition-colors ${languageShowFilter === f ? 'bg-accent text-foreground' : 'text-muted-foreground hover:text-foreground'}`}
                    onClick={() => setLanguageShowFilter(f)}
                  >
                    {f === 'all' ? 'All' : f === 'selected' ? 'Selected' : 'Unselected'}
                  </button>
                ))}
              </div>
            </div>
            <div className="flex items-center gap-1.5 text-xs">
              <button
                className="text-muted-foreground hover:text-foreground underline decoration-dotted"
                onClick={() => setLanguageDraft(new Set([...languageDraft, ...visibleLanguageCodes.map((c) => c.code)]))}
              >
                Select visible ({visibleLanguageCodes.length})
              </button>
              <button
                className="text-muted-foreground hover:text-foreground underline decoration-dotted"
                onClick={() => { const next = new Set(languageDraft); visibleLanguageCodes.forEach((c) => next.delete(c.code)); setLanguageDraft(next) }}
              >
                Deselect visible ({visibleLanguageCodes.filter((c) => languageDraft.has(c.code)).length})
              </button>
              <span className="text-muted-foreground ml-auto">{languageDraft.size} selected total · shift-click to select a range</span>
            </div>
            <div className="max-h-48 overflow-y-auto space-y-0.5 border border-border rounded p-2 text-xs">
              {visibleLanguageCodes.map((c, i) => (
                <label key={c.code} className="flex items-center gap-1.5 select-none">
                  <input
                    type="checkbox"
                    checked={languageDraft.has(c.code)}
                    onChange={() => {}}
                    onClick={(e) => toggleLanguageSelected(c.code, i, e.shiftKey)}
                  />
                  <span className="font-mono">{c.code}</span>
                  {LANGUAGE_CODE_NAMES[c.code] && <span className="text-muted-foreground">— {LANGUAGE_CODE_NAMES[c.code]}</span>}
                  <span className="text-muted-foreground ml-auto">{c.count > 0 ? `${c.count} title${c.count === 1 ? '' : 's'}` : 'not currently in pool'}</span>
                </label>
              ))}
              {visibleLanguageCodes.length === 0 && <p className="text-muted-foreground">No languages match.</p>}
            </div>
          </>
        ) : (
          <p className="text-xs text-muted-foreground">
            No titles in the pool carry a language prefix in the name itself (e.g. "AR| ...", "EN| ..."). If your
            providers tag language by category name instead (e.g. "ARA: ...", "ENG: ..."), this panel has nothing to
            catch — use that provider's own "Exclude Categories" button above instead.
          </p>
        )}
        <Button
          size="sm"
          disabled={saveImportLanguageExclusion.isPending}
          onClick={() => saveImportLanguageExclusion.mutate({
            exclude_prefixes: [...languageDraft],
            exclude_non_latin: importLanguageExclusionQuery.data?.exclude_non_latin ?? false,
          })}
        >
          {saveImportLanguageExclusion.isPending ? <Loader2 size={12} className="animate-spin mr-1" /> : null}
          Save selected languages
        </Button>
        <label className="flex items-center gap-1.5 text-xs">
          <input
            type="checkbox"
            checked={importLanguageExclusionQuery.data?.exclude_non_latin ?? false}
            onChange={(e) => saveImportLanguageExclusion.mutate({
              exclude_prefixes: [...languageDraft],
              exclude_non_latin: e.target.checked,
            })}
          />
          Also exclude non-Latin-script titles (Arabic, Thai, Chinese/Japanese/Korean, Cyrillic, Greek, Hebrew, Devanagari)
        </label>
        <div className="flex items-center gap-1.5 pt-1">
          <Button
            size="sm" variant="outline"
            disabled={applyImportExclusionsNow.isPending || applyExclusionsJobQuery.data?.status === 'running'}
            onClick={() => askConfirm('Re-import every active provider now to apply the current exclusion rules across your existing catalog? For a large catalog this can take a while.', () => applyImportExclusionsNow.mutate())}
          >
            {applyImportExclusionsNow.isPending || applyExclusionsJobQuery.data?.status === 'running' ? <Loader2 size={12} className="animate-spin mr-1" /> : <RefreshCw size={12} className="mr-1" />}
            Apply rules to existing catalog now
          </Button>
          {applyExclusionsJobQuery.data?.status === 'running' && (
            <span className="text-xs text-muted-foreground">
              {applyExclusionsJobQuery.data.phase === 'finalizing'
                ? `All ${applyExclusionsJobQuery.data.total} provider(s) synced — finalizing…`
                : applyExclusionsJobQuery.data.total === 0
                ? 'Starting…'
                : <>
                    Provider {Math.min(applyExclusionsJobQuery.data.completed + 1, applyExclusionsJobQuery.data.total)} of {applyExclusionsJobQuery.data.total}
                    {applyExclusionsJobQuery.data.current_provider ? ` — syncing ${applyExclusionsJobQuery.data.current_provider}…` : '…'}
                  </>}
            </span>
          )}
          {applyExclusionsJobQuery.data?.status === 'error' && (
            <span className="text-xs text-destructive">Failed: {applyExclusionsJobQuery.data.error}</span>
          )}
        </div>
        {applyExclusionsJobQuery.data?.status === 'done' && !!applyExclusionsJobQuery.data.results.length && (
          <div className="text-xs border border-border rounded p-2 space-y-1">
            <p className="text-muted-foreground">
              Done — {applyExclusionsJobQuery.data.results.length} provider(s), {
                applyExclusionsJobQuery.data.results.reduce((n, r) => n + (r.movies_archived ?? 0) + (r.series_archived ?? 0), 0)
              } newly archived and {
                applyExclusionsJobQuery.data.results.reduce((n, r) => n + (r.movies_unarchived ?? 0) + (r.series_unarchived ?? 0), 0)
              } restored (no longer matched) by the current rules.
            </p>
            {applyExclusionsJobQuery.data.results.map((r) => (
              <p key={r.provider} className="text-muted-foreground">
                {r.provider}: {r.error
                  ? <span className="text-destructive">{r.error}</span>
                  : <>{(r.movies_archived ?? 0) + (r.series_archived ?? 0)} archived · {(r.movies_unarchived ?? 0) + (r.series_unarchived ?? 0)} restored · {(r.movies_matched ?? 0) + (r.series_matched ?? 0)} matched · {(r.movies_created ?? 0) + (r.series_created ?? 0)} new</>}
              </p>
            ))}
          </div>
        )}
      </SectionCard>
      <SectionCard title="Import Country Exclusion" icon={<Trash2 size={14} />}>
        <p className="text-xs text-muted-foreground">
          Sibling to Import Language Exclusion above, same rule either way (archives on import, never deletes, never
          overrides a manual un-archive) — but keyed on a title's trailing "(XX)" country-of-origin tag instead of a
          leading language prefix. Useful for an internationally-franchised show that imports several genuinely
          different country editions under the same base title — check the ones you don't want and only those
          editions get auto-archived, the rest of the catalog is untouched.
        </p>
        {allCountryCodes.length > 0 ? (
          <>
            <div className="flex items-center gap-1.5">
              <input
                className={inputCls('flex-1')}
                placeholder="Search countries…"
                value={countrySearch}
                onChange={(e) => setCountrySearch(e.target.value)}
              />
              <div className="flex items-center gap-0.5 rounded border border-border p-0.5">
                {(['all', 'selected', 'unselected'] as const).map((f) => (
                  <button
                    key={f}
                    className={`px-1.5 py-0.5 rounded text-[10px] transition-colors ${countryShowFilter === f ? 'bg-accent text-foreground' : 'text-muted-foreground hover:text-foreground'}`}
                    onClick={() => setCountryShowFilter(f)}
                  >
                    {f === 'all' ? 'All' : f === 'selected' ? 'Selected' : 'Unselected'}
                  </button>
                ))}
              </div>
            </div>
            <div className="flex items-center gap-1.5 text-xs">
              <button
                className="text-muted-foreground hover:text-foreground underline decoration-dotted"
                onClick={() => setCountryDraft(new Set([...countryDraft, ...visibleCountryCodes.map((c) => c.code)]))}
              >
                Select visible ({visibleCountryCodes.length})
              </button>
              <button
                className="text-muted-foreground hover:text-foreground underline decoration-dotted"
                onClick={() => { const next = new Set(countryDraft); visibleCountryCodes.forEach((c) => next.delete(c.code)); setCountryDraft(next) }}
              >
                Deselect visible ({visibleCountryCodes.filter((c) => countryDraft.has(c.code)).length})
              </button>
              <span className="text-muted-foreground ml-auto">{countryDraft.size} selected total · shift-click to select a range</span>
            </div>
            <div className="max-h-48 overflow-y-auto space-y-0.5 border border-border rounded p-2 text-xs">
              {visibleCountryCodes.map((c, i) => (
                <label key={c.code} className="flex items-center gap-1.5 select-none">
                  <input
                    type="checkbox"
                    checked={countryDraft.has(c.code)}
                    onChange={() => {}}
                    onClick={(e) => toggleCountrySelected(c.code, i, e.shiftKey)}
                  />
                  <span className="font-mono">{c.code}</span>
                  {COUNTRY_CODE_NAMES[c.code] && <span className="text-muted-foreground">— {COUNTRY_CODE_NAMES[c.code]}</span>}
                  <span className="text-muted-foreground ml-auto">{c.count > 0 ? `${c.count} title${c.count === 1 ? '' : 's'}` : 'not currently in pool'}</span>
                </label>
              ))}
              {visibleCountryCodes.length === 0 && <p className="text-muted-foreground">No countries match.</p>}
            </div>
          </>
        ) : (
          <p className="text-xs text-muted-foreground">
            No titles in the pool carry a recognized trailing country tag (e.g. "Title (US)", "Title (NZ)").
          </p>
        )}
        <Button
          size="sm"
          disabled={saveImportCountryExclusion.isPending}
          onClick={() => saveImportCountryExclusion.mutate({ exclude_country_codes: [...countryDraft] })}
        >
          {saveImportCountryExclusion.isPending ? <Loader2 size={12} className="animate-spin mr-1" /> : null}
          Save selected countries
        </Button>
      </SectionCard>
      </div>
      <SectionCard title="Primary Language" description="Choose the default language used during detection and correction." icon={<Languages size={14} />}>
        <div className="flex flex-wrap items-center gap-2">
          <label className="text-xs font-medium" htmlFor="primary-playback-language">Primary language</label>
          <select
            id="primary-playback-language"
            className={inputCls('min-w-48')}
            value={primaryLanguageDraft}
            onChange={(e) => setPrimaryLanguageDraft(e.target.value)}
            disabled={savePrimaryLanguage.isPending || (enabledLanguagesQuery.data?.codes ?? []).length === 0}
          >
            {PRIMARY_LANGUAGE_OPTIONS.map(([code, name]) => (
              <option key={code} value={code}>{code} — {name}</option>
            ))}
          </select>
          <Button
            size="sm"
            disabled={savePrimaryLanguage.isPending || !(enabledLanguagesQuery.data?.codes ?? []).includes(primaryLanguageDraft)}
            onClick={() => savePrimaryLanguage.mutate(primaryLanguageDraft)}
          >
            {savePrimaryLanguage.isPending ? <Loader2 size={12} className="animate-spin mr-1" /> : null}
            Save primary language
          </Button>
        </div>
      </SectionCard>
      </>
      )}


      {activeTab === 'dvr' && (
      <>
        {!dvrProviders.length ? (
      <SectionCard title="DVR" description="Manage recordings, users, rules, and DVR libraries." icon={<CalendarClock size={14} />}>
            <p className="text-xs text-muted-foreground">
              DVR isn't enabled on any Dispatcharr connection yet. Go to Configuration → Dispatcharr Connections and click "Enable DVR" on the one you want to use.
            </p>
          </SectionCard>
        ) : (
          <>
            {dvrProviders.length > 1 && (
              <div className="flex items-center gap-1.5">
                <span className="text-xs text-muted-foreground">Provider:</span>
                <select
                  className={inputCls()}
                  value={recordingProfilesProviderId ?? ''}
                  onChange={(e) => setRecordingProfilesProviderId(Number(e.target.value))}
                >
                  {dvrProviders.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                </select>
              </div>
            )}

            {dvrSubTab === 'scheduled' && (
              <>
                <SectionCard title="Recording Rules" description="Control recording schedules and retention." icon={<CalendarClock size={14} />}>
                  <p className="text-sm text-muted-foreground">
                    Each rule schedules real Dispatcharr recordings for a specific show on a specific channel, and
                    re-checks for new episodes automatically. When one finishes, it's routed into the categories
                    below instead of this provider's own default.
                  </p>

                  <div className="space-y-1.5">
                    {recordingProfilesQuery.isLoading && <p className="text-xs text-muted-foreground">Loading…</p>}
                    {recordingProfilesQuery.data && !recordingProfilesQuery.data.length && (
                      <p className="text-xs text-muted-foreground">No recording rules yet.</p>
                    )}
                    {recordingProfilesQuery.data?.map((rp) => (
                      <div key={rp.id} className="flex items-center gap-1.5 text-xs rounded-lg border border-border bg-card px-3 py-2 shadow-sm">
                        <span className="flex-1">
                          <span className="font-semibold">{rp.label}</span>{' '}
                          <span className="text-muted-foreground">
                            — "{rp.title}", {rp.mode === 'all' ? 'all episodes' : 'new episodes only'}
                            {rp.channel_id ? `, channel ${rp.channel_id}` : ' (no channel -- won\'t schedule)'}
                            {' → '}
                            {[
                              movieCategories.find((c) => c.id === rp.target_movie_category_id)?.name,
                              seriesCategories.find((c) => c.id === rp.target_series_category_id)?.name,
                            ].filter(Boolean).join(' / ') || 'no category set'}
                            {rp.dispatcharr_user_id != null && (
                              <> · {dispatcharrUsersQuery.data?.find((u) => u.id === rp.dispatcharr_user_id)?.username ?? `user ${rp.dispatcharr_user_id}`}</>
                            )}
                          </span>
                        </span>
                        <button
                          title={rp.monitored ? 'Monitored -- shows up on the Missing Episodes page. Click to unmonitor.' : 'Unmonitored -- hidden from the Missing Episodes page. Click to monitor.'}
                          className={rp.monitored ? 'text-primary hover:text-primary/70 p-1' : 'text-muted-foreground/50 hover:text-foreground p-1'}
                          disabled={setRecordingProfileMonitored.isPending}
                          onClick={() => setRecordingProfileMonitored.mutate({ id: rp.id, monitored: !rp.monitored })}
                        >
                          {rp.monitored ? <Eye size={12} /> : <EyeOff size={12} />}
                        </button>
                        <button
                          title="Delete this recording rule (also cancels its future recordings on Dispatcharr)"
                          className="text-muted-foreground hover:text-destructive p-1"
                          onClick={() => { askConfirm(`Delete recording rule "${rp.label}"? This also cancels its future recordings on Dispatcharr.`, () => deleteRecordingProfile.mutate(rp.id)) }}
                        >
                          <Trash2 size={12} />
                        </button>
                      </div>
                    ))}
                  </div>

                  <div className="border-t border-border pt-3 space-y-1.5">
                    <p className="text-xs font-medium">Add a rule</p>
                    <p className="text-[11px] text-muted-foreground">
                      Search the real guide and pick the exact channel to record — matching a title with no channel
                      picked records every affiliate carrying it as a separate duplicate, so a channel is required.
                    </p>

                    <div className="flex flex-wrap items-center gap-1.5">
                      <input
                        className={inputCls('flex-1 min-w-[8rem]')}
                        placeholder="Label (e.g. Bob's Seinfeld)"
                        value={recordingProfileForm.label}
                        onChange={(e) => setRecordingProfileForm({ ...recordingProfileForm, label: e.target.value })}
                      />
                      <select
                        className={inputCls()}
                        value={recordingProfileForm.dispatcharr_user_id}
                        onChange={(e) => setRecordingProfileForm({ ...recordingProfileForm, dispatcharr_user_id: e.target.value })}
                        title="Attributes this rule to a real Dispatcharr person -- if they have DVR limits configured under Users, this rule counts against their stream budget, and their own Channel Profile is used to flag channels outside their lineup below"
                      >
                        <option value="">Person (optional)…</option>
                        {dispatcharrUsersQuery.data?.map((u) => <option key={u.id} value={u.id}>{u.username}</option>)}
                      </select>
                      <select
                        className={inputCls()}
                        value={recordingProfileForm.mode}
                        onChange={(e) => setRecordingProfileForm({ ...recordingProfileForm, mode: e.target.value as 'all' | 'new' })}
                        title="All episodes vs. new episodes only"
                      >
                        <option value="all">All episodes</option>
                        <option value="new">New episodes only</option>
                      </select>
                    </div>

                    {recordingProfileForm.channel_id ? (
                      <div className="flex items-center gap-1.5 text-xs border border-border rounded px-2 py-1.5 bg-muted/30">
                        <span className="flex-1">
                          <span className="font-medium">{recordingProfileForm.channel_label}</span>
                          <span className="text-muted-foreground"> — "{recordingProfileForm.title}"</span>
                        </span>
                        <button
                          className="text-muted-foreground hover:text-foreground underline decoration-dotted text-[11px] shrink-0"
                          onClick={() => setRecordingProfileForm({ ...recordingProfileForm, channel_id: '', tvg_id: '', channel_label: '' })}
                        >
                          change
                        </button>
                      </div>
                    ) : (
                      <div className="space-y-1.5">
                        <div className="flex items-center gap-1.5">
                          <input
                            className={inputCls('flex-1')}
                            placeholder="Search the guide (e.g. Seinfeld)"
                            value={epgSearchTitle}
                            onChange={(e) => setEpgSearchTitle(e.target.value)}
                            onKeyDown={(e) => { if (e.key === 'Enter' && epgSearchTitle.trim()) epgSearch.mutate() }}
                          />
                          <Button
                            size="sm" variant="outline"
                            disabled={!epgSearchTitle.trim() || epgSearch.isPending}
                            onClick={() => epgSearch.mutate()}
                          >
                            {epgSearch.isPending ? <Loader2 size={12} className="animate-spin" /> : 'Search'}
                          </Button>
                        </div>
                        {epgSearch.data && !epgChannelGroups.length && (
                          <p className="text-xs text-muted-foreground">No upcoming airings found for that title in the next 7 days.</p>
                        )}
                        {!!epgChannelGroups.length && (
                          <div className="max-h-48 overflow-y-auto space-y-0.5 border border-border rounded p-1.5">
                            {epgChannelGroups.map(({ channel, programs }) => {
                              const inLineup = visibleChannelIds == null || visibleChannelIds.has(channel.id)
                              const next = programs[0]
                              return (
                                <button
                                  key={channel.id}
                                  className={`w-full text-left text-xs px-2 py-1 rounded hover:bg-accent flex items-center gap-2 ${inLineup ? '' : 'opacity-50'}`}
                                  title={inLineup ? undefined : `Outside ${selectedDispatcharrUser?.username}'s Channel Profile -- they wouldn't normally see this channel`}
                                  onClick={() => pickEpgChannel(channel, programs)}
                                >
                                  <span className="font-mono text-muted-foreground w-8 shrink-0">{channel.channel_number ?? '—'}</span>
                                  <span className="flex-1 truncate">{channel.name}</span>
                                  {next?.sub_title && <span className="text-muted-foreground truncate max-w-[10rem]">{next.sub_title}</span>}
                                  <span className="text-muted-foreground shrink-0">{programs.length} upcoming</span>
                                  {!inLineup && <span className="text-[10px] text-muted-foreground shrink-0">not in lineup</span>}
                                </button>
                              )
                            })}
                          </div>
                        )}
                      </div>
                    )}

                    <div className="flex flex-wrap items-center gap-1.5">
                      <select
                        className={inputCls()}
                        value={recordingProfileForm.target_movie_category_id}
                        onChange={(e) => setRecordingProfileForm({ ...recordingProfileForm, target_movie_category_id: e.target.value })}
                        title="If a matching recording is classified as a movie, place it here"
                      >
                        <option value="">Movie category (optional)…</option>
                        {movieCategories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                      </select>
                      <select
                        className={inputCls()}
                        value={recordingProfileForm.target_series_category_id}
                        onChange={(e) => setRecordingProfileForm({ ...recordingProfileForm, target_series_category_id: e.target.value })}
                        title="If a matching recording is classified as a TV series, place its series here"
                      >
                        <option value="">TV category (optional)…</option>
                        {seriesCategories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                      </select>
                      <select
                        className={inputCls()}
                        value={recordingProfileForm.backfill_mode}
                        onChange={(e) => setRecordingProfileForm({ ...recordingProfileForm, backfill_mode: e.target.value as '' | 'pointer' | 'download' })}
                        title="If a matching episode/movie already exists in the pool from a regular provider, use it instead of recording a new copy via DVR"
                      >
                        <option value="">Backfill: off (always DVR-record)</option>
                        <option value="pointer">Backfill: pointer (use existing source, no new disk cost)</option>
                        <option value="download">Backfill: download &amp; store (durable local copy, survives that provider going down)</option>
                      </select>
                    </div>

                    {recordingProfileResult && (
                      <p className="text-xs text-muted-foreground">
                        Scheduled {recordingProfileResult.scheduled_now} of {recordingProfileResult.total_matches} upcoming episode
                        {recordingProfileResult.total_matches === 1 ? '' : 's'}
                        {recordingProfileResult.total_matches > 0 && recordingProfileResult.scheduled_now === 0 && ' (all already scheduled)'}.
                        {recordingProfileResult.skipped_conflicts > 0 && (
                          <> {recordingProfileResult.skipped_conflicts} skipped -- the guide listed more than one episode for the
                          same time slot on this channel (conflicting upstream EPG data), so only the first was kept.</>
                        )}
                        {recordingProfileResult.backfilled_now > 0 && (
                          <> {recordingProfileResult.backfilled_now} already in the pool from another provider -- placed directly instead of recording.</>
                        )}
                      </p>
                    )}
                    {recordingProfileError && <p className="text-xs text-destructive">{recordingProfileError}</p>}
                    <div className="flex justify-end gap-2 pt-1">
                      <Button
                        size="sm"
                        disabled={!recordingProfileForm.title.trim() || !recordingProfileForm.channel_id || addRecordingProfile.isPending}
                        onClick={() => addRecordingProfile.mutate()}
                      >
                        {addRecordingProfile.isPending ? <Loader2 size={12} className="animate-spin" /> : <><Plus size={12} className="mr-1" /> Add rule</>}
                      </Button>
                    </div>
                  </div>
                </SectionCard>

                <SectionCard title="Upcoming Recordings" description="Review scheduled recordings and their status." icon={<CalendarDays size={14} />}>
                  {dvrUpcomingQuery.isLoading && <p className="text-xs text-muted-foreground">Loading…</p>}
                  {dvrUpcomingQuery.data && !dvrUpcomingQuery.data.length && (
                    <p className="text-xs text-muted-foreground">Nothing scheduled right now.</p>
                  )}
                  <div className="space-y-3">
                    {upcomingByDay.map(([day, items]) => (
                      <div key={day}>
                        <p className="text-xs font-medium text-muted-foreground mb-1">{day}</p>
                        <div className="space-y-1">
                          {items.map((r) => {
                            const prog = r.custom_properties?.program
                            const who = r.custom_properties?.scheduled_by
                            const time = new Date(r.start_time).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' })
                            return (
                              <div key={r.id} className="flex items-center gap-2 text-xs rounded-lg border border-border bg-card px-3 py-2 shadow-sm">
                                <span className="font-mono text-muted-foreground w-16 shrink-0 tabular-nums">{time}</span>
                                <span className="flex-1 truncate">
                                  <span className="font-semibold">{prog?.title ?? 'Unknown'}</span>
                                  {prog?.sub_title && <span className="text-muted-foreground"> — {prog.sub_title}</span>}
                                </span>
                                {who?.dispatcharr_username && <Chip>{who.dispatcharr_username}</Chip>}
                                <Chip>channel {r.channel}</Chip>
                              </div>
                            )
                          })}
                        </div>
                      </div>
                    ))}
                  </div>
                </SectionCard>
              </>
            )}

            {dvrSubTab === 'users' && (
              <>
              <SectionCard title="Users" description="Manage DVR users and per-user limits." icon={<Users size={14} />}>
                <p className="text-sm text-muted-foreground">
                  Opt-in per person -- only enforced for someone listed here. Stream reserve predicts whether a new
                  recording rule could require more simultaneous recordings than their Dispatcharr account allows.
                  Disk quota withholds new category placements once they're over (nothing existing is ever deleted
                  automatically). Retention lets you reclaim space explicitly -- review candidates and confirm before
                  anything is actually removed.
                </p>
                {dvrUserLimitsQuery.data && !dvrUserLimitsQuery.data.length && (
                  <p className="text-xs text-muted-foreground">No one has DVR limits configured yet.</p>
                )}
                <div className="space-y-2">
                  {dvrUserLimitsQuery.data?.map((lim) => {
                    const liveUser = dispatcharrUsersQuery.data?.find((u) => u.id === lim.dispatcharr_user_id)
                    const usage = dvrUserUsageQuery.data?.[lim.id]
                    const virtualGB = usage != null ? (usage.virtual_bytes / 1024 ** 3) : null
                    const quotaGB = lim.disk_quota_bytes != null ? (lim.disk_quota_bytes / 1024 ** 3) : null
                    const pushUpdate = (patch: Partial<{ stream_reserve: number; disk_quota_bytes: number | null; retention_max_age_days: number | null; retention_max_episodes_per_show: number | null; default_movie_category_id: number | null; default_series_category_id: number | null; quota_policy: string }>) =>
                      updateDvrUserLimit.mutate({
                        id: lim.id,
                        stream_reserve: lim.stream_reserve, disk_quota_bytes: lim.disk_quota_bytes,
                        retention_max_age_days: lim.retention_max_age_days, retention_max_episodes_per_show: lim.retention_max_episodes_per_show,
                        default_movie_category_id: lim.default_movie_category_id, default_series_category_id: lim.default_series_category_id,
                        quota_policy: lim.quota_policy,
                        ...patch,
                      })
                    const actualGB = usage != null ? (usage.actual_bytes / 1024 ** 3) : null
                    return (
                      <div key={lim.id} className="rounded-lg border border-border bg-card px-3 py-2.5 shadow-sm space-y-2">
                        <div className="flex items-center gap-3">
                          <div className="w-7 h-7 rounded-full bg-gradient-to-br from-primary to-primary/70 flex items-center justify-center text-[11px] font-bold text-primary-foreground shrink-0">
                            {lim.dispatcharr_username.slice(0, 1).toUpperCase()}
                          </div>
                          <div className="flex-1 min-w-0">
                            <div className="text-[13px] font-semibold">{lim.dispatcharr_username}</div>
                            <div className="text-[11px] text-muted-foreground">
                              stream limit {liveUser?.stream_limit ?? '?'} (budget {liveUser ? Math.max(0, liveUser.stream_limit - lim.stream_reserve) : '?'})
                            </div>
                          </div>
                          <button
                            title="Remove this person's DVR limits (their existing recording rules are unaffected, just unconstrained again)"
                            className="text-muted-foreground hover:text-destructive p-1"
                            onClick={() => { askConfirm(`Remove DVR limits for "${lim.dispatcharr_username}"?`, () => deleteDvrUserLimit.mutate(lim.id)) }}
                          >
                            <Trash2 size={12} />
                          </button>
                        </div>
                        <QuotaBar actualGB={actualGB} virtualGB={virtualGB} quotaGB={quotaGB} />
                        <div className="flex flex-wrap items-center gap-1.5">
                          <label className="text-[10px] text-muted-foreground flex items-center gap-1">
                            Reserve
                            <input
                              className={inputCls('w-16')} type="number" defaultValue={lim.stream_reserve} key={`res-${lim.id}-${lim.stream_reserve}`}
                              onBlur={(e) => { const v = Number(e.target.value) || 0; if (v !== lim.stream_reserve) pushUpdate({ stream_reserve: v }) }}
                            />
                          </label>
                          <label className="text-[10px] text-muted-foreground flex items-center gap-1">
                            Quota GB
                            <input
                              className={inputCls('w-16')} type="number" defaultValue={quotaGB ?? ''} key={`quota-${lim.id}-${lim.disk_quota_bytes}`}
                              placeholder="none"
                              onBlur={(e) => {
                                const v = e.target.value ? Math.round(Number(e.target.value) * 1024 ** 3) : null
                                if (v !== lim.disk_quota_bytes) pushUpdate({ disk_quota_bytes: v })
                              }}
                            />
                          </label>
                          <label className="text-[10px] text-muted-foreground flex items-center gap-1" title="What happens once this person is at/over quota: hard fail blocks new recordings, delete oldest auto-evicts their own oldest recording to make room">
                            At quota
                            <select
                              className={inputCls('w-28')} value={lim.quota_policy}
                              onChange={(e) => pushUpdate({ quota_policy: e.target.value })}
                            >
                              <option value="hard_fail">Hard fail</option>
                              <option value="delete_oldest">Delete oldest</option>
                            </select>
                          </label>
                          <label className="text-[10px] text-muted-foreground flex items-center gap-1">
                            Max age (days)
                            <input
                              className={inputCls('w-16')} type="number" defaultValue={lim.retention_max_age_days ?? ''} key={`age-${lim.id}-${lim.retention_max_age_days}`}
                              placeholder="none"
                              onBlur={(e) => {
                                const v = e.target.value ? Number(e.target.value) : null
                                if (v !== lim.retention_max_age_days) pushUpdate({ retention_max_age_days: v })
                              }}
                            />
                          </label>
                          <label className="text-[10px] text-muted-foreground flex items-center gap-1">
                            Max episodes/show
                            <input
                              className={inputCls('w-16')} type="number" defaultValue={lim.retention_max_episodes_per_show ?? ''} key={`eps-${lim.id}-${lim.retention_max_episodes_per_show}`}
                              placeholder="none"
                              onBlur={(e) => {
                                const v = e.target.value ? Number(e.target.value) : null
                                if (v !== lim.retention_max_episodes_per_show) pushUpdate({ retention_max_episodes_per_show: v })
                              }}
                            />
                          </label>
                          {(lim.retention_max_age_days || lim.retention_max_episodes_per_show) && (
                            <Button size="sm" variant="outline" onClick={() => setRetentionReviewLimitId(lim.id)}>
                              Review retention
                            </Button>
                          )}
                        </div>
                        <div className="flex flex-wrap items-center gap-1.5">
                          <label className="text-[10px] text-muted-foreground flex items-center gap-1">
                            DVR movie category
                            <select
                              className={inputCls('w-36')}
                              defaultValue={lim.default_movie_category_id ?? ''}
                              key={`dmc-${lim.id}-${lim.default_movie_category_id}`}
                              title="This person's own DVR movie category -- required before they can schedule a movie recording from the Portal (a recording rule with its own target category uses that instead). Not a shared/connection-wide default -- exclusively theirs."
                              onChange={(e) => {
                                const v = e.target.value ? Number(e.target.value) : null
                                if (v !== lim.default_movie_category_id) pushUpdate({ default_movie_category_id: v })
                              }}
                            >
                              <option value="">not set -- can't schedule movies yet</option>
                              {movieCategories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                            </select>
                            <button
                              type="button" className="text-muted-foreground hover:text-foreground"
                              title="Create a new movie category for this person" disabled={quickCreateCategory.isPending}
                              onClick={async () => { const id = await promptNewCategory('movie', `${lim.dispatcharr_username} DVR Movies`); if (id) pushUpdate({ default_movie_category_id: id }) }}
                            >
                              <Plus size={11} />
                            </button>
                          </label>
                          <label className="text-[10px] text-muted-foreground flex items-center gap-1">
                            DVR TV category
                            <select
                              className={inputCls('w-36')}
                              defaultValue={lim.default_series_category_id ?? ''}
                              key={`dsc-${lim.id}-${lim.default_series_category_id}`}
                              title="This person's own DVR TV category -- required before they can schedule a series recording from the Portal (a recording rule with its own target category uses that instead). Not a shared/connection-wide default -- exclusively theirs."
                              onChange={(e) => {
                                const v = e.target.value ? Number(e.target.value) : null
                                if (v !== lim.default_series_category_id) pushUpdate({ default_series_category_id: v })
                              }}
                            >
                              <option value="">not set -- can't schedule series yet</option>
                              {seriesCategories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                            </select>
                            <button
                              type="button" className="text-muted-foreground hover:text-foreground"
                              title="Create a new TV category for this person" disabled={quickCreateCategory.isPending}
                              onClick={async () => { const id = await promptNewCategory('series', `${lim.dispatcharr_username} DVR TV Shows`); if (id) pushUpdate({ default_series_category_id: id }) }}
                            >
                              <Plus size={11} />
                            </button>
                          </label>
                        </div>
                        {retentionReviewLimitId === lim.id && (
                          <div className="border-t border-border pt-1.5 mt-1.5 space-y-1.5">
                            {retentionCandidatesQuery.isLoading && <p className="text-[11px] text-muted-foreground">Scanning…</p>}
                            {retentionCandidatesQuery.data && !retentionCandidatesQuery.data.movies.length && !retentionCandidatesQuery.data.episodes.length && (
                              <p className="text-[11px] text-muted-foreground">Nothing eligible for removal right now.</p>
                            )}
                            {retentionCandidatesQuery.data && (retentionCandidatesQuery.data.movies.length > 0 || retentionCandidatesQuery.data.episodes.length > 0) && (
                              <>
                                <p className="text-[11px] text-muted-foreground">
                                  {retentionCandidatesQuery.data.movies.length} movie(s), {retentionCandidatesQuery.data.episodes.length} episode(s) eligible -- only items whose sole source is this DVR provider:
                                </p>
                                <ul className="text-[11px] text-muted-foreground list-disc pl-4 max-h-32 overflow-y-auto">
                                  {retentionCandidatesQuery.data.movies.map((m) => (
                                    <li key={`m-${m.movie_id}`}>{m.name} {m.year ? `(${m.year})` : ''}</li>
                                  ))}
                                  {retentionCandidatesQuery.data.episodes.map((e) => (
                                    <li key={`e-${e.episode_id}`}>{e.series_name} S{e.season_number}E{e.episode_number} — {e.name}</li>
                                  ))}
                                </ul>
                              </>
                            )}
                            <div className="flex justify-end gap-2">
                              <Button size="sm" variant="outline" onClick={() => setRetentionReviewLimitId(null)}>Cancel</Button>
                              <Button
                                size="sm" className="text-destructive"
                                disabled={applyRetention.isPending || !retentionCandidatesQuery.data || (!retentionCandidatesQuery.data.movies.length && !retentionCandidatesQuery.data.episodes.length)}
                                onClick={() => askConfirm('Delete these items from the VOD & DVR Manager pool? This cannot be undone.', () => applyRetention.mutate())}
                              >
                                {applyRetention.isPending ? <Loader2 size={12} className="animate-spin" /> : <><Trash2 size={12} className="mr-1" /> Delete listed items</>}
                              </Button>
                            </div>
                          </div>
                        )}
                      </div>
                    )
                  })}
                </div>
                <div className="border-t border-border pt-2 flex flex-wrap items-center gap-1.5">
                  <select
                    className={inputCls()}
                    value={dvrLimitForm.dispatcharr_user_id}
                    onChange={(e) => setDvrLimitForm({ ...dvrLimitForm, dispatcharr_user_id: e.target.value })}
                  >
                    <option value="">Person…</option>
                    {dispatcharrUsersQuery.data?.map((u) => <option key={u.id} value={u.id}>{u.username} (limit {u.stream_limit})</option>)}
                  </select>
                  <input
                    className={inputCls('w-32')}
                    type="number"
                    placeholder="Reserve streams"
                    value={dvrLimitForm.stream_reserve}
                    onChange={(e) => setDvrLimitForm({ ...dvrLimitForm, stream_reserve: e.target.value })}
                    title="Kept free for this person's own live TV watching -- subtracted from their real stream limit to get their DVR budget"
                  />
                  <input
                    className={inputCls('w-32')}
                    type="number"
                    placeholder="Disk quota (GB)"
                    value={dvrLimitForm.disk_quota_gb}
                    onChange={(e) => setDvrLimitForm({ ...dvrLimitForm, disk_quota_gb: e.target.value })}
                    title="Optional -- leave blank for no disk quota. What happens once they're at/over it is set by the dropdown to the right."
                  />
                  <select
                    className={inputCls('w-32')}
                    value={dvrLimitForm.quota_policy}
                    onChange={(e) => setDvrLimitForm({ ...dvrLimitForm, quota_policy: e.target.value as 'hard_fail' | 'delete_oldest' })}
                    title="At quota: hard fail blocks new recordings until they free up space; delete oldest automatically evicts their own oldest recording to make room. Editable later per-person."
                  >
                    <option value="hard_fail">At quota: hard fail</option>
                    <option value="delete_oldest">At quota: delete oldest</option>
                  </select>
                  <input
                    className={inputCls('w-28')}
                    type="number"
                    placeholder="Max age (days)"
                    value={dvrLimitForm.retention_max_age_days}
                    onChange={(e) => setDvrLimitForm({ ...dvrLimitForm, retention_max_age_days: e.target.value })}
                    title="Optional -- flag their recordings older than this many days as eligible for removal via Review retention. Nothing is ever deleted automatically."
                  />
                  <input
                    className={inputCls('w-32')}
                    type="number"
                    placeholder="Max episodes/show"
                    value={dvrLimitForm.retention_max_episodes_per_show}
                    onChange={(e) => setDvrLimitForm({ ...dvrLimitForm, retention_max_episodes_per_show: e.target.value })}
                    title="Optional -- keep only this many most-recent episodes per show, flagging the rest as eligible for removal via Review retention."
                  />
                  <select
                    className={inputCls()}
                    value={dvrLimitForm.default_movie_category_id}
                    onChange={(e) => setDvrLimitForm({ ...dvrLimitForm, default_movie_category_id: e.target.value })}
                    title="This person's own DVR movie category -- required before they can schedule a movie recording from the Portal. Not a shared/connection-wide default -- exclusively theirs."
                  >
                    <option value="">DVR movie category… (required to schedule movies)</option>
                    {movieCategories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                  </select>
                  <button
                    type="button" className="text-muted-foreground hover:text-foreground"
                    title="Create a new movie category for this person" disabled={quickCreateCategory.isPending}
                    onClick={async () => {
                      const username = dispatcharrUsersQuery.data?.find((u) => u.id === Number(dvrLimitForm.dispatcharr_user_id))?.username
                      const id = await promptNewCategory('movie', username ? `${username} DVR Movies` : undefined)
                      if (id) setDvrLimitForm((f) => ({ ...f, default_movie_category_id: String(id) }))
                    }}
                  >
                    <Plus size={13} />
                  </button>
                  <select
                    className={inputCls()}
                    value={dvrLimitForm.default_series_category_id}
                    onChange={(e) => setDvrLimitForm({ ...dvrLimitForm, default_series_category_id: e.target.value })}
                    title="This person's own DVR TV category -- required before they can schedule a series recording from the Portal. Not a shared/connection-wide default -- exclusively theirs."
                  >
                    <option value="">DVR TV category… (required to schedule series)</option>
                    {seriesCategories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                  </select>
                  <button
                    type="button" className="text-muted-foreground hover:text-foreground"
                    title="Create a new TV category for this person" disabled={quickCreateCategory.isPending}
                    onClick={async () => {
                      const username = dispatcharrUsersQuery.data?.find((u) => u.id === Number(dvrLimitForm.dispatcharr_user_id))?.username
                      const id = await promptNewCategory('series', username ? `${username} DVR TV Shows` : undefined)
                      if (id) setDvrLimitForm((f) => ({ ...f, default_series_category_id: String(id) }))
                    }}
                  >
                    <Plus size={13} />
                  </button>
                  <Button
                    size="sm"
                    disabled={!dvrLimitForm.dispatcharr_user_id || addDvrUserLimit.isPending}
                    onClick={() => addDvrUserLimit.mutate()}
                  >
                    {addDvrUserLimit.isPending ? <Loader2 size={12} className="animate-spin" /> : <><Plus size={12} className="mr-1" /> Add</>}
                  </Button>
                </div>
                {dvrLimitError && <p className="text-xs text-destructive">{dvrLimitError}</p>}
              </SectionCard>

              <SectionCard title="Portal Access" description="Configure portal access and user-facing settings." icon={<ShieldCheck size={14} />}>
                <p className="text-sm text-muted-foreground">
                  Lets a person log into their own DVR portal -- schedule recordings, see their upcoming recordings and
                  usage, browse what they've recorded -- through a login that's separate from both this admin panel and
                  Dispatcharr itself, with mandatory authenticator-app MFA. Create one per person below; they'll pick up
                  from there with the username/password you set (and enroll MFA themselves on first login).
                </p>
                {portalAccountsQuery.data && !portalAccountsQuery.data.length && (
                  <p className="text-xs text-muted-foreground">No portal accounts yet.</p>
                )}
                <div className="space-y-1.5">
                  {portalAccountsQuery.data?.map((acct) => {
                    const liveUser = dispatcharrUsersQuery.data?.find((u) => u.id === acct.dispatcharr_user_id)
                    return (
                      <div key={acct.id} className="flex items-center gap-2 text-xs rounded-lg border border-border bg-card px-3 py-2 shadow-sm">
                        <div className="flex-1 min-w-0 truncate">
                          <span className="font-semibold">{acct.username}</span>{' '}
                          <span className="text-muted-foreground">— {liveUser?.username ?? `user ${acct.dispatcharr_user_id}`}</span>
                        </div>
                        <input
                          className={inputCls('w-36')}
                          type="email"
                          placeholder="Email (optional)"
                          defaultValue={acct.email ?? ''}
                          key={`email-${acct.id}-${acct.email}`}
                          title="Where this person's own DVR quota warnings go, if SMTP is set up in Settings."
                          onBlur={(e) => {
                            const v = e.target.value.trim() || null
                            if (v !== acct.email) updatePortalAccountEmail.mutate({ id: acct.id, email: v })
                          }}
                        />
                        <StatusPill
                          label={acct.totp_enabled ? 'MFA enrolled' : 'MFA not set up'}
                          tone={acct.totp_enabled ? 'success' : 'warning'}
                        />
                        <Button
                          size="sm" variant="outline"
                          onClick={() => {
                            const pw = prompt(`New password for "${acct.username}":`)
                            if (pw) resetPortalAccountPassword.mutate({ id: acct.id, password: pw })
                          }}
                        >
                          Reset password
                        </Button>
                        {!!acct.totp_enabled && (
                          <Button
                            size="sm" variant="outline"
                            onClick={() => { askConfirm(`Reset MFA for "${acct.username}"? They'll need to re-enroll on their next login.`, () => resetPortalAccountMfa.mutate(acct.id)) }}
                          >
                            Reset MFA
                          </Button>
                        )}
                        <button
                          title="Delete this portal account"
                          className="text-muted-foreground hover:text-destructive p-1"
                          onClick={() => { askConfirm(`Delete portal account "${acct.username}"?`, () => deletePortalAccount.mutate(acct.id)) }}
                        >
                          <Trash2 size={12} />
                        </button>
                      </div>
                    )
                  })}
                </div>
                <div className="border-t border-border pt-2 flex flex-wrap items-center gap-1.5">
                  <select
                    className={inputCls()}
                    value={portalAccountForm.dispatcharr_user_id}
                    onChange={(e) => setPortalAccountForm({ ...portalAccountForm, dispatcharr_user_id: e.target.value })}
                  >
                    <option value="">Person…</option>
                    {dispatcharrUsersQuery.data?.map((u) => <option key={u.id} value={u.id}>{u.username}</option>)}
                  </select>
                  <input
                    className={inputCls('w-32')}
                    placeholder="Portal username"
                    value={portalAccountForm.username}
                    onChange={(e) => setPortalAccountForm({ ...portalAccountForm, username: e.target.value })}
                  />
                  <input
                    className={inputCls('w-32')}
                    type="password"
                    placeholder="Initial password"
                    value={portalAccountForm.password}
                    onChange={(e) => setPortalAccountForm({ ...portalAccountForm, password: e.target.value })}
                  />
                  <input
                    className={inputCls('w-40')}
                    type="email"
                    placeholder="Email (optional)"
                    value={portalAccountForm.email}
                    onChange={(e) => setPortalAccountForm({ ...portalAccountForm, email: e.target.value })}
                    title="Where their own DVR quota warnings go, if you set up SMTP in Settings. They can also add/change this themselves later."
                  />
                  <Button
                    size="sm"
                    disabled={!portalAccountForm.dispatcharr_user_id || !portalAccountForm.username || !portalAccountForm.password || createPortalAccount.isPending}
                    onClick={() => createPortalAccount.mutate()}
                  >
                    {createPortalAccount.isPending ? <Loader2 size={12} className="animate-spin" /> : <><Plus size={12} className="mr-1" /> Add</>}
                  </Button>
                </div>
                {portalAccountError && <p className="text-xs text-destructive">{portalAccountError}</p>}
              </SectionCard>
              </>
            )}

            {dvrSubTab === 'library' && (
              <SectionCard title="DVR Library" description="Review recordings and imported DVR media." icon={<HardDriveDownload size={14} />}>
                <p className="text-sm text-muted-foreground">
                  Everything this provider has recorded and imported into the pool. Deleting here only removes this
                  provider's own copy -- if the same title is also sourced from somewhere else, that copy is
                  untouched.
                </p>
                <div className="flex items-center gap-0.5 rounded border border-border p-0.5 w-fit">
                  {(['movies', 'series'] as const).map((t) => (
                    <button
                      key={t}
                      onClick={() => setDvrLibraryTab(t)}
                      className={`px-2.5 py-1 rounded text-xs transition-colors capitalize ${
                        dvrLibraryTab === t ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:text-foreground hover:bg-accent'
                      }`}
                    >
                      {t}
                    </button>
                  ))}
                </div>

                {dvrLibraryTab === 'movies' ? (
                  <div className="space-y-2">
                    {dvrLibraryMoviesQuery.isLoading && <p className="text-xs text-muted-foreground">Loading…</p>}
                    {dvrLibraryMoviesQuery.data && !dvrLibraryMoviesQuery.data.items.length && (
                      <p className="text-xs text-muted-foreground">No movies from this provider yet.</p>
                    )}
                    {dvrLibraryMoviesQuery.data?.total != null && dvrLibraryMoviesQuery.data.total > dvrLibraryMoviesQuery.data.items.length && (
                      <p className="text-[11px] text-muted-foreground">Showing {dvrLibraryMoviesQuery.data.items.length} of {dvrLibraryMoviesQuery.data.total}.</p>
                    )}
                    <div className="grid gap-3" style={{ gridTemplateColumns: 'repeat(auto-fill, minmax(140px, 1fr))' }}>
                      {dvrLibraryMoviesQuery.data?.items.map((m) => {
                        const src = m.sources.find((s) => s.provider_id === recordingProfilesProviderId)
                        const ext = src?.container_extension || 'mp4'
                        return (
                          <div key={m.id} className="rounded-xl border border-border bg-card overflow-hidden shadow-sm hover:shadow-lg hover:-translate-y-0.5 hover:border-primary/40 transition-all relative group">
                            <div className="relative">
                              <PosterThumb
                                url={m.poster_url}
                                item={{ kind: 'movie', id: m.id }}
                                className="w-full aspect-[2/3] object-cover"
                                fallback={<LibraryGlyph seed={m.id} name={m.name} />}
                              />
                              <div className="absolute inset-x-0 bottom-0 h-2/3 bg-gradient-to-t from-black/85 via-black/35 to-transparent pointer-events-none" />
                              <div className="absolute inset-x-0 bottom-0 p-2.5 text-white pointer-events-none">
                                <p className="font-bold text-[13px] leading-tight line-clamp-2 drop-shadow">{m.name}</p>
                                <p className="text-[11px] text-white/70 mt-0.5">{m.year ?? ''}</p>
                              </div>
                              {src && (
                                <div className="absolute bottom-14 right-1.5 z-10 opacity-0 group-hover:opacity-100 transition-opacity bg-background/85 rounded">
                                  <PlayButton
                                    url={buildPreviewSourceUrl('movie', src.id, ext, xcCredentialsQuery.data)}
                                    transcodedUrl={buildTranscodedPreviewSourceUrl('movie', src.id, xcCredentialsQuery.data)}
                                    hlsUrl={buildHlsPreviewSourceUrl('movie', src.id, xcCredentialsQuery.data)}
                                    title={m.name}
                                  />
                                </div>
                              )}
                              <button
                                title="Remove this provider's copy from the pool"
                                className="absolute top-1.5 right-1.5 z-10 bg-background/85 rounded p-1 text-muted-foreground hover:text-destructive"
                                disabled={!src || deleteDvrMovieSource.isPending}
                                onClick={() => { if (src) askConfirm(`Remove "${m.name}" from the DVR pool? This can't be undone.`, () => deleteDvrMovieSource.mutate({ movieId: m.id, sourceId: src.id })) }}
                              >
                                <Trash2 size={12} />
                              </button>
                            </div>
                            <div className="px-2.5 py-1.5 flex items-center gap-1 flex-wrap text-[10.5px] text-muted-foreground border-t border-border/60">
                              {src && <span>{ext.toUpperCase()}{src.file_size_bytes != null && ` · ${formatFileSize(src.file_size_bytes)}`}</span>}
                              {m.sources.length > 1 && <span>+{m.sources.length - 1} other</span>}
                            </div>
                          </div>
                        )
                      })}
                    </div>
                  </div>
                ) : (
                  <div className="space-y-2">
                    {dvrLibrarySeriesQuery.isLoading && <p className="text-xs text-muted-foreground">Loading…</p>}
                    {(() => {
                      const groups = (dvrLibrarySeriesQuery.data?.items ?? [])
                        .map((s) => ({
                          series: s,
                          rows: s.episodes.flatMap((e) => e.sources.filter((src) => src.provider_id === recordingProfilesProviderId).map((src) => ({ episode: e, source: src }))),
                        }))
                        .filter((g) => g.rows.length > 0)
                      if (dvrLibrarySeriesQuery.data && !groups.length) {
                        return <p className="text-xs text-muted-foreground">No episodes from this provider yet.</p>
                      }
                      return (
                        <div className="grid gap-3" style={{ gridTemplateColumns: 'repeat(auto-fill, minmax(140px, 1fr))' }}>
                          {groups.map(({ series, rows }) => (
                            <DvrLibrarySeriesCard
                              key={series.id} series={series} rows={rows}
                              providerId={recordingProfilesProviderId!} qc={qc} xcCredentials={xcCredentialsQuery.data}
                              deleteDvrEpisodeSource={deleteDvrEpisodeSource}
                            />
                          ))}
                        </div>
                      )
                    })()}
                  </div>
                )}
              </SectionCard>
            )}

            {dvrSubTab === 'missing' && (
              <SectionCard title="Missing Episodes" description="Find episodes missing from configured libraries." icon={<Search size={14} />}>
                <p className="text-sm text-muted-foreground">
                  Every gap across every monitored show with an active recording rule -- not just ones this provider
                  has already recorded an episode for. Unmonitor a rule (the eye icon under Scheduled) to keep a show
                  off this list without cancelling its recordings. Find runs the same cascade everywhere: pool
                  backfill first, then this show's own known channel, then a cross-channel search, then flags it for
                  review.
                </p>
                {(() => {
                  const monitoredRules = (recordingProfilesQuery.data ?? []).filter((rp) => rp.monitored)
                  if (recordingProfilesQuery.data && !recordingProfilesQuery.data.length) {
                    return <p className="text-xs text-muted-foreground">No recording rules yet -- add one under Scheduled first.</p>
                  }
                  if (recordingProfilesQuery.data && !monitoredRules.length) {
                    return <p className="text-xs text-muted-foreground">Every rule is unmonitored -- toggle one back on under Scheduled to see its gaps here.</p>
                  }
                  return (
                    <div className="space-y-2">
                      {monitoredRules.map((rp) => (
                        recordingProfilesProviderId != null && (
                          <RuleMissingBlock key={rp.id} rule={rp} providerId={recordingProfilesProviderId} qc={qc} />
                        )
                      ))}
                    </div>
                  )
                })()}
              </SectionCard>
            )}

            {dvrSubTab === 'metrics' && (
              <>
                <SectionCard title="People" description="Review people metadata linked to catalog titles." icon={<Users size={14} />}>
                  <p className="text-sm text-muted-foreground">
                    Storage and real watch activity per person, from Dispatcharr's own live connection stats
                    (confirmed live it carries a real per-person identity, polled into history in the background).
                  </p>
                  {dvrUserLimitsQuery.data && !dvrUserLimitsQuery.data.length && (
                    <p className="text-xs text-muted-foreground">No one has DVR limits configured under Users yet -- nothing to show metrics for.</p>
                  )}
                  <div className="space-y-1">
                    {dvrUserLimitsQuery.data?.map((lim) => {
                      const usage = dvrUserUsageQuery.data?.[lim.id]
                      const usageGB = usage != null ? (usage.total_bytes / 1024 ** 3) : null
                      const virtualGB = usage != null ? (usage.virtual_bytes / 1024 ** 3) : null
                      const ruleCount = recordingProfilesQuery.data?.filter((rp) => rp.dispatcharr_user_id === lim.dispatcharr_user_id).length ?? 0
                      const sessions = (watchSessionsQuery.data ?? []).filter((w) => w.dispatcharr_user_id === lim.dispatcharr_user_id)
                      const lastSeen = sessions.length ? Math.max(...sessions.map((s) => Number(s.last_seen_at))) : null
                      return (
                        <div key={lim.id} className="flex items-center gap-1.5 text-xs rounded-lg border border-border bg-card px-3 py-2 shadow-sm">
                          <span className="flex-1">
                            <span className="font-semibold">{lim.dispatcharr_username}</span>{' '}
                            <span className="text-muted-foreground">
                              — {usageGB != null ? `${usageGB.toFixed(1)}GB used` : 'usage unknown'}
                              {virtualGB != null && virtualGB > 0.01 && ` (${virtualGB.toFixed(1)}GB virtual)`}
                              {' · '}{ruleCount} recording rule{ruleCount === 1 ? '' : 's'}
                              {' · '}{sessions.length} watch session{sessions.length === 1 ? '' : 's'} logged
                              {lastSeen != null && <> · last watched {new Date(lastSeen * 1000).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })}</>}
                            </span>
                          </span>
                        </div>
                      )
                    })}
                  </div>
                </SectionCard>

                <SectionCard title="Recording Load by Channel" description="See recording demand across channels." icon={<CalendarClock size={14} />}>
                  <p className="text-sm text-muted-foreground">How many active recording rules target each channel -- useful for spotting one channel carrying most of the load, or a rule pointed at the wrong channel.</p>
                  {(() => {
                    const byChannel = new Map<number, number>()
                    for (const rp of recordingProfilesQuery.data ?? []) {
                      if (!rp.channel_id) continue
                      byChannel.set(rp.channel_id, (byChannel.get(rp.channel_id) ?? 0) + 1)
                    }
                    const rows = [...byChannel.entries()].sort((a, b) => b[1] - a[1])
                    if (!rows.length) return <p className="text-xs text-muted-foreground">No channel-scoped recording rules yet.</p>
                    return (
                      <div className="space-y-1">
                        {rows.map(([channelId, count]) => (
                          <div key={channelId} className="flex items-center gap-1.5 text-xs rounded-lg border border-border bg-card px-3 py-2 shadow-sm">
                            <span className="flex-1">channel {channelId}</span>
                            <Chip>{count} rule{count === 1 ? '' : 's'}</Chip>
                          </div>
                        ))}
                      </div>
                    )
                  })()}
                </SectionCard>

                <SectionCard title="Rule Health" description="Check recording rule coverage and health." icon={<CalendarDays size={14} />}>
                  <p className="text-sm text-muted-foreground">
                    On-demand check only -- re-searches each rule's own channel right now. 0 matches means either a
                    genuine hiatus/break or something worth a closer look, not necessarily broken.
                  </p>
                  {recordingProfilesQuery.data && !recordingProfilesQuery.data.length && (
                    <p className="text-xs text-muted-foreground">No recording rules yet.</p>
                  )}
                  <div className="space-y-1">
                    {recordingProfilesQuery.data?.map((rp) => {
                      const health = ruleHealth[rp.id]
                      return (
                        <div key={rp.id} className="flex items-center gap-1.5 text-xs rounded-lg border border-border bg-card px-3 py-2 shadow-sm">
                          <span className="flex-1 truncate">
                            <span className="font-semibold">{rp.label}</span>{' '}
                            <span className="text-muted-foreground">— "{rp.title}"</span>
                          </span>
                          {health && !health.checking && (
                            health.matches < 0
                              ? <StatusPill tone="destructive" label="check failed" />
                              : health.matches === 0
                                ? <StatusPill tone="warning" label="no upcoming matches" />
                                : <StatusPill tone="success" label={`${health.matches} upcoming match${health.matches === 1 ? '' : 'es'}`} />
                          )}
                          <Button size="sm" variant="outline" disabled={!rp.channel_id || health?.checking} onClick={() => checkRuleHealth(rp)}>
                            {health?.checking ? <Loader2 size={12} className="animate-spin" /> : 'Check'}
                          </Button>
                        </div>
                      )
                    })}
                  </div>
                </SectionCard>

                <SectionCard title="Unresolved Missing Episodes" description="Review missing episodes needing manual resolution." icon={<Search size={14} />}>
                  <p className="text-sm text-muted-foreground">
                    Episodes the DVR Library's "Find" action couldn't locate anywhere -- not already in the pool, and
                    no EPG airing found either. Worth checking manually against Plex/Emby/Jellyfin if configured.
                  </p>
                  {unresolvedMissingEpisodesQuery.data && !unresolvedMissingEpisodesQuery.data.length && (
                    <p className="text-xs text-muted-foreground">Nothing flagged.</p>
                  )}
                  <div className="space-y-1">
                    {unresolvedMissingEpisodesQuery.data?.map((u) => (
                      <div key={u.id} className="flex items-center gap-1.5 text-xs rounded-lg border border-border bg-card px-3 py-2 shadow-sm">
                        <span className="flex-1 truncate">
                          <span className="font-semibold">{u.series_name}</span>{' '}
                          <span className="text-muted-foreground">
                            S{u.season_number}E{u.episode_number}{u.episode_name ? ` — ${u.episode_name}` : ''}
                          </span>
                        </span>
                        <Chip>flagged {new Date(Number(u.checked_at) * 1000).toLocaleDateString()}</Chip>
                      </div>
                    ))}
                  </div>
                </SectionCard>

                <SectionCard title="Failed Recording Replacements" description="Review failed recording replacement attempts." icon={<CalendarClock size={14} />}>
                  <p className="text-sm text-muted-foreground">
                    Recordings Dispatcharr scheduled and attempted but that genuinely failed -- Dispatcharr never
                    retries these on its own. VOD & DVR Manager looks for the same episode's next airing on any channel in
                    that person's own lineup and reschedules it there automatically; "unresolved" is retried every
                    poll cycle rather than given up on.
                  </p>
                  {dvrRecordingFailuresQuery.data && !dvrRecordingFailuresQuery.data.length && (
                    <p className="text-xs text-muted-foreground">None detected.</p>
                  )}
                  <div className="space-y-1">
                    {dvrRecordingFailuresQuery.data?.map((f) => (
                      <div key={f.id} className="flex items-center gap-1.5 text-xs rounded-lg border border-border bg-card px-3 py-2 shadow-sm">
                        <span className="flex-1 truncate">
                          <span className="font-semibold">{f.title}</span>{' '}
                          {f.season_number != null && f.episode_number != null && (
                            <span className="text-muted-foreground">S{f.season_number}E{f.episode_number}</span>
                          )}{' '}
                          <span className="text-muted-foreground">— was channel {f.original_channel_id ?? '?'}</span>
                        </span>
                        {f.outcome === 'rescheduled' ? (
                          <StatusPill label={`rescheduled -> channel ${f.replacement_channel_id}`} tone="success" />
                        ) : (
                          <StatusPill label="unresolved" tone="warning" />
                        )}
                        <Chip>detected {new Date(Number(f.detected_at) * 1000).toLocaleDateString()}</Chip>
                      </div>
                    ))}
                  </div>
                </SectionCard>
              </>
            )}
          </>
        )}
      </>
      )}

      {activeTab === 'curation' && (
      <>
      <SectionCard title="Orphan Checker" description="Find files or records no longer linked to catalog items." icon={<Trash2 size={14} />}>
        <p className="text-xs text-muted-foreground">
          Finds dead rows a provider deletion (or a bug) can leave behind: series whose only source provider no
          longer exists, and movies/episodes with zero sources at all. Doesn't flag series with no episodes yet —
          that's normal for anything not yet lazily enriched, not broken.
        </p>
        <div className="flex items-center gap-1.5">
          <Button size="sm" variant="outline" disabled={orphansQuery.isFetching} onClick={() => orphansQuery.refetch()}>
            {orphansQuery.isFetching ? <Loader2 size={12} className="animate-spin mr-1" /> : <RefreshCw size={12} className="mr-1" />}
            Scan
          </Button>
          {!!orphansQuery.data && (
            <>
              {(() => {
                const total = orphansQuery.data.orphaned_series.count + orphansQuery.data.sourceless_movies.count + orphansQuery.data.sourceless_episodes.count
                return total === 0
                  ? <span className="text-xs text-muted-foreground">Clean — nothing found.</span>
                  : (
                    <Button
                      size="sm" variant="outline" className="text-destructive" disabled={purgeOrphans.isPending}
                      onClick={() => { askConfirm(`Delete ${total} orphaned/sourceless row(s)? This can't be undone.`, () => purgeOrphans.mutate()) }}
                    >
                      {purgeOrphans.isPending ? <Loader2 size={12} className="animate-spin mr-1" /> : <Trash2 size={12} className="mr-1" />}
                      Delete {total} orphan{total === 1 ? '' : 's'}
                    </Button>
                  )
              })()}
            </>
          )}
        </div>
        {purgeOrphans.isSuccess && !!purgeOrphans.data && (
          <p className="text-sm text-foreground">
            Deleted {purgeOrphans.data.series_deleted} series, {purgeOrphans.data.movies_deleted} movies, {purgeOrphans.data.episodes_deleted} episodes.
          </p>
        )}
        {purgeOrphans.isError && (
          <p className="text-sm text-foreground">The cleanup did not finish. Scan again to see what is left.</p>
        )}
        {!!orphansQuery.data && (
          <div className="space-y-1.5">
            <div className="flex items-center gap-2 rounded-lg border border-border bg-card px-3 py-2 text-xs shadow-sm">
              <StatusPill tone={orphansQuery.data.orphaned_series.count ? 'warning' : 'success'} label="Orphaned series" />
              <span className="flex-1 text-muted-foreground truncate">
                {orphansQuery.data.orphaned_series.count} -- dead provider reference
                {!!orphansQuery.data.orphaned_series.sample.length && ` · e.g. ${orphansQuery.data.orphaned_series.sample.slice(0, 5).map((s) => s.name).join(', ')}`}
              </span>
            </div>
            <div className="flex items-center gap-2 rounded-lg border border-border bg-card px-3 py-2 text-xs shadow-sm">
              <StatusPill tone={orphansQuery.data.sourceless_movies.count ? 'warning' : 'success'} label="Sourceless movies" />
              <span className="flex-1 text-muted-foreground truncate">
                {orphansQuery.data.sourceless_movies.count}
                {!!orphansQuery.data.sourceless_movies.sample.length && ` -- e.g. ${orphansQuery.data.sourceless_movies.sample.slice(0, 5).map((s) => s.name).join(', ')}`}
              </span>
            </div>
            <div className="flex items-center gap-2 rounded-lg border border-border bg-card px-3 py-2 text-xs shadow-sm">
              <StatusPill tone={orphansQuery.data.sourceless_episodes.count ? 'warning' : 'success'} label="Sourceless episodes" />
              <span className="flex-1 text-muted-foreground truncate">{orphansQuery.data.sourceless_episodes.count} -- in otherwise-healthy series</span>
            </div>
          </div>
        )}
      </SectionCard>

      <SectionCard title="Uncategorized Checker" description="Find catalog items without a usable category." icon={<Search size={14} />}>
        <p className="text-xs text-muted-foreground">
          Finds movies/series with real sources that still aren't visible to Dispatcharr, because they're in zero
          categories -- the catch-all sweep (All Movies/All TV Shows) should normally catch these on its own within
          its interval; a nonzero count here either means it hasn't gotten to them yet (Re-sweep now to force it), or
          they're stuck in Year Review, which only a human can resolve.
        </p>
        <div className="flex items-center gap-1.5">
          <Button size="sm" variant="outline" disabled={uncategorizedQuery.isFetching} onClick={() => uncategorizedQuery.refetch()}>
            {uncategorizedQuery.isFetching ? <Loader2 size={12} className="animate-spin mr-1" /> : <RefreshCw size={12} className="mr-1" />}
            Scan
          </Button>
          {!!uncategorizedQuery.data && (
            <Button size="sm" variant="outline" disabled={resweepUncategorized.isPending} onClick={() => resweepUncategorized.mutate()}>
              {resweepUncategorized.isPending ? <Loader2 size={12} className="animate-spin mr-1" /> : <RefreshCw size={12} className="mr-1" />}
              Re-sweep now
            </Button>
          )}
        </div>
        {!!uncategorizedQuery.data && (
          <div className="space-y-1.5">
            <div className="flex items-center gap-2 rounded-lg border border-border bg-card px-3 py-2 text-xs shadow-sm">
              <StatusPill tone={uncategorizedQuery.data.movies_uncategorized.count ? 'warning' : 'success'} label="Uncategorized movies" />
              <span className="flex-1 text-muted-foreground truncate">
                {uncategorizedQuery.data.movies_uncategorized.count} -- has sources, in zero categories
                {!!uncategorizedQuery.data.movies_uncategorized.sample.length && ` · e.g. ${uncategorizedQuery.data.movies_uncategorized.sample.slice(0, 5).map((s) => s.name).join(', ')}`}
              </span>
            </div>
            <div className="flex items-center gap-2 rounded-lg border border-border bg-card px-3 py-2 text-xs shadow-sm">
              <StatusPill tone={uncategorizedQuery.data.series_uncategorized.count ? 'warning' : 'success'} label="Uncategorized series" />
              <span className="flex-1 text-muted-foreground truncate">
                {uncategorizedQuery.data.series_uncategorized.count} -- has sources, in zero categories
                {!!uncategorizedQuery.data.series_uncategorized.sample.length && ` · e.g. ${uncategorizedQuery.data.series_uncategorized.sample.slice(0, 5).map((s) => s.name).join(', ')}`}
              </span>
            </div>
            <div className="flex items-center gap-2 rounded-lg border border-border bg-card px-3 py-2 text-xs shadow-sm">
              <StatusPill tone={uncategorizedQuery.data.movies_needing_year_review.count ? 'warning' : 'success'} label="Movies needing Year Review" />
              <span className="flex-1 text-muted-foreground truncate">
                {uncategorizedQuery.data.movies_needing_year_review.count} -- resolve in Year Review to unblock
                {!!uncategorizedQuery.data.movies_needing_year_review.sample.length && ` · e.g. ${uncategorizedQuery.data.movies_needing_year_review.sample.slice(0, 5).map((s) => s.name).join(', ')}`}
              </span>
            </div>
            <div className="flex items-center gap-2 rounded-lg border border-border bg-card px-3 py-2 text-xs shadow-sm">
              <StatusPill tone={uncategorizedQuery.data.series_needing_year_review.count ? 'warning' : 'success'} label="Series needing Year Review" />
              <span className="flex-1 text-muted-foreground truncate">
                {uncategorizedQuery.data.series_needing_year_review.count} -- resolve in Year Review to unblock
                {!!uncategorizedQuery.data.series_needing_year_review.sample.length && ` · e.g. ${uncategorizedQuery.data.series_needing_year_review.sample.slice(0, 5).map((s) => s.name).join(', ')}`}
              </span>
            </div>
          </div>
        )}
      </SectionCard>

      <SectionCard title="Language Backfill" description="Recompute language tags and preview existing catalog changes." icon={<Search size={14} />}>
        <p className="text-xs text-muted-foreground">
          Every source's language (used by Enabled Playback Languages, Import Language Exclusion, and Duplicate
          Finder's language matching) is detected from its raw title and provider category. Rows written before that
          detection existed on a given import path -- or classified by a since-fixed version of it -- sit with the
          wrong value until backfilled. Safe to re-run any time; once nothing's missing or outdated it's a no-op.
        </p>
        <div className="flex items-center gap-1.5">
          <Button size="sm" variant="outline" disabled={languageBackfillQuery.isFetching} onClick={() => languageBackfillQuery.refetch()}>
            {languageBackfillQuery.isFetching ? <Loader2 size={12} className="animate-spin mr-1" /> : <RefreshCw size={12} className="mr-1" />}
            Scan
          </Button>
          {!!languageBackfillQuery.data && (() => {
            const countAll = (buckets: Record<string, Record<string, LanguageBackfillBucket>>) =>
              Object.values(buckets).reduce((sum, byCode) => sum + Object.values(byCode).reduce((s, b) => s + b.count, 0), 0)
            const total = countAll(languageBackfillQuery.data.missing) + countAll(languageBackfillQuery.data.outdated)
            return total === 0
              ? <span className="text-xs text-muted-foreground">Clean — nothing to backfill.</span>
              : (
                <Button size="sm" variant="outline" disabled={applyLanguageBackfill.isPending} onClick={() => applyLanguageBackfill.mutate()}>
                  {applyLanguageBackfill.isPending ? <Loader2 size={12} className="animate-spin mr-1" /> : <RefreshCw size={12} className="mr-1" />}
                  Backfill {total} row{total === 1 ? '' : 's'}
                </Button>
              )
          })()}
        </div>
        {!!languageBackfillQuery.data && (
          <div className="space-y-1.5">
            {(['missing', 'outdated'] as const).flatMap((kind) =>
              Object.entries(languageBackfillQuery.data![kind]).map(([table, byCode]) => {
                const count = Object.values(byCode).reduce((s, b) => s + b.count, 0)
                const codes = Object.entries(byCode).sort((a, b) => b[1].count - a[1].count)
                const samples = codes.flatMap(([, b]) => b.sample_titles).slice(0, 5)
                return (
                  <div key={`${kind}-${table}`} className="flex items-center gap-2 rounded-lg border border-border bg-card px-3 py-2 text-xs shadow-sm">
                    <StatusPill tone={count ? 'warning' : 'success'} label={`${table} ${kind}`} />
                    <span className="flex-1 text-muted-foreground truncate">
                      {count} -- {codes.slice(0, 6).map(([code, b]) => `${code}: ${b.count}`).join(', ')}
                      {!!samples.length && ` · e.g. ${samples.join(', ')}`}
                    </span>
                  </div>
                )
              })
            )}
            {Object.keys(languageBackfillQuery.data.missing).length === 0 && Object.keys(languageBackfillQuery.data.outdated).length === 0 && (
              <div className="flex items-center gap-2 rounded-lg border border-border bg-card px-3 py-2 text-xs shadow-sm">
                <StatusPill tone="success" label="Language" />
                <span className="flex-1 text-muted-foreground">Clean — every source already has an up-to-date language.</span>
              </div>
            )}
          </div>
        )}
      </SectionCard>

      <SectionCard title="Language Split" description="Preview and apply language-based catalog separation." icon={<Search size={14} />}>
        <p className="text-xs text-muted-foreground">
          A movie/series with sources in two languages that share no common source got auto-merged together back
          when auto-merging only checked for a shared TMDB id -- before the current auto-merge language gate existed.
          This finds and undoes those: the largest-source language stays on the original entry, every other language
          gets split off into its own new entry with its own sources (and, for series, its own episodes) and the same
          category placements. Run after Language Backfill above -- it depends on accurate per-source language.
          Safe to re-run; once nothing conflicts it's a no-op.
        </p>
        {([
          { label: 'Movies', query: movieLanguageSplitQuery, apply: applyMovieLanguageSplit, idKey: 'movie_id' as const },
          { label: 'Series', query: seriesLanguageSplitQuery, apply: applySeriesLanguageSplit, idKey: 'series_id' as const },
        ]).map(({ label, query, apply, idKey }) => (
          <div key={label} className="space-y-1.5">
            <div className="flex items-center gap-1.5">
              <span className="text-xs font-medium">{label}</span>
              <Button size="sm" variant="outline" disabled={query.isFetching} onClick={() => query.refetch()}>
                {query.isFetching ? <Loader2 size={12} className="animate-spin mr-1" /> : <RefreshCw size={12} className="mr-1" />}
                Scan
              </Button>
              {!!query.data && (
                query.data.count === 0
                  ? <span className="text-xs text-muted-foreground">Clean — nothing to split.</span>
                  : (
                    <Button size="sm" variant="outline" disabled={apply.isPending} onClick={() => apply.mutate()}>
                      {apply.isPending ? <Loader2 size={12} className="animate-spin mr-1" /> : <RefreshCw size={12} className="mr-1" />}
                      Split {query.data.count} {label.toLowerCase()}
                    </Button>
                  )
              )}
            </div>
            {!!query.data && query.data.count > 0 && (
              <div className="space-y-1.5">
                {query.data.sample.map((c) => (
                  <div key={c[idKey]} className="flex items-center gap-2 rounded-lg border border-border bg-card px-3 py-2 text-xs shadow-sm">
                    <StatusPill tone="warning" label={c.name} />
                    <span className="flex-1 text-muted-foreground truncate">
                      {c.groups.map((g) => `${g.languages.join('/')} (${g.source_count})`).join(' vs ')}
                    </span>
                  </div>
                ))}
                {query.data.count > query.data.sample.length && (
                  <p className="text-xs text-muted-foreground">…and {query.data.count - query.data.sample.length} more.</p>
                )}
              </div>
            )}
          </div>
        ))}
      </SectionCard>

      <SectionCard title="Stream Priority" description="Choose how sources are prioritized for playback." icon={<Zap size={14} />}>
        <p className="text-xs text-muted-foreground">
          When a title has sources from more than one provider, which one plays: by provider priority (Providers
          page), by quality (detected from "4K"/"UHD"/"FHD"/"HD" markers in the provider's own stream name or
          category), or a combination. Applies pool-wide, immediately.
        </p>
        <select
          className={inputCls('w-56')}
          value={streamPriorityModeQuery.data?.mode ?? 'provider'}
          disabled={streamPriorityModeQuery.isLoading || setStreamPriorityMode.isPending}
          onChange={(e) => setStreamPriorityMode.mutate(e.target.value)}
        >
          <option value="provider">Provider priority only (default)</option>
          <option value="quality">Quality only</option>
          <option value="quality_then_provider">Quality first, provider priority as tiebreak</option>
          <option value="provider_then_quality">Provider priority first, quality as tiebreak</option>
        </select>
      </SectionCard>

      <SectionCard title="Genre Categories" description="Manage category placement based on TMDB genres." icon={<Tag size={14} />}>
        <p className="text-xs text-muted-foreground">
          Replace provider categories like "EN - ACTION &amp; WAR" with plain genres. Pick genres from your library and
          this creates one smart category for each (named after the genre, rule "genre contains …", so a title in
          several genres appears in each). Names you already have are left alone. TMDB supplies the genres, so run
          enrichment first. To show only these in Dispatcharr, turn off the other groups for the VOD Manager source
          there.
        </p>
        <div className="flex items-center gap-2 flex-wrap">
          <Button size="sm" variant="outline" disabled={loadGenres.isPending} onClick={() => loadGenres.mutate()}>
            {loadGenres.isPending ? <Loader2 size={12} className="animate-spin mr-1" /> : null}
            {genreCounts ? 'Reload genres' : 'Load genres'}
          </Button>
          <label className="flex items-center gap-1 text-xs text-muted-foreground" title="Providers write many odd genre spellings; hiding the rare ones keeps the list usable">
            only genres with at least
            <input className={inputCls('w-16')} type="number" min={1} value={genreMinItems} onChange={(e) => setGenreMinItems(Math.max(1, Number(e.target.value) || 1))} />
            titles
          </label>
          {genreCounts && (
            <>
              <label className="flex items-center gap-1 text-xs"><input type="checkbox" checked={genreTypes.movie} onChange={(e) => setGenreTypes({ ...genreTypes, movie: e.target.checked })} /> Movies</label>
              <label className="flex items-center gap-1 text-xs"><input type="checkbox" checked={genreTypes.series} onChange={(e) => setGenreTypes({ ...genreTypes, series: e.target.checked })} /> TV Shows</label>
            </>
          )}
        </div>
        {genreCounts && (() => {
          const names = Array.from(new Set([...genreCounts.movie, ...genreCounts.series].map((g) => g.genre))).sort((a, b) => a.localeCompare(b))
          const countOf = (list: { genre: string; count: number }[], g: string) => list.find((x) => x.genre === g)?.count ?? 0
          return names.length === 0 ? (
            <p className="text-xs text-muted-foreground">No genres found yet — run TMDB enrichment first.</p>
          ) : (
            <>
              <div className="flex items-center gap-3 text-xs">
                <button className="text-primary hover:underline" onClick={() => setGenrePicked(new Set(names))}>Select all</button>
                <button className="text-primary hover:underline" onClick={() => setGenrePicked(new Set())}>Select none</button>
                <span className="text-muted-foreground">{genrePicked.size} of {names.length} selected</span>
              </div>
              <div className="max-h-56 overflow-y-auto grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-x-4 gap-y-0.5 text-xs">
                {names.map((g) => (
                  <label key={g} className="flex items-center gap-1.5">
                    <input
                      type="checkbox"
                      checked={genrePicked.has(g)}
                      onChange={(e) => { const next = new Set(genrePicked); if (e.target.checked) next.add(g); else next.delete(g); setGenrePicked(next) }}
                    />
                    <span className="truncate">{g}</span>
                    <span className="text-muted-foreground ml-auto">{countOf(genreCounts.movie, g)} movies · {countOf(genreCounts.series, g)} shows</span>
                  </label>
                ))}
              </div>
              <Button
                size="sm"
                disabled={genrePicked.size === 0 || (!genreTypes.movie && !genreTypes.series) || createGenreCategories.isPending}
                onClick={() => { setGenreResult(null); createGenreCategories.mutate() }}
              >
                {createGenreCategories.isPending ? <Loader2 size={12} className="animate-spin mr-1" /> : null}
                Create {genrePicked.size} genre categor{genrePicked.size === 1 ? 'y' : 'ies'}
              </Button>
            </>
          )
        })()}
        {genreResult && <p className="text-xs text-muted-foreground">{genreResult}</p>}
      </SectionCard>

      <SectionCard title="Automatic TMDB Episode Titles" description="Update episode names from TMDB when matches are available." icon={<Sparkles size={14} />}>
        <p className="text-xs text-muted-foreground">
          When a provider adds episodes later, their names often arrive as "Episode 5" or with the season/episode code
          in them. This fills those in from TMDB on its own (hourly, up to 100 series per pass) instead of you
          re-running "Use TMDB episode titles". It only replaces blank or placeholder names — a name your provider
          sent, or one you set or locked, is never changed.
        </p>
        <select
          className={inputCls()}
          style={{ width: '27rem', maxWidth: '100%' }}
          value={autoEpisodeTitlesQuery.data?.mode ?? 'applied'}
          disabled={autoEpisodeTitlesQuery.isLoading || setAutoEpisodeTitles.isPending}
          onChange={(e) => setAutoEpisodeTitles.mutate(e.target.value)}
        >
          <option value="applied">Series I have applied TMDB episode titles to (default)</option>
          <option value="all">Every series with a confirmed TMDB ID</option>
          <option value="off">Off</option>
        </select>
        <div className="flex items-center gap-2 flex-wrap">
          <Button
            size="sm" variant="outline"
            disabled={autoEpisodeTitlesQuery.data?.mode === 'off' || runAutoEpisodeTitles.isPending}
            title="Runs one pass now with the mode above"
            onClick={() => { setAutoEpisodeTitlesRunMsg(null); runAutoEpisodeTitles.mutate() }}
          >
            {runAutoEpisodeTitles.isPending ? <Loader2 size={12} className="animate-spin mr-1" /> : null}
            Run now
          </Button>
          {autoEpisodeTitlesRunMsg && <span className="text-xs text-muted-foreground">{autoEpisodeTitlesRunMsg}</span>}
          {!autoEpisodeTitlesRunMsg && autoEpisodeTitlesQuery.data?.status.last_result && (
            <span className="text-xs text-muted-foreground">
              Last pass {autoEpisodeTitlesQuery.data.status.last_run_at ? new Date(autoEpisodeTitlesQuery.data.status.last_run_at * 1000).toLocaleString() : ''}:
              checked {autoEpisodeTitlesQuery.data.status.last_result.series_checked}, renamed {autoEpisodeTitlesQuery.data.status.last_result.episodes_renamed} episode(s)
            </span>
          )}
        </div>
      </SectionCard>

      <SectionCard title="Client Title Format" description="Choose how titles are formatted for clients." icon={<Type size={14} />}>
        <p className="text-xs text-muted-foreground">
          Controls only what VOD clients (Dispatcharr, TiviMate, etc.) see in the title text — the pool's own name/
          year fields, dedup matching, and Title & Metadata Rules are unaffected. Combine with "Apply TMDB Titles"
          (Movies/TV Shows toolbar) to have clients see TMDB's own canonical title with its year, instead of
          whatever a provider happened to send.
        </p>
        <label className="flex items-center gap-2 text-xs cursor-pointer">
          <input
            type="checkbox"
            checked={!!xcTitleIncludeYearQuery.data?.enabled}
            disabled={xcTitleIncludeYearQuery.isLoading || setXcTitleIncludeYear.isPending}
            onChange={(e) => setXcTitleIncludeYear.mutate(e.target.checked)}
          />
          Append year to titles served to clients, e.g. "Movie Name (2024)"
        </label>
      </SectionCard>

      <SectionCard title="Flagged Content" description="Review content marked for follow-up." icon={<Flag size={14} />}>
        <p className="text-xs text-muted-foreground">
          Items a human reported as "this isn't actually what its label says" -- at the movie/series, episode, or
          single-provider-source level (see the flag icon on any item's detail view). Resolving here just clears
          the flag; fix the actual mismatch (rename, re-match TMDB, move/remove the wrong source) from the item
          itself first.
        </p>
        {!flaggedContentQuery.data?.length && <p className="text-xs text-muted-foreground">Nothing flagged.</p>}
        {!!flaggedContentQuery.data?.length && (
          <table className="w-full text-xs">
            <thead>
              <tr className="text-muted-foreground text-left">
                <th className="pb-1 font-normal">Flagged</th>
                <th className="pb-1 font-normal">Item</th>
                <th className="pb-1 font-normal">Reason</th>
                <th className="pb-1 font-normal"></th>
              </tr>
            </thead>
            <tbody>
              {flaggedContentQuery.data.map((f) => (
                <tr key={`${f.level}-${f.id}`} className="border-t border-border/50">
                  <td className="py-1 pr-2 text-muted-foreground whitespace-nowrap">
                    {f.flagged_at ? new Date(f.flagged_at).toLocaleString() : '—'}
                  </td>
                  <td className="py-1 pr-2">
                    <button
                      className="text-left hover:text-primary underline decoration-dotted"
                      title="Jump to this item's list, filtered by its title"
                      onClick={() => {
                        const isMovie = f.context.movie_id != null
                        setActiveTab(isMovie ? 'movies' : 'series')
                        const name = f.title.split(' — ')[0].split(' S')[0]
                        if (isMovie) { setMovieSearch(name); setMovieOffset(0) } else { setSeriesSearch(name); setSeriesOffset(0) }
                      }}
                    >
                      {f.title}
                    </button>
                    <span className="text-muted-foreground"> ({f.level.replace('_', ' ')})</span>
                  </td>
                  <td className="py-1 pr-2 text-muted-foreground max-w-[20rem] truncate" title={f.reason ?? undefined}>{f.reason}</td>
                  <td className="py-1">
                    <button
                      title="Resolve (clears the flag)"
                      className="text-muted-foreground hover:text-foreground"
                      disabled={resolveFlagged.isPending}
                      onClick={() => resolveFlagged.mutate({ level: f.level, item_id: f.id })}
                    >
                      <X size={12} />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </SectionCard>

      <SectionCard title="Duplicate Finder" description="Find possible duplicate movies and shows for review." icon={<Copy size={14} />}>
        <p className="text-xs text-muted-foreground">
          Finds pool entries that look like the same real title split into two rows: names that only differ by
          cosmetic punctuation (a colon, a dash, quote style), or the same name with years one apart (a provider
          mislabeling a release year). A shared TMDB id confirms a match even across a bigger year gap; a
          conflicting TMDB id rules a pair out entirely. Pick which candidate to keep for each group — the rest
          merge into it (sources, categories, and episodes move over, nothing is lost) — or Ignore a group that
          isn't actually a duplicate so it stops resurfacing.
        </p>
        <label className="flex items-center gap-2 text-xs cursor-pointer">
          <input
            type="checkbox"
            checked={!!dupQualityPrefixMatchingQuery.data?.enabled}
            disabled={dupQualityPrefixMatchingQuery.isLoading || setDupQualityPrefixMatching.isPending}
            onChange={(e) => setDupQualityPrefixMatching.mutate(e.target.checked)}
          />
          Also group quality-tagged titles together (e.g. "4K: Predator" with "Predator") — off by default; once
          merged, Stream Priority's "quality" mode (above) picks the best source automatically
        </label>
        <div className="flex items-center gap-1.5">
          <div className="flex items-center gap-0.5 rounded border border-border p-0.5">
            <button
              className={`px-2 py-0.5 rounded text-xs ${duplicatesContentType === 'movie' ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:text-foreground'}`}
              onClick={() => { setDuplicatesContentType('movie'); setDuplicatesOffset(0); setDuplicatesConfirmJobId(null) }}
            >
              Movies
            </button>
            <button
              className={`px-2 py-0.5 rounded text-xs ${duplicatesContentType === 'series' ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:text-foreground'}`}
              onClick={() => { setDuplicatesContentType('series'); setDuplicatesOffset(0); setDuplicatesConfirmJobId(null) }}
            >
              TV Shows
            </button>
          </div>
          <Button size="sm" variant="outline" disabled={duplicatesQuery.isFetching} onClick={() => { setDuplicatesOffset(0); setDuplicatesConfirmJobId(null); duplicatesQuery.refetch() }}>
            {duplicatesQuery.isFetching ? <Loader2 size={12} className="animate-spin mr-1" /> : <RefreshCw size={12} className="mr-1" />}
            Scan
          </Button>
          <label className="flex items-center gap-1 text-xs text-muted-foreground cursor-pointer" title="Adult titles stay in the library but are hidden from duplicate merge review by default">
            <input type="checkbox" checked={duplicatesHideAdult} onChange={(e) => { setDuplicatesHideAdult(e.target.checked); setDuplicatesOffset(0) }} />
            Hide adult
          </label>
          {duplicatesQuery.data && duplicatesQuery.data.length === 0 && (
            <span className="text-xs text-muted-foreground">Clean — nothing found.</span>
          )}
          {!!duplicatesNeedsReview.length && (
            <>
              <span className="text-xs text-muted-foreground">{duplicatesNeedsReview.length} group{duplicatesNeedsReview.length === 1 ? '' : 's'} need review</span>
              <Pager total={duplicatesNeedsReview.length} limit={DUPLICATES_PAGE_SIZE} offset={duplicatesOffset} onOffset={setDuplicatesOffset} />
            </>
          )}
          {duplicatesMergeResult && <span className="text-xs text-destructive">{duplicatesMergeResult}</span>}
        </div>
        {!!duplicatesQuery.data?.length && (
          <div className="flex items-center gap-1.5 rounded border border-green-500/30 bg-green-500/5 px-2 py-1.5">
            {!duplicatesConfirmJobId ? (
              <>
                <span className="text-xs text-muted-foreground">Check every group in this scan against TMDB -- any group where every candidate shares the same confirmed tmdb_id can merge without a manual pick (preferring whichever candidate's name matches TMDB's own title exactly to decide which one to keep, falling back to the most-sourced candidate when none do).</span>
                <Button size="sm" variant="outline" disabled={startConfirmScan.isPending} onClick={() => startConfirmScan.mutate()}>
                  {startConfirmScan.isPending ? <Loader2 size={12} className="animate-spin mr-1" /> : null}
                  Check TMDB-confirmed matches
                </Button>
              </>
            ) : confirmScanQuery.data?.status === 'running' || !confirmScanQuery.data ? (
              <>
                <span className="text-xs text-muted-foreground flex items-center gap-1">
                  <Loader2 size={12} className="animate-spin" />
                  Checking {confirmScanQuery.data?.checked ?? 0}/{confirmScanQuery.data?.total ?? '…'} against TMDB…
                </span>
                <Button size="sm" variant="outline" onClick={() => { cancelConfirmScan.mutate(); setDuplicatesConfirmJobId(null) }}>
                  Cancel
                </Button>
              </>
            ) : confirmScanQuery.data.status === 'error' ? (
              <span className="text-xs text-destructive">TMDB check failed: {confirmScanQuery.data.error}</span>
            ) : confirmScanQuery.data.status === 'cancelled' ? (
              <span className="text-xs text-muted-foreground">Cancelled.</span>
            ) : (
              <>
                <span className="text-xs text-green-400">✓ {duplicatesConfirmedVisible.length} TMDB-confirmed match{duplicatesConfirmedVisible.length === 1 ? '' : 'es'} found (of {confirmScanQuery.data.total} candidate{confirmScanQuery.data.total === 1 ? '' : 's'} checked{duplicatesHideAdult ? ', adult groups hidden' : ''})</span>
                <Button
                  size="sm"
                  disabled={!duplicatesConfirmedVisible.length || mergeConfirmedDuplicates.isPending}
                  onClick={() => mergeConfirmedDuplicates.mutate()}
                  title="Every candidate here shares a confirmed TMDB id -- no manual pick needed. The kept candidate matched TMDB's own title exactly where possible, otherwise it's whichever had the most sources/placements"
                >
                  {mergeConfirmedDuplicates.isPending ? <Loader2 size={12} className="animate-spin mr-1" /> : null}
                  Merge all confirmed matches ({duplicatesConfirmedVisible.length})
                </Button>
              </>
            )}
            {duplicatesConfirmMergeResult && <span className="text-xs text-muted-foreground">{duplicatesConfirmMergeResult}</span>}
          </div>
        )}
        {confirmScanQuery.data?.status === 'done' && !!duplicatesSecondPass.length && (
          <div className="flex items-center gap-1.5 rounded border border-amber-500/30 bg-amber-500/5 px-2 py-1.5">
            <span className="text-xs text-amber-400">
              ⚠ {duplicatesSecondPass.length} more where only one candidate has a confirmed TMDB id (self-consistent, but no sibling shares it)
            </span>
            <Button
              size="sm"
              variant="outline"
              disabled={mergeSecondPassDuplicates.isPending}
              onClick={() => mergeSecondPassDuplicates.mutate()}
              title="Each group's TMDB-confirmed candidate is kept; the rest (which carry no TMDB id at all) merge into it. Less airtight than the confirmed tier above since nothing corroborates the id, so this is a separate opt-in step"
            >
              {mergeSecondPassDuplicates.isPending ? <Loader2 size={12} className="animate-spin mr-1" /> : null}
              Trust TMDB for these too ({duplicatesSecondPass.length})
            </Button>
            {duplicatesSecondPassMergeResult && <span className="text-xs text-muted-foreground">{duplicatesSecondPassMergeResult}</span>}
          </div>
        )}
        {!!duplicatesPageItems.length && (
          <div className="flex items-center gap-2 flex-wrap rounded border border-primary/30 bg-primary/5 px-2 py-1.5">
            <span className="text-xs text-muted-foreground">
              For groups above with no shared TMDB id, the AI judges from genre/plot whether they're genuinely the
              same title before merging — never a blind name+year guess. Scoped to this page ({duplicatesPageItems.length}{' '}
              group{duplicatesPageItems.length === 1 ? '' : 's'}), since each one can be a real AI call.
            </span>
            <Button
              size="sm" variant="outline" className="h-7 text-xs"
              disabled={bulkAiDuplicates.starting || !!bulkAiDuplicates.job?.running}
              onClick={() => bulkAiDuplicates.start({
                content_type: duplicatesContentType,
                groups: duplicatesPageItems.map((g) => ({ keep_id: g.items[0].id, merge_ids: g.items.slice(1).map((i) => i.id) })),
              })}
            >
              {bulkAiDuplicates.starting || bulkAiDuplicates.job?.running ? <Loader2 size={11} className="animate-spin mr-1" /> : <Sparkles size={11} className="mr-1" />}
              Bulk resolve this page with AI
            </Button>
          </div>
        )}
        {bulkAiDuplicates.startError && <p className="text-xs text-destructive">{bulkAiDuplicates.startError}</p>}
        {bulkAiDuplicates.job && (
          <BulkAiJobSummary
            job={bulkAiDuplicates.job}
            labelFor={(r) => `#${r.keep_id} ← ${(r.merge_ids ?? []).map((id) => `#${id}`).join(', ')}`}
          />
        )}
        {!!duplicatesPageItems.length && (
          // Client-side slice, not a second network round-trip -- the scan
          // already walked the whole pool in one query; thousands of groups
          // in the DOM at once (not just in memory) is what actually made
          // the page unusably slow, so only render one page's worth.
          //
          // space-y-3 (up from space-y-1.5), not just cosmetic: a real user
          // found live 2026-09-17 that two adjacent, CORRECT, separate
          // 2-item groups (an unrelated same-base-name show's AU pair next
          // to its NZ pair) were misread as one 4-item group -- the cards'
          // subtle shared border + ~6px gap gave no reliable boundary. The
          // wider gap here plus each card's own bg-card/shadow (see
          // DuplicateGroupRow) together make the boundary unambiguous. A
          // "Group N of M" text label was tried first but dropped same-day
          // on user feedback -- the card boundary alone reads fine live,
          // the label was redundant clutter once seen in the actual UI.
          <div className="text-xs space-y-3">
            {duplicatesPageItems.map((group) => (
              <DuplicateGroupRow
                key={group.items.map((i) => i.id).join('-')}
                group={group}
                contentType={duplicatesContentType}
                xcCredentials={xcCredentialsQuery.data}
                isPending={mergeDuplicateGroup.isPending}
                onMerge={(keepId, mergeIds) => mergeDuplicateGroup.mutate({ keep_id: keepId, merge_ids: mergeIds })}
                onIgnore={(itemIds) => ignoreDuplicateGroup.mutate(itemIds)}
                isIgnorePending={ignoreDuplicateGroup.isPending}
                tmdbDetails={duplicatesTmdbDetailsQuery.data}
                onIdentitySaved={() => duplicatesQuery.refetch()}
              />
            ))}
          </div>
        )}
      </SectionCard>

      {renderListSection({
        title: 'TMDB Lists', intro: "Auto-populate categories from a public TMDB List (movie + TV watchlists). A list can hold both movies and shows, so each one gets a paired movie category and series category — kept separate because Dispatcharr's movie and TV catalogs are different endpoints.",
        emptyText: 'No TMDB lists linked yet.', groups: tmdbGroups, prefix: 'tmdb_list:', syncTitle: 'Sync from TMDB now',
        idPlaceholder: 'TMDB List ID', form: tmdbListForm, setForm: setTmdbListForm, addMutation: addTmdbList,
      })}

      {renderListSection({
        title: 'MDBList Lists', intro: "Auto-populate categories from a public MDBList list (needs your MDBList API key, saved under Configuration). Like TMDB Lists, each list gets a paired movie category and series category. The list ID is the number in the list's MDBList URL.",
        emptyText: 'No MDBList lists linked yet.', groups: mdblistGroups, prefix: 'mdblist:', syncTitle: 'Sync from MDBList now',
        idPlaceholder: 'MDBList List ID', form: mdblistForm, setForm: setMdblistForm, addMutation: addMdblist,
      })}
      </>
      )}

      {activeTab === 'movies' && (
      <>
      <SectionCard title="Movies" description="Browse and manage movie sources." icon={<Film size={14} />} collapsible={false}>
        <div className="flex items-center gap-1.5 flex-wrap">
          <input
            className={inputCls('w-64')}
            placeholder="Search movies…"
            title="Also matches each source's original provider name, even if a Title & Metadata Rule has since changed the displayed name"
            value={movieSearch}
            onChange={(e) => { setMovieSearch(e.target.value); setMovieOffset(0) }}
          />
          <select
            className={inputCls()}
            value={movieProviderFilter ?? ''}
            onChange={(e) => { setMovieProviderFilter(e.target.value ? Number(e.target.value) : null); setMovieOffset(0) }}
          >
            <option value="">All providers</option>
            {(providersQuery.data ?? []).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
          <Button
            size="sm"
            variant={movieShowArchived ? 'default' : 'outline'}
            onClick={() => { setMovieShowArchived((v) => !v); setMovieOffset(0) }}
            title={movieShowArchived ? 'Showing archived movies — click to return to the active pool' : 'Show only archived movies'}
          >
            <Archive size={12} className="mr-1" />Archived
          </Button>
          <select
            className={inputCls()}
            title="Filter by whether your media server already has the title (Settings → In Library)"
            value={movieInLibrary}
            onChange={(e) => { setMovieInLibrary(e.target.value as '' | 'only' | 'hide'); setMovieOffset(0) }}
          >
            <option value="">In Library: any</option>
            <option value="hide">Hide In Library</option>
            <option value="only">Only In Library</option>
          </select>
          <Button
            size="sm"
            variant={movieNoTmdb ? 'default' : 'outline'}
            onClick={() => { setMovieNoTmdb((v) => !v); setMovieOffset(0) }}
            title={movieNoTmdb ? 'Showing only movies with no TMDB ID — click to show everything' : 'Show only movies that have no TMDB ID yet'}
          >
            No TMDB ID
          </Button>
          <select
            className={inputCls()}
            title="Show only the movies placed in a category"
            value={movieCategoryFilter ?? ''}
            onChange={(e) => { setMovieCategoryFilter(e.target.value ? Number(e.target.value) : null); setMovieSearch(''); setMovieOffset(0) }}
          >
            <option value="">All categories</option>
            {movieCategories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
          {moviesQuery.data && <Pager total={moviesQuery.data.total} limit={MOVIE_LIMIT} offset={movieOffset} onOffset={setMovieOffset} />}
          <PageSizeSelect value={MOVIE_LIMIT} onChange={setMovieLimit} />
        </div>
        <div className="flex items-center gap-1.5 flex-wrap">
          <Button size="sm" variant="outline" onClick={() => setCategoriesModalOpen('movie')}>Manage Categories</Button>
          <Button size="sm" variant="outline" onClick={() => setNeedsReviewModalOpen('movie')}>
            Needs Review{needsReviewQuery.data?.movies.length ? ` (${needsReviewQuery.data.movies.length})` : ''}
          </Button>
          <Button size="sm" variant="outline" onClick={() => setMissingArtworkModalOpen('movie')}>
            Missing Artwork{missingArtworkCountsQuery.data?.movies ? ` (${missingArtworkCountsQuery.data.movies})` : ''}
          </Button>
          <Button size="sm" variant="outline" onClick={() => setLibraryLanguageModalOpen('movie')}>
            Language Filter
          </Button>
          <Button
            size="sm" variant="outline"
            disabled={!!tmdbBulkApply.movie?.running}
            title="Renames every movie with an already-confirmed TMDB id to TMDB's own title/year, wherever it differs from what's stored now -- same effect as the per-movie TMDB-title button, just for the whole library at once"
            onClick={() => askConfirm('Apply TMDB\'s own title to every confirmed movie in the library where it differs? This may take a while for a large library.', () => runBulkApplyTmdbTitles('movie'))}
          >
            {tmdbBulkApply.movie?.running ? <Loader2 size={12} className="mr-1 animate-spin" /> : null}
            Apply TMDB Titles{tmdbBulkApply.movie?.running ? ` (${tmdbBulkApply.movie.renamed} renamed, ${tmdbBulkApply.movie.checked} checked)` : (tmdbBulkApply.movie ? ` (${tmdbBulkApply.movie.renamed} renamed)` : '')}
          </Button>
          {tmdbBulkApply.movie?.error && (
            <>
              <span className="text-xs text-destructive">{tmdbBulkApply.movie.error}</span>
              <Button size="sm" variant="outline" onClick={() => runBulkApplyTmdbTitles('movie', tmdbBulkApply.movie!.afterId)}>
                Resume
              </Button>
            </>
          )}
          {tmdbBulkApply.movie && !tmdbBulkApply.movie.running && !tmdbBulkApply.movie.error && (
            <span className="text-xs text-muted-foreground" title={tmdbBulkApply.movie.errorSamples.join('\n')}>
              {tmdbBulkApply.movie.renamed} renamed, {tmdbBulkApply.movie.noChange} no change needed
              {tmdbBulkApply.movie.errors > 0 ? `, ${tmdbBulkApply.movie.errors} not renamed (see reasons)` : ''}
              {tmdbBulkApply.movie.totalInDb != null ? ` — ${tmdbBulkApply.movie.totalInDb} movies in database` : ''}
            </span>
          )}
          <div className="flex items-center gap-0.5 rounded border border-border p-0.5 ml-auto">
            <button
              title="List view"
              className={`flex items-center p-1 rounded ${movieViewMode === 'list' ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:text-foreground hover:bg-accent'}`}
              onClick={() => setMovieViewMode('list')}
            >
              <List size={12} />
            </button>
            <button
              title="Grid view"
              className={`flex items-center p-1 rounded ${movieViewMode === 'grid' ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:text-foreground hover:bg-accent'}`}
              onClick={() => setMovieViewMode('grid')}
            >
              <LayoutGrid size={12} />
            </button>
          </div>
        </div>
        {movieNoTmdb && <NoTmdbIdHint contentType="movie" onOpenTmdb={() => setActiveTab('tmdb')} onOpenReview={() => setActiveTab('metadata')} />}
        <div className="flex flex-wrap items-center gap-1.5 rounded border border-border/50 bg-muted/30 px-2 py-1.5">
          <span className="text-xs text-muted-foreground">{selectedMovieIds.size} selected · shift-click to select a range</span>
          <button
            className="text-xs text-muted-foreground hover:text-foreground underline decoration-dotted"
            onClick={() => setSelectedMovieIds(new Set((moviesQuery.data?.items ?? []).map((m) => m.id)))}
          >
            Select all visible ({moviesQuery.data?.items.length ?? 0})
          </button>
          <button
            className="text-xs text-muted-foreground hover:text-foreground underline decoration-dotted"
            onClick={() => setSelectedMovieIds(new Set())}
          >
            Clear
          </button>
          <select className={inputCls()} value={bulkMovieTargetCategory} onChange={(e) => setBulkMovieTargetCategory(e.target.value)}>
            <option value="">Place in category…</option>
            {movieCategories.map((c) => <option key={c.id} value={c.id}>{c.name}{c.is_smart ? ' (rule)' : ''}</option>)}
          </select>
          <Button
            size="sm"
            variant="outline"
            disabled={!bulkMovieTargetCategory || selectedMovieIds.size === 0 || bulkPlaceMovies.isPending}
            onClick={() => bulkPlaceMovies.mutate({ category_id: Number(bulkMovieTargetCategory), ids: Array.from(selectedMovieIds) })}
          >
            Place selected ({selectedMovieIds.size})
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={!bulkMovieTargetCategory || !moviesQuery.data?.total || bulkPlaceMovies.isPending || !!movieInLibrary}
            onClick={() => bulkPlaceMovies.mutate({
              category_id: Number(bulkMovieTargetCategory),
              search: movieSearch || undefined,
              source_category_id: movieCategoryFilter ?? undefined,
              source_provider_id: movieProviderFilter ?? undefined,
              no_tmdb: movieNoTmdb || undefined,
            })}
            title="Places every movie matching the current search/category filter, not just this page"
          >
            Place all filtered ({moviesQuery.data?.total ?? 0})
          </Button>
          {movieCategoryFilter != null && (
            <>
              <Button
                size="sm"
                variant="outline"
                disabled={selectedMovieIds.size === 0 || unplaceMovie.isPending}
                title="Takes the selected titles out of the category you are filtering on. They stay in the pool; a smart rule will not put them back."
                onClick={() => askConfirm(`Remove ${selectedMovieIds.size} selected from this category? They stay in the pool.`, () => unplaceMovie.mutate({ ids: Array.from(selectedMovieIds) }))}
              >
                <FolderMinus size={12} className="mr-1" />Remove selected from category ({selectedMovieIds.size})
              </Button>
              <Button
                size="sm"
                variant="outline"
                disabled={!moviesQuery.data?.total || unplaceMovie.isPending || !!movieInLibrary}
                title="Takes every title matching the current filters out of this category, across all pages"
                onClick={() => askConfirm(`Remove all ${moviesQuery.data?.total ?? 0} filtered titles from this category? They stay in the pool.`, () => unplaceMovie.mutate({}))}
              >
                Remove all filtered from category ({moviesQuery.data?.total ?? 0})
              </Button>
              {((movieCategoryExclusionsQuery.data?.movie ?? 0) > 0) && (
                <span className="text-xs text-muted-foreground">
                  {movieCategoryExclusionsQuery.data?.movie} removed title(s) are kept out of this category.{' '}
                  <button className="underline decoration-dotted hover:text-foreground" onClick={() => allowRemovedMovie.mutate()}>Allow them again</button>
                </span>
              )}
            </>
          )}
          {downloadsEnabled && (
            <Button
              size="sm"
              variant="outline"
              disabled={selectedMovieIds.size === 0 || queueDownload.isPending}
              title="Saves the selected movies as files in your download folder (uses the default preset from Download Configuration)"
              onClick={() => queueDownload.mutate({ movie_ids: Array.from(selectedMovieIds) })}
            >
              <Download size={12} className="mr-1" />Download selected ({selectedMovieIds.size})
            </Button>
          )}
          <Button
            size="sm"
            variant="outline"
            disabled={selectedMovieIds.size === 0 || bulkArchiveMovies.isPending}
            onClick={() => bulkArchiveMovies.mutate({ ids: Array.from(selectedMovieIds), archived: !movieShowArchived })}
          >
            {movieShowArchived ? 'Un-archive' : 'Archive'} selected ({selectedMovieIds.size})
          </Button>
          {bulkMovieResult && <span className="text-xs text-muted-foreground">{bulkMovieResult}</span>}
        </div>
        <div className={movieViewMode === 'grid' ? 'grid grid-cols-3 sm:grid-cols-4 md:grid-cols-5 lg:grid-cols-6 gap-2' : 'space-y-2'}>
          {moviesQuery.isFetching && <p className="text-xs text-muted-foreground">Loading…</p>}
          {moviesQuery.data?.items.map((m, i) => (
            <MovieRow
              key={m.id}
              movie={m}
              movieCategories={movieCategories}
              providers={providersQuery.data ?? []}
              qc={qc}
              xcCredentials={xcCredentialsQuery.data}
              selected={selectedMovieIds.has(m.id)}
              onToggleSelect={(shiftKey) => toggleMovieSelected(m.id, i, shiftKey)}
              mode={movieViewMode}
              onToggleArchived={() => toggleMovieArchived.mutate({ id: m.id, archived: !m.review_excluded })}
              onRemoveFromCategory={movieCategoryFilter != null ? () => unplaceMovie.mutate({ ids: [m.id] }) : undefined}
            />
          ))}
        </div>
        {moviesQuery.data && (
          <div className="flex items-center gap-1.5">
            <Pager total={moviesQuery.data.total} limit={MOVIE_LIMIT} offset={movieOffset} onOffset={setMovieOffset} />
            <PageSizeSelect value={MOVIE_LIMIT} onChange={setMovieLimit} />
          </div>
        )}
        <div className="flex items-center gap-1.5 pt-1">
          <input className={inputCls()} placeholder="Movie name" value={movieForm.name} onChange={(e) => setMovieForm({ ...movieForm, name: e.target.value })} />
          <input className={inputCls('w-20')} type="number" placeholder="Year" value={movieForm.year} onChange={(e) => setMovieForm({ ...movieForm, year: e.target.value })} />
          <Button size="sm" disabled={!movieForm.name || addMovie.isPending} onClick={() => addMovie.mutate()}>
            <Plus size={12} className="mr-1" /> Add
          </Button>
        </div>
      </SectionCard>
      </>
      )}

      {activeTab === 'series' && (
      <>
      <SectionCard title="TV Shows" description="Browse and manage show sources." icon={<Tv size={14} />} collapsible={false}>
        <div className="flex items-center gap-1.5 flex-wrap">
          <input
            className={inputCls('w-64')}
            placeholder="Search series…"
            title="Also matches the original provider name, even if a Title & Metadata Rule has since changed the displayed name"
            value={seriesSearch}
            onChange={(e) => { setSeriesSearch(e.target.value); setSeriesOffset(0) }}
          />
          <select
            className={inputCls()}
            value={seriesProviderFilter ?? ''}
            onChange={(e) => { setSeriesProviderFilter(e.target.value ? Number(e.target.value) : null); setSeriesOffset(0) }}
          >
            <option value="">All providers</option>
            {(providersQuery.data ?? []).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
          <Button
            size="sm"
            variant={seriesShowArchived ? 'default' : 'outline'}
            onClick={() => { setSeriesShowArchived((v) => !v); setSeriesOffset(0) }}
            title={seriesShowArchived ? 'Showing archived series — click to return to the active pool' : 'Show only archived series'}
          >
            <Archive size={12} className="mr-1" />Archived
          </Button>
          <select
            className={inputCls()}
            title="Filter by whether your media server already has the title (Settings → In Library)"
            value={seriesInLibrary}
            onChange={(e) => { setSeriesInLibrary(e.target.value as '' | 'only' | 'hide'); setSeriesOffset(0) }}
          >
            <option value="">In Library: any</option>
            <option value="hide">Hide In Library</option>
            <option value="only">Only In Library</option>
          </select>
          <Button
            size="sm"
            variant={seriesNoTmdb ? 'default' : 'outline'}
            onClick={() => { setSeriesNoTmdb((v) => !v); setSeriesOffset(0) }}
            title={seriesNoTmdb ? 'Showing only series with no TMDB ID — click to show everything' : 'Show only series that have no TMDB ID yet'}
          >
            No TMDB ID
          </Button>
          <select
            className={inputCls()}
            title="Show only the TV shows placed in a category"
            value={seriesCategoryFilter ?? ''}
            onChange={(e) => { setSeriesCategoryFilter(e.target.value ? Number(e.target.value) : null); setSeriesSearch(''); setSeriesOffset(0) }}
          >
            <option value="">All categories</option>
            {seriesCategories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
          {seriesQuery.data && <Pager total={seriesQuery.data.total} limit={SERIES_LIMIT} offset={seriesOffset} onOffset={setSeriesOffset} />}
          <PageSizeSelect value={SERIES_LIMIT} onChange={setSeriesLimit} />
        </div>
        <div className="flex items-center gap-1.5 flex-wrap">
          <Button size="sm" variant="outline" onClick={() => setCategoriesModalOpen('series')}>Manage Categories</Button>
          <Button size="sm" variant="outline" onClick={() => setNeedsReviewModalOpen('series')}>
            Needs Review{needsReviewQuery.data?.series.length ? ` (${needsReviewQuery.data.series.length})` : ''}
          </Button>
          <Button size="sm" variant="outline" onClick={() => setMissingArtworkModalOpen('series')}>
            Missing Artwork{missingArtworkCountsQuery.data?.series ? ` (${missingArtworkCountsQuery.data.series})` : ''}
          </Button>
          <Button size="sm" variant="outline" onClick={() => setLibraryLanguageModalOpen('series')}>
            Language Filter
          </Button>
          <Button
            size="sm" variant="outline"
            disabled={!!tmdbBulkApply.series?.running}
            title="Renames every series with an already-confirmed TMDB id to TMDB's own title/year, wherever it differs from what's stored now -- same effect as the per-series TMDB-title button, just for the whole library at once"
            onClick={() => askConfirm('Apply TMDB\'s own title to every confirmed series in the library where it differs? This may take a while for a large library.', () => runBulkApplyTmdbTitles('series'))}
          >
            {tmdbBulkApply.series?.running ? <Loader2 size={12} className="mr-1 animate-spin" /> : null}
            Apply TMDB Titles{tmdbBulkApply.series?.running ? ` (${tmdbBulkApply.series.renamed} renamed, ${tmdbBulkApply.series.checked} checked)` : (tmdbBulkApply.series ? ` (${tmdbBulkApply.series.renamed} renamed)` : '')}
          </Button>
          {tmdbBulkApply.series?.error && (
            <>
              <span className="text-xs text-destructive">{tmdbBulkApply.series.error}</span>
              <Button size="sm" variant="outline" onClick={() => runBulkApplyTmdbTitles('series', tmdbBulkApply.series!.afterId)}>
                Resume
              </Button>
            </>
          )}
          {tmdbBulkApply.series && !tmdbBulkApply.series.running && !tmdbBulkApply.series.error && (
            <span className="text-xs text-muted-foreground" title={tmdbBulkApply.series.errorSamples.join('\n')}>
              {tmdbBulkApply.series.renamed} renamed, {tmdbBulkApply.series.noChange} no change needed
              {tmdbBulkApply.series.errors > 0 ? `, ${tmdbBulkApply.series.errors} not renamed (see reasons)` : ''}
              {tmdbBulkApply.series.totalInDb != null ? ` — ${tmdbBulkApply.series.totalInDb} series in database` : ''}
            </span>
          )}
          <div className="flex items-center gap-0.5 rounded border border-border p-0.5 ml-auto">
            <button
              title="List view"
              className={`flex items-center p-1 rounded ${seriesViewMode === 'list' ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:text-foreground hover:bg-accent'}`}
              onClick={() => setSeriesViewMode('list')}
            >
              <List size={12} />
            </button>
            <button
              title="Grid view"
              className={`flex items-center p-1 rounded ${seriesViewMode === 'grid' ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:text-foreground hover:bg-accent'}`}
              onClick={() => setSeriesViewMode('grid')}
            >
              <LayoutGrid size={12} />
            </button>
          </div>
        </div>
        {seriesNoTmdb && <NoTmdbIdHint contentType="series" onOpenTmdb={() => setActiveTab('tmdb')} onOpenReview={() => setActiveTab('metadata')} />}
        <div className="flex flex-wrap items-center gap-1.5 rounded border border-border/50 bg-muted/30 px-2 py-1.5">
          <span className="text-xs text-muted-foreground">{selectedSeriesIds.size} selected · shift-click to select a range</span>
          <button
            className="text-xs text-muted-foreground hover:text-foreground underline decoration-dotted"
            onClick={() => setSelectedSeriesIds(new Set((seriesQuery.data?.items ?? []).map((s) => s.id)))}
          >
            Select all visible ({seriesQuery.data?.items.length ?? 0})
          </button>
          <button
            className="text-xs text-muted-foreground hover:text-foreground underline decoration-dotted disabled:opacity-50"
            disabled={!seriesQuery.data?.total || selectAllFilteredSeries.isPending}
            title="Selects every series matching the current search, provider, category and No TMDB ID filters, across all pages"
            onClick={() => selectAllFilteredSeries.mutate()}
          >
            {selectAllFilteredSeries.isPending ? 'Selecting…' : `Select all filtered (${seriesQuery.data?.total ?? 0})`}
          </button>
          <button
            className="text-xs text-muted-foreground hover:text-foreground underline decoration-dotted"
            onClick={() => setSelectedSeriesIds(new Set())}
          >
            Clear
          </button>
          <select className={inputCls()} value={bulkSeriesTargetCategory} onChange={(e) => setBulkSeriesTargetCategory(e.target.value)}>
            <option value="">Place in category…</option>
            {seriesCategories.map((c) => <option key={c.id} value={c.id}>{c.name}{c.is_smart ? ' (rule)' : ''}</option>)}
          </select>
          <Button
            size="sm"
            variant="outline"
            disabled={!bulkSeriesTargetCategory || selectedSeriesIds.size === 0 || bulkPlaceSeries.isPending}
            onClick={() => bulkPlaceSeries.mutate({ category_id: Number(bulkSeriesTargetCategory), ids: Array.from(selectedSeriesIds) })}
          >
            Place selected ({selectedSeriesIds.size})
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={!bulkSeriesTargetCategory || !seriesQuery.data?.total || bulkPlaceSeries.isPending || !!seriesInLibrary}
            onClick={() => bulkPlaceSeries.mutate({
              category_id: Number(bulkSeriesTargetCategory),
              search: seriesSearch || undefined,
              source_category_id: seriesCategoryFilter ?? undefined,
              source_provider_id: seriesProviderFilter ?? undefined,
              no_tmdb: seriesNoTmdb || undefined,
            })}
            title="Places every series matching the current search/category filter, not just this page"
          >
            Place all filtered ({seriesQuery.data?.total ?? 0})
          </Button>
          {seriesCategoryFilter != null && (
            <>
              <Button
                size="sm"
                variant="outline"
                disabled={selectedSeriesIds.size === 0 || unplaceSeries.isPending}
                title="Takes the selected titles out of the category you are filtering on. They stay in the pool; a smart rule will not put them back."
                onClick={() => askConfirm(`Remove ${selectedSeriesIds.size} selected from this category? They stay in the pool.`, () => unplaceSeries.mutate({ ids: Array.from(selectedSeriesIds) }))}
              >
                <FolderMinus size={12} className="mr-1" />Remove selected from category ({selectedSeriesIds.size})
              </Button>
              <Button
                size="sm"
                variant="outline"
                disabled={!seriesQuery.data?.total || unplaceSeries.isPending || !!seriesInLibrary}
                title="Takes every title matching the current filters out of this category, across all pages"
                onClick={() => askConfirm(`Remove all ${seriesQuery.data?.total ?? 0} filtered titles from this category? They stay in the pool.`, () => unplaceSeries.mutate({}))}
              >
                Remove all filtered from category ({seriesQuery.data?.total ?? 0})
              </Button>
              {((seriesCategoryExclusionsQuery.data?.series ?? 0) > 0) && (
                <span className="text-xs text-muted-foreground">
                  {seriesCategoryExclusionsQuery.data?.series} removed title(s) are kept out of this category.{' '}
                  <button className="underline decoration-dotted hover:text-foreground" onClick={() => allowRemovedSeries.mutate()}>Allow them again</button>
                </span>
              )}
            </>
          )}
          {downloadsEnabled && (
            <Button
              size="sm"
              variant="outline"
              disabled={selectedSeriesIds.size === 0 || queueDownload.isPending}
              title="Saves the selected shows (every episode) as files in your download folder (uses the default preset from Download Configuration)"
              onClick={() => queueDownload.mutate({ series_ids: Array.from(selectedSeriesIds) })}
            >
              <Download size={12} className="mr-1" />Download selected ({selectedSeriesIds.size})
            </Button>
          )}
          <Button
            size="sm"
            variant="outline"
            disabled={selectedSeriesIds.size === 0 || bulkArchiveSeries.isPending}
            onClick={() => bulkArchiveSeries.mutate({ ids: Array.from(selectedSeriesIds), archived: !seriesShowArchived })}
          >
            {seriesShowArchived ? 'Un-archive' : 'Archive'} selected ({selectedSeriesIds.size})
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={selectedSeriesIds.size === 0 || runBulkEpisodeTitles.isPending}
            onClick={() => runBulkEpisodeTitles.mutate(true)}
            title="Preview filling the selected series' episode names from TMDB (needs a confirmed TMDB match on each)"
          >
            {runBulkEpisodeTitles.isPending ? <Loader2 size={12} className="animate-spin mr-1" /> : null}
            TMDB episode titles ({selectedSeriesIds.size})
          </Button>
          {bulkSeriesResult && <span className="text-xs text-muted-foreground">{bulkSeriesResult}</span>}
          {bulkEpisodeTitles && (
            <div className="w-full flex items-center gap-2 flex-wrap rounded border border-border px-2 py-1.5 text-xs">
              <span>
                {bulkEpisodeTitles.dry_run ? 'Would rename' : 'Renamed'} {bulkEpisodeTitles.episodes_renamed} episode(s) across {bulkEpisodeTitles.series_changed} of {bulkEpisodeTitles.series_checked} series
                {bulkEpisodeTitles.series_without_tmdb ? ` · ${bulkEpisodeTitles.series_without_tmdb} without a TMDB match${bulkEpisodeTitles.without_tmdb_examples?.length ? ` (e.g. ${bulkEpisodeTitles.without_tmdb_examples.join(', ')} — use the No TMDB ID filter to find them)` : ''}` : ''}
                {bulkEpisodeTitles.series_failed ? ` · ${bulkEpisodeTitles.series_failed} failed` : ''}
                {bulkEpisodeTitles.failures.length ? ` (${bulkEpisodeTitles.failures.join('; ')})` : ''}
              </span>
              {bulkEpisodeTitles.dry_run && (
                <>
                  <label className="flex items-center gap-1 text-muted-foreground">
                    <input type="checkbox" checked={bulkEpisodeTitlesReplace} onChange={(e) => { setBulkEpisodeTitlesReplace(e.target.checked); setBulkEpisodeTitles(null) }} />
                    Replace existing names too
                  </label>
                  <Button size="sm" disabled={!bulkEpisodeTitles.episodes_renamed || runBulkEpisodeTitles.isPending} onClick={() => runBulkEpisodeTitles.mutate(false)}>Apply</Button>
                </>
              )}
              <button className="text-muted-foreground hover:text-foreground underline decoration-dotted" onClick={() => setBulkEpisodeTitles(null)}>Dismiss</button>
            </div>
          )}
        </div>
        <div className={seriesViewMode === 'grid' ? 'grid grid-cols-3 sm:grid-cols-4 md:grid-cols-5 lg:grid-cols-6 gap-2' : 'space-y-2'}>
          {seriesQuery.isFetching && <p className="text-xs text-muted-foreground">Loading…</p>}
          {seriesQuery.data?.items.map((s, i) => (
            <SeriesRow
              key={s.id}
              series={s}
              seriesCategories={seriesCategories}
              qc={qc}
              xcCredentials={xcCredentialsQuery.data}
              selected={selectedSeriesIds.has(s.id)}
              onToggleSelect={(shiftKey) => toggleSeriesSelected(s.id, i, shiftKey)}
              mode={seriesViewMode}
              onToggleArchived={() => toggleSeriesArchived.mutate({ id: s.id, archived: !s.review_excluded })}
              onRemoveFromCategory={seriesCategoryFilter != null ? () => unplaceSeries.mutate({ ids: [s.id] }) : undefined}
            />
          ))}
        </div>
        {seriesQuery.data && (
          <div className="flex items-center gap-1.5">
            <Pager total={seriesQuery.data.total} limit={SERIES_LIMIT} offset={seriesOffset} onOffset={setSeriesOffset} />
            <PageSizeSelect value={SERIES_LIMIT} onChange={setSeriesLimit} />
          </div>
        )}
        <div className="flex items-center gap-1.5 pt-1">
          <input className={inputCls()} placeholder="Series name" value={seriesForm.name} onChange={(e) => setSeriesForm({ ...seriesForm, name: e.target.value })} />
          <input className={inputCls('w-20')} type="number" placeholder="Year" value={seriesForm.year} onChange={(e) => setSeriesForm({ ...seriesForm, year: e.target.value })} />
          <Button size="sm" disabled={!seriesForm.name || addSeries.isPending} onClick={() => addSeries.mutate()}>
            <Plus size={12} className="mr-1" /> Add
          </Button>
        </div>
      </SectionCard>
      </>
      )}

      {categoriesModalOpen && (
        <CategoriesModal
          contentType={categoriesModalOpen}
          categories={categoriesModalOpen === 'movie' ? movieCategories : seriesCategories}
          qc={qc}
          onView={(categoryId) => {
            if (categoriesModalOpen === 'movie') { setMovieCategoryFilter(categoryId); setMovieSearch(''); setMovieOffset(0) }
            else { setSeriesCategoryFilter(categoryId); setSeriesSearch(''); setSeriesOffset(0) }
            setCategoriesModalOpen(null)
          }}
          onClose={() => setCategoriesModalOpen(null)}
        />
      )}

      {needsReviewModalOpen && (
        <NeedsReviewModal
          contentType={needsReviewModalOpen}
          items={(needsReviewModalOpen === 'movie' ? needsReviewQuery.data?.movies : needsReviewQuery.data?.series) ?? []}
          qc={qc}
          xcCredentials={xcCredentialsQuery.data}
          onClose={() => setNeedsReviewModalOpen(null)}
        />
      )}
      {missingArtworkModalOpen && (
        <MissingArtworkModal
          contentType={missingArtworkModalOpen}
          qc={qc}
          onClose={() => setMissingArtworkModalOpen(null)}
          onOpenDedicated={() => { setArtworkContentType(missingArtworkModalOpen); setMissingArtworkModalOpen(null); setActiveTab('artwork') }}
        />
      )}
      {libraryLanguageModalOpen && (
        <LibraryLanguageModal
          contentType={libraryLanguageModalOpen}
          qc={qc}
          onClose={() => setLibraryLanguageModalOpen(null)}
        />
      )}

      <ConfirmDialogHost />
      <NotifyDialogHost />
    </div>
  )
}
