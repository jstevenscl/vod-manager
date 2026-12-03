import { useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, Languages, Loader2, Power, RefreshCw, X } from 'lucide-react'
import api from '@/lib/api'
import LanguageAutocleanPanel from '@/components/LanguageAutocleanPanel'
import { ConfirmDialogHost, NotifyDialogHost, notify } from '@/lib/confirm'

type Mismatch = {
  kind: 'movie' | 'episode'
  source_id: number
  item_id: number
  title: string
  year: number | null
  tmdb_id: string | null
  container_extension: string | null
  provider_name: string
  configured_language: string | null
  observed_languages: string[]
  language_probe_confidence: string | null
  language_probed_at: string | null
  season_number?: number
  episode_number?: number
  episode_name?: string | null
  safe_to_apply: boolean
  proposed_language: string | null
  proposed_archive: boolean
  wanted_languages: string[]
}

type Stats = { eligible: { movies: number; series: number; total: number }; pending_review: number; wanted_languages: string[]; history: { day: string; probes: number; mismatches: number; not_needed: number; outside_wanted: number; wanted_only: number; errors: number }[]; provider_history: { provider: string; type: 'M' | 'S'; probes: number; mismatches: number; not_needed: number; outside_wanted: number; wanted_only: number; errors: number }[] }
type ProviderStatus = { provider_id: number; name: string; status: 'normal' | 'gating' | 'blocked'; effective_budget: number; global_budget: number; consecutive_errors: number; tier: number; gated_until: number | null; last_code: string | null; last_detail: string | null }
type CapacityHold = { provider_id: number; provider_name: string; kind: 'movie' | 'episode'; source_id: number; first_attempt_at: number; last_attempt_at: number; next_retry_at: number; hold_reason: string; attempt_count: number; title: string | null; year: number | null; season_number: number | null; episode_number: number | null; episode_name: string | null; retry_due: boolean }
type Report = { enabled_languages: string[]; count: number; results: Mismatch[]; errors?: { source_id: number }[]; capacity_holds?: CapacityHold[]; stats?: Stats; trickle?: { enabled: boolean; interval_seconds: number; daily_max: number | null; checked_today: number; attempts_today: number; deferred_today: number; errors_today: number; probes_per_cycle: number; language_window_max: number | null; language_window_seconds: number; providers?: ProviderStatus[] } }

const NAMES: Record<string, string> = {
  EN: 'English', HI: 'Hindi', FR: 'French', ES: 'Spanish', DE: 'German', IT: 'Italian',
  PT: 'Portuguese', JA: 'Japanese', ZH: 'Chinese', KO: 'Korean', AR: 'Arabic',
  RU: 'Russian', TA: 'Tamil', TE: 'Telugu', ML: 'Malayalam', TH: 'Thai',
}

function languageLabel(code: string | null | undefined) {
  if (!code) return 'Unknown'
  return `${code} — ${NAMES[code] ?? code}`
}

export default function LanguageMismatchReport() {
  const qc = useQueryClient()
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [bulkAction, setBulkAction] = useState<'approved' | 'rejected' | null>(null)
  // KNM: 2026-11-05 - bulk runs used to pop one dialog per row; track progress and show one summary instead.
  const [bulkProgress, setBulkProgress] = useState<{ done: number; total: number; archived: number; updated: number; kept: number; failed: number } | null>(null)
  const bulkRunning = useRef(false)
  const [rowLanguages, setRowLanguages] = useState<Record<string, string>>({})
  const [bulkLanguage, setBulkLanguage] = useState('')
  const [selectionAnchor, setSelectionAnchor] = useState<string | null>(null)
  const [providerFilters, setProviderFilters] = useState<string[]>([])
  const [observedFilters, setObservedFilters] = useState<string[]>([])
  const [capacityProviderFilter, setCapacityProviderFilter] = useState('')
  const [capacityKindFilter, setCapacityKindFilter] = useState<'all' | 'movie' | 'episode'>('all')
  const [capacityRetryFilter, setCapacityRetryFilter] = useState<'all' | 'waiting' | 'due'>('all')
  const [capacityReportOpen, setCapacityReportOpen] = useState(false)
  const [capacitySort, setCapacitySort] = useState<'provider_name' | 'title' | 'first_attempt_at' | 'last_attempt_at' | 'next_retry_at' | 'attempt_count' | 'hold_reason'>('next_retry_at')
  const [capacitySortAsc, setCapacitySortAsc] = useState(true)
  const report = useQuery<Report>({
    queryKey: ['language-mismatch-report'],
    queryFn: () => api.get('/vod/language-mismatch-report/').then((r) => r.data),
    refetchInterval: (query) => query.state.data?.trickle?.enabled ? 30_000 : false,
  })
  const settings = useQuery({ queryKey: ['language-trickle-settings'], queryFn: () => api.get('/vod/language-trickle/settings/').then((r) => r.data) })
  const [form, setForm] = useState({ probes_per_cycle: 15, interval_seconds: 180, daily_limit: '' })
  useEffect(() => {
    if (settings.data) setForm({ probes_per_cycle: settings.data.language_trickle_probes_per_cycle, interval_seconds: settings.data.language_trickle_interval_seconds, daily_limit: settings.data.language_trickle_daily_limit == null ? '' : String(settings.data.language_trickle_daily_limit) })
  }, [settings.data])
  const saveSettings = useMutation({
    mutationFn: () => api.post('/vod/language-trickle/settings/', { probes_per_cycle: Number(form.probes_per_cycle), interval_seconds: Number(form.interval_seconds), daily_limit: form.daily_limit === '' ? null : Number(form.daily_limit) }).then((r) => r.data),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['language-trickle-settings'] }); qc.invalidateQueries({ queryKey: ['language-mismatch-report'] }); notify('Language probe pacing saved.') },
    onError: (e: any) => notify(e?.response?.data?.detail ?? 'Could not save language probe pacing.'),
  })
  const toggleEnabled = useMutation({
    mutationFn: (enabled: boolean) => api.post('/vod/language-trickle/enabled/', { enabled }).then((r) => r.data),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['language-trickle-settings'] }); qc.invalidateQueries({ queryKey: ['language-mismatch-report'] }); notify('Language mismatch monitoring state saved.') },
    onError: (e: any) => notify(e?.response?.data?.detail ?? 'Could not change language mismatch monitoring state.'),
  })
  const unblockProvider = useMutation({
    mutationFn: (providerId: number) => api.post(`/vod/language-trickle/providers/${providerId}/unblock/`).then((r) => r.data),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['language-mismatch-report'] }); notify('Provider returned to normal monitoring.') },
    onError: (e: any) => notify(e?.response?.data?.detail ?? 'Could not unblock provider.'),
  })
  const rows = report.data?.results ?? []
  const errors = report.data?.errors ?? []
  const capacityHolds = report.data?.capacity_holds ?? []
  const filteredCapacityHolds = useMemo(() => capacityHolds
    .filter((hold) => !capacityProviderFilter || hold.provider_name === capacityProviderFilter)
    .filter((hold) => capacityKindFilter === 'all' || hold.kind === capacityKindFilter)
    .filter((hold) => capacityRetryFilter === 'all' || (capacityRetryFilter === 'due' ? hold.retry_due : !hold.retry_due))
    .slice()
    .sort((a, b) => {
      const left = a[capacitySort]
      const right = b[capacitySort]
      const compared = typeof left === 'number' && typeof right === 'number'
        ? left - right
        : String(left).localeCompare(String(right))
      return capacitySortAsc ? compared : -compared
    }), [capacityHolds, capacityProviderFilter, capacityKindFilter, capacityRetryFilter, capacitySort, capacitySortAsc])
  const sortCapacityBy = (column: typeof capacitySort) => {
    if (capacitySort === column) setCapacitySortAsc((asc) => !asc)
    else { setCapacitySort(column); setCapacitySortAsc(true) }
  }
  const capacitySortLabel = (column: typeof capacitySort, label: string) => <button className="text-left hover:text-white" onClick={() => sortCapacityBy(column)}>{label}{capacitySort === column ? (capacitySortAsc ? ' ▲' : ' ▼') : ''}</button>
  const capacityDate = (value: number) => new Date(value * 1000).toLocaleString()
  const key = (r: Mismatch) => `${r.kind}:${r.source_id}`
  const providerOptions = useMemo(() => [...new Set(rows.map((row) => row.provider_name))], [rows])
  const observedOptions = useMemo(() => [...new Set(rows.map((row) => row.observed_languages.join(', ')))], [rows])
  const filteredRows = useMemo(() => rows.filter((row) => (!providerFilters.length || providerFilters.includes(row.provider_name)) && (!observedFilters.length || observedFilters.includes(row.observed_languages.join(', ')))), [rows, providerFilters, observedFilters])
  useEffect(() => {
    setSelected((old) => new Set([...old].filter((id) => rows.some((r) => key(r) === id))))
  }, [rows])

  const decisionMessage = (result: any) => {
    const lang = result.language ? languageLabel(result.language) : 'the observed language'
    if (result.action === 'parent_archived') return `Parent archived; source language set to ${lang}.`
    if (result.action === 'archive_skipped_wanted_source') return `Source language set to ${lang} and hidden; the parent stays active because another source has a wanted language.`
    if (result.action === 'archive_skipped_manual_exclusion') return `Source language set to ${lang}; the parent remains manually excluded.`
    if (result.action === 'language_updated_and_archived') return 'Language updated and item archived.'
    if (result.action === 'language_updated_and_restored') return 'Language updated and item restored.'
    if (result.decision === 'rejected') return 'Mismatch ignored and will not be rechecked.'
    return 'Language updated; no archive was needed.'
  }
  const decide = useMutation({
    mutationFn: ({ row, decision, language }: { row: Mismatch; decision: 'approved' | 'rejected'; language?: string }) =>
      api.post(`/vod/language-mismatch/${row.kind}/${row.source_id}/decision/`, { decision, ...(language ? { language } : {}) }).then((r) => r.data),
    onSuccess: (result) => {
      if (bulkRunning.current) return
      notify(decisionMessage(result))
      qc.invalidateQueries({ queryKey: ['language-mismatch-report'] })
      qc.invalidateQueries({ queryKey: ['vod-notices'] })
    },
    onError: (e: any) => { if (!bulkRunning.current) notify(e?.response?.data?.detail ?? 'Could not record the language decision.') },
  })
  const confirmDecision = (row: Mismatch, decision: 'approved' | 'rejected', language?: string) => {
    if (decision === 'approved' && row.proposed_archive) {
      confirmArchiveParent(row)
      return
    }
    const chosen = language ?? row.proposed_language ?? ''
    const message = decision === 'rejected'
      ? `Keep ${row.title} as-is?\n\nNo language or archive changes will be made. This source will not be checked again.`
      : `Record ${chosen} as the source language for ${row.title}?\n\nThis updates the source label. Parent archive status will follow the other provider sources and your wanted playback languages.`
    if (window.confirm(message)) decide.mutate({ row, decision, ...(decision === 'approved' ? { language: chosen } : {}) })
  }
  const confirmArchiveParent = (row: Mismatch) => {
    if (!window.confirm(`Archive ${row.title}${row.year ? ` (${row.year})` : ''}?\n\nNone of the observed languages (${row.observed_languages.join(', ')}) are wanted. The source will be set to ${languageLabel(row.observed_languages.find((l) => l && l !== 'UNKNOWN'))} and hidden, and the title archived unless another source has a wanted language.`)) return
    decide.mutate({ row, decision: 'approved' })
  }
  const runNow = useMutation({
    mutationFn: () => api.post('/vod/language-trickle/run/').then((r) => r.data),
    onSuccess: (result) => {
      notify(result.targets ? `Language check cycle started for ${result.targets} provider source${result.targets === 1 ? '' : 's'}. Results will appear here when complete.` : 'No eligible language sources are waiting to be checked.')
      qc.invalidateQueries({ queryKey: ['language-mismatch-report'] })
    },
    onError: (e: any) => notify(e?.response?.data?.detail ?? 'Could not start the language check cycle.'),
  })
  const wantedOptions = report.data?.enabled_languages ?? []
  const chosenBulkLanguage = bulkLanguage || wantedOptions[0] || ''
  const canApplyLanguage = (row: Mismatch, language: string) => !row.proposed_archive && (row.wanted_languages ?? []).includes(language)
  const languageTargetCount = rows.filter((r) => selected.has(key(r)) && canApplyLanguage(r, chosenBulkLanguage)).length

  const runBulk = async (decision: 'approved' | 'rejected', all = false, chosen?: string) => {
    const targets = all ? rows : rows.filter((r) => selected.has(key(r)))
    const safeTargets = decision === 'approved' ? targets.filter((r) => chosen ? canApplyLanguage(r, chosen) : r.safe_to_apply) : targets
    const skipped = all ? [] : targets.filter((r) => !safeTargets.includes(r))
    const skippedNote = skipped.length
      ? `${skipped.length} selected source${skipped.length === 1 ? ' was' : 's were'} not changed and ${skipped.length === 1 ? 'stays' : 'stay'} selected: ${chosen ? `the audio does not include ${chosen}, or the proposed action is to archive` : 'choose a language first'}.`
      : ''
    if (!safeTargets.length) { notify(decision === 'approved' ? (chosen ? `None of the selected sources can be set to ${chosen}. Their audio does not include it, or the proposed action is to archive.` : 'No safely proposed actions are selected for approval. Rows with more than one wanted language need a language: pick one and use "Apply to selected".') : 'No mismatches are selected.'); return }
    const archiveCount = safeTargets.filter((row) => row.proposed_archive).length
    const message = decision === 'rejected'
      ? `Keep ${safeTargets.length} selected source${safeTargets.length === 1 ? '' : 's'} as-is? No changes will be made.`
      : chosen
        ? `Record ${chosen} as the source language for ${safeTargets.length} selected source${safeTargets.length === 1 ? '' : 's'}? No parent will be archived.${skippedNote ? `\n\n${skippedNote}` : ''}`
      : archiveCount
        ? `Archive ${archiveCount} title${archiveCount === 1 ? '' : 's'}?\n\nNone of the observed languages (${[...new Set(safeTargets.filter((row) => row.proposed_archive).flatMap((row) => row.observed_languages.filter((l) => l && l !== 'UNKNOWN')))].sort().join(', ')}) are wanted. Each source will be set to its observed language and hidden, and the title archived unless another source has a wanted language.${safeTargets.length > archiveCount ? `\n\n${safeTargets.length - archiveCount} other source${safeTargets.length - archiveCount === 1 ? '' : 's'} will be labeled with the observed language.` : ''}`
        : `Record the observed language for ${safeTargets.length} selected source${safeTargets.length === 1 ? '' : 's'}? No parent will be archived.`
    if (!window.confirm(message)) return
    setBulkAction(decision)
    bulkRunning.current = true
    const tally = { done: 0, total: safeTargets.length, archived: 0, updated: 0, kept: 0, failed: 0 }
    setBulkProgress({ ...tally })
    try {
      for (const row of safeTargets) {
        try {
          const result = await decide.mutateAsync({ row, decision, ...(decision === 'approved' && !row.proposed_archive && (chosen ?? row.proposed_language) ? { language: chosen ?? row.proposed_language ?? undefined } : {}) })
          if (result.decision === 'rejected') tally.kept += 1
          else if (result.action === 'parent_archived' || result.action === 'language_updated_and_archived') tally.archived += 1
          else tally.updated += 1
        } catch {
          tally.failed += 1
        }
        tally.done += 1
        setBulkProgress({ ...tally })
      }
      setSelected(new Set(skipped.map(key)))
      setSelectionAnchor(null)
    } finally {
      bulkRunning.current = false
      setBulkAction(null)
      setBulkProgress(null)
      qc.invalidateQueries({ queryKey: ['language-mismatch-report'] })
      qc.invalidateQueries({ queryKey: ['vod-notices'] })
      notify(decision === 'rejected'
        ? `Done: ${tally.kept} kept as-is${tally.failed ? `, ${tally.failed} failed` : ''}.`
        : [
            tally.archived && `${tally.archived} parent${tally.archived === 1 ? '' : 's'} archived; source language set to the observed language.`,
            tally.updated && `${tally.updated} source${tally.updated === 1 ? '' : 's'} relabeled; title stays available (another feed has a wanted language).`,
            tally.failed && `${tally.failed} failed; ${tally.failed === 1 ? 'it remains' : 'they remain'} in the report.`,
            skippedNote,
          ].filter(Boolean).join('\n\n') || 'No changes were made.')
    }
  }

  const toggleRowSelection = (row: Mismatch, index: number, event: React.ChangeEvent<HTMLInputElement>) => {
    const id = key(row)
    const shiftKey = (event.nativeEvent as Event & { shiftKey?: boolean }).shiftKey === true
    setSelected((old) => {
      const next = new Set(old)
      const anchorIndex = shiftKey && selectionAnchor
        ? filteredRows.findIndex((candidate) => key(candidate) === selectionAnchor)
        : -1
      if (anchorIndex >= 0) {
        const start = Math.min(anchorIndex, index)
        const end = Math.max(anchorIndex, index)
        for (let i = start; i <= end; i += 1) {
          const rangeId = key(filteredRows[i])
          event.target.checked ? next.add(rangeId) : next.delete(rangeId)
        }
      } else if (event.target.checked) {
        next.add(id)
      } else {
        next.delete(id)
      }
      return next
    })
    setSelectionAnchor(id)
  }

  if (report.isLoading) return <div className="flex items-center gap-2 text-muted-foreground"><Loader2 size={15} className="animate-spin" /> Loading language mismatch report…</div>
  if (report.isError) return <div className="text-destructive">Could not load the language mismatch report.</div>

  return (
    <div className="space-y-4">
      {/* KNM: 2026-11-05 - mount dialog hosts; askConfirm/notify are no-ops without them (Re-validate + auto-clean Turn on did nothing). */}
      <ConfirmDialogHost />
      <NotifyDialogHost />
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold flex items-center gap-2"><Languages size={18} /> Language Mismatch Report</h1>
          <p className="text-xs text-muted-foreground mt-1">Unknown or untagged results are reviewed separately. When every observed language is unwanted, approving the proposed action sets the source to that observed language (which hides it) and archives the parent unless another source has a wanted language. Every action asks for confirmation before changing anything.</p>
          <p className="text-xs text-muted-foreground mt-1">Wanted playback languages: {report.data?.enabled_languages.join(', ') || 'none'}</p>
          {report.data?.trickle && <p className="text-xs text-muted-foreground mt-1">Monitoring is {report.data.trickle.enabled ? 'enabled' : 'disabled'}.</p>}
          {report.data?.trickle && <p className="text-xs text-muted-foreground mt-1">Trickle: {report.data.trickle.probes_per_cycle} targets every {report.data.trickle.interval_seconds}s · {report.data.trickle.checked_today} completed of {report.data.trickle.attempts_today} attempts today · {report.data.trickle.deferred_today} deferred · rotates across active providers</p>}
        </div>
        <span className="flex items-center gap-2">
          {report.data?.trickle && <button className={`flex items-center gap-1.5 border rounded px-2 py-1.5 text-xs hover:bg-accent disabled:opacity-50 ${report.data.trickle.enabled ? 'border-amber-500/40 text-amber-400' : 'border-emerald-500/40 text-emerald-400'}`} disabled={toggleEnabled.isPending} onClick={() => toggleEnabled.mutate(!report.data!.trickle!.enabled)}>{toggleEnabled.isPending ? <Loader2 size={12} className="animate-spin" /> : <Power size={12} />} {report.data.trickle.enabled ? 'Disable monitoring' : 'Enable monitoring'}</button>}
          <button className="flex items-center gap-1.5 border border-primary/40 text-primary rounded px-2 py-1.5 text-xs hover:bg-accent disabled:opacity-50" disabled={runNow.isPending || !report.data?.trickle?.enabled} title={report.data?.trickle?.enabled ? 'Run one bounded monitoring cycle' : 'Enable monitoring before running a cycle'} onClick={() => runNow.mutate()}>{runNow.isPending ? <Loader2 size={12} className="animate-spin" /> : <Languages size={12} />} {runNow.isPending ? 'Starting cycle…' : 'Run one cycle now'}</button>
          <button className="flex items-center gap-1.5 border border-amber-500/40 text-amber-300 rounded px-2 py-1.5 text-xs hover:bg-amber-500/10" onClick={() => window.dispatchEvent(new CustomEvent('vodmanager-goto', { detail: 'language-unknowns' }))}>Unknown language review</button>
          <button className="flex items-center gap-1.5 border border-amber-500/40 text-amber-300 rounded px-2 py-1.5 text-xs hover:bg-amber-500/10" onClick={() => window.dispatchEvent(new CustomEvent('vodmanager-goto', { detail: 'language-errors' }))}>Probe issues{errors.length ? ` (${errors.length})` : ''}</button>
          <button className="border border-border rounded px-2 py-1.5 text-xs hover:bg-accent" aria-expanded={capacityReportOpen} onClick={() => setCapacityReportOpen((open) => !open)}>Provider capacity holds ({capacityHolds.length})</button>
          <button className="flex items-center gap-1.5 border border-border rounded px-2 py-1.5 text-xs hover:bg-accent disabled:opacity-50" disabled={report.isFetching} onClick={() => report.refetch()}><RefreshCw size={12} className={report.isFetching ? 'animate-spin' : ''} /> Refresh</button>
        </span>
      </div>

      <div className="grid gap-3 md:grid-cols-4">
        <div className="rounded-md border border-border bg-card px-3 py-2"><div className="text-[11px] text-muted-foreground">Eligible sources</div><div className="text-lg font-semibold">{report.data?.stats?.eligible.total.toLocaleString() ?? '—'}</div><div className="text-[11px] text-muted-foreground">Movies {report.data?.stats?.eligible.movies.toLocaleString() ?? '—'} · Episodes {report.data?.stats?.eligible.series.toLocaleString() ?? '—'}</div></div>
        <div className="rounded-md border border-border bg-card px-3 py-2"><div className="text-[11px] text-muted-foreground">Completed checks today</div><div className="text-lg font-semibold">{report.data?.trickle?.checked_today.toLocaleString() ?? '—'}</div><div className="text-[11px] text-muted-foreground">{report.data?.trickle ? `${report.data.trickle.attempts_today.toLocaleString()} attempts · ${report.data.trickle.deferred_today.toLocaleString()} deferred` : '—'}</div></div>
        <div className="rounded-md border border-border bg-card px-3 py-2"><div className="text-[11px] text-muted-foreground">Pending review</div><div className="text-lg font-semibold">{report.data?.stats?.pending_review.toLocaleString() ?? '—'}</div><div className="text-[11px] text-muted-foreground">Waiting for a decision</div></div>
        <div className="rounded-md border border-border bg-card px-3 py-2"><div className="text-[11px] text-muted-foreground">Estimated pace</div><div className="text-lg font-semibold">{report.data?.trickle ? `${Math.round(report.data.trickle.probes_per_cycle * 3600 / report.data.trickle.interval_seconds).toLocaleString()}/hr` : '—'}</div><div className="text-[11px] text-muted-foreground">Eligible count drops as sources are checked</div></div>
      </div>

      <details className="rounded-md border border-border bg-card px-3 py-3">
        <summary className="cursor-pointer text-xs font-medium">Monitoring controls</summary>
        <div className="flex flex-wrap items-end gap-3">
          <label className="text-xs">Probes per cycle<input className="block mt-1 w-28 rounded border border-border bg-background px-2 py-1" type="number" min="1" max="600" value={form.probes_per_cycle} onChange={(e) => setForm({ ...form, probes_per_cycle: Number(e.target.value) })} /></label>
          <label className="text-xs">Seconds between cycles<input className="block mt-1 w-32 rounded border border-border bg-background px-2 py-1" type="number" min="90" max="86400" value={form.interval_seconds} onChange={(e) => setForm({ ...form, interval_seconds: Number(e.target.value) })} /></label>
          <label className="text-xs">Daily cap<input className="block mt-1 w-28 rounded border border-border bg-background px-2 py-1" type="number" min="1" placeholder="None" value={form.daily_limit} onChange={(e) => setForm({ ...form, daily_limit: e.target.value })} /></label>
          <button className="inline-flex items-center gap-1.5 border border-primary/40 text-primary rounded px-2 py-1.5 text-xs hover:bg-accent disabled:opacity-50" disabled={saveSettings.isPending} onClick={() => saveSettings.mutate()}>{saveSettings.isPending && <Loader2 size={12} className="animate-spin" />}{saveSettings.isPending ? 'Saving…' : 'Save pacing'}</button>
          <span className="text-[11px] text-muted-foreground">Leave Daily cap blank for no cap. Provider safeguards reduce or pause only providers that show repeated throttling.</span>
        </div>
        {/* KNM: 2026-11-05 - pacing examples. Each provider is checked one file at a time, so peak CPU depends on how many providers run at once (about one core with 4); batch size only sets how long each burst lasts. */}
        <div className="mt-3 rounded border border-border bg-background/40 px-2.5 py-1.5">
          <div className="text-xs font-medium text-foreground">Suggested settings</div>
          <p className="text-xs text-foreground mt-1">Each provider is checked one file at a time, so a burst uses about one CPU core when four providers are checked together. Smaller batches more often mean shorter bursts with the same overall pace. Real speed is usually below the estimate, because each check waits on the provider.</p>
          <div className="mt-1.5 grid gap-1.5 md:grid-cols-2 xl:grid-cols-3">
            {[
              { name: 'Light', who: '2 to 4 CPU cores, or a shared host', probes: 10, interval: 180, note: 'Very short bursts with long quiet gaps. Slow, but you will hardly notice it.' },
              { name: 'Balanced (recommended)', who: '4 to 6 CPU cores', probes: 15, interval: 120, note: 'Bursts of under a minute every two minutes. Good everyday setting.' },
              { name: 'Steady', who: '6 or more CPU cores', probes: 25, interval: 120, note: 'Moves through the list faster while bursts stay short.' },
              { name: 'Fast catch-up', who: 'Large backlog, providers showing Normal', probes: 40, interval: 90, note: 'Clears a big list quickly. Each provider still gets one file at a time. Switch back to Balanced once caught up.' },
              { name: 'Overnight backlog', who: 'Run while nobody is watching', probes: 80, interval: 90, note: 'Fastest. Long bursts of steady CPU use. Watch the provider cards below; if one leaves Normal, step down.' },
            ].map((p) => (
              <div className="rounded border border-border px-2 py-1.5 text-xs text-foreground" key={p.name}>
                <div className="flex items-center justify-between gap-2"><span className="font-medium">{p.name}</span><button className="border border-primary/40 text-primary rounded px-2 py-0 text-xs hover:bg-accent" onClick={() => setForm({ ...form, probes_per_cycle: p.probes, interval_seconds: p.interval })}>Use</button></div>
                <div className="mt-0.5">{p.who}</div>
                <div className="mt-0.5">{p.probes} per cycle, every {p.interval}s · up to about {Math.round(p.probes * 3600 / p.interval).toLocaleString()}/hr</div>
                <div className="mt-0.5">{p.note}</div>
              </div>
            ))}
          </div>
          <p className="text-xs text-foreground mt-2">Click Use, then Save pacing.</p>
        </div>
        {!!report.data?.trickle?.providers?.length && <div className="mt-3 grid gap-2 md:grid-cols-2 xl:grid-cols-3">{report.data.trickle.providers.map((provider) => {
          const gated = provider.status === 'gating'
          const blocked = provider.status === 'blocked'
          const label = blocked ? 'Blocked' : gated ? `Tier ${provider.tier} gating` : 'Normal'
          const budget = blocked ? 'User action required' : gated && provider.gated_until ? `Until ${new Date(provider.gated_until * 1000).toLocaleTimeString()}` : provider.effective_budget < provider.global_budget ? `${provider.effective_budget}/cycle` : 'Full budget'
          const lastResponse = provider.last_code ? (/^\d+$/.test(provider.last_code) ? `Last response: HTTP ${provider.last_code}` : `Last response: ${provider.last_code}`) : null
          return <div className="rounded border border-border bg-background/40 px-2 py-2 text-[11px]" key={provider.provider_id}><div className="flex items-center justify-between gap-2"><span className="font-medium">{provider.name}</span><span className={blocked ? 'text-red-400' : gated ? 'text-amber-400' : 'text-emerald-400'}>{label}</span></div><div className="mt-1 text-muted-foreground">{budget}{lastResponse ? ` · ${lastResponse}` : ''}</div>{blocked && <button className="mt-2 inline-flex items-center gap-1.5 border border-primary/40 rounded px-2 py-1 text-primary hover:bg-accent" disabled={unblockProvider.isPending} onClick={() => unblockProvider.mutate(provider.provider_id)}>{unblockProvider.isPending && <Loader2 size={12} className="animate-spin" />}{unblockProvider.isPending ? 'Unblocking…' : 'Unblock'}</button>}</div>
        })}</div>}
      </details>

      <LanguageAutocleanPanel />

      {capacityReportOpen && <div className="rounded-md border border-border bg-card px-3 py-3">
        <h2 className="text-xs font-medium">Provider capacity holds</h2>
        <p className="mt-2 text-[11px] text-white">Read-only view of providers waiting for an available connection. A full provider is retried every two hours; if it is still full, the next retry is scheduled two hours after that attempt.</p>
        <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-white">
          <label>Provider <select className="ml-1 rounded border border-border bg-background px-2 py-1 text-white" value={capacityProviderFilter} onChange={(e) => setCapacityProviderFilter(e.target.value)}>
            <option value="">All providers</option>
            {[...new Set(capacityHolds.map((hold) => hold.provider_name))].sort().map((name) => <option key={name} value={name}>{name}</option>)}
          </select></label>
          <label>Source type <select className="ml-1 rounded border border-border bg-background px-2 py-1 text-white" value={capacityKindFilter} onChange={(e) => setCapacityKindFilter(e.target.value as typeof capacityKindFilter)}><option value="all">All types</option><option value="movie">Movies</option><option value="episode">Episodes</option></select></label>
          <label>Retry status <select className="ml-1 rounded border border-border bg-background px-2 py-1 text-white" value={capacityRetryFilter} onChange={(e) => setCapacityRetryFilter(e.target.value as typeof capacityRetryFilter)}><option value="all">All statuses</option><option value="waiting">Waiting</option><option value="due">Due now</option></select></label>
          <span>{filteredCapacityHolds.length} shown of {capacityHolds.length}</span>
        </div>
        {filteredCapacityHolds.length === 0 ? <div className="mt-3 rounded border border-border bg-background/40 p-4 text-center text-xs text-white">{capacityHolds.length ? 'No capacity holds match this provider.' : 'No providers are currently waiting for capacity.'}</div> : (
          <div className="mt-3 overflow-x-auto rounded border border-border">
            <table className="w-full text-xs text-white">
              <thead className="bg-background/70"><tr className="text-left">
                <th className="p-2">{capacitySortLabel('provider_name', 'Provider')}</th>
                <th className="p-2">{capacitySortLabel('title', 'Source')}</th>
                <th className="p-2">{capacitySortLabel('first_attempt_at', 'First held')}</th>
                <th className="p-2">{capacitySortLabel('last_attempt_at', 'Last attempt')}</th>
                <th className="p-2">{capacitySortLabel('next_retry_at', 'Next retry')}</th>
                <th className="p-2">{capacitySortLabel('attempt_count', 'Capacity attempts')}</th>
                <th className="p-2">{capacitySortLabel('hold_reason', 'Hold reason')}</th>
              </tr></thead>
              <tbody>{filteredCapacityHolds.map((hold) => <tr className="border-t border-border/60 align-top" key={`${hold.kind}:${hold.source_id}`}>
                <td className="p-2">{hold.provider_name}</td>
                <td className="p-2">{hold.title || 'Source unavailable'}{hold.year ? ` (${hold.year})` : ''}{hold.kind === 'episode' ? ` · S${hold.season_number ?? '?'}E${hold.episode_number ?? '?'}${hold.episode_name ? ` · ${hold.episode_name}` : ''}` : ' · Movie'}</td>
                <td className="p-2 whitespace-nowrap">{capacityDate(hold.first_attempt_at)}</td>
                <td className="p-2 whitespace-nowrap">{capacityDate(hold.last_attempt_at)}</td>
                <td className="p-2 whitespace-nowrap"><span className={hold.retry_due ? 'text-emerald-300' : 'text-white'}>{hold.retry_due ? 'Due now' : capacityDate(hold.next_retry_at)}</span></td>
                <td className="p-2">{hold.attempt_count}</td>
                <td className="p-2">{hold.hold_reason}</td>
              </tr>)}</tbody>
            </table>
          </div>
        )}
      </div>}

      <details className="rounded-md border border-border bg-card px-3 py-3">
        <summary className="cursor-pointer text-xs font-medium">Provider probe history</summary>
      {!!report.data?.stats?.provider_history.length && <><div className="overflow-x-auto border border-border rounded-md"><table className="w-full text-xs"><thead className="bg-card text-muted-foreground"><tr className="text-left"><th className="p-2">Provider</th><th className="p-2">Type</th><th className="p-2">Probes</th><th className="p-2">Not needed</th><th className="p-2">Needed review</th><th className="p-2">Outside wanted</th><th className="p-2">Wanted only</th><th className="p-2">Errors/deferred</th></tr></thead><tbody>{report.data.stats.provider_history.map((h) => <tr className="border-t border-border/60" key={`${h.provider}:${h.type}`}><td className="p-2">{h.provider}</td><td className="p-2 font-semibold">{h.type}</td><td className="p-2">{h.probes.toLocaleString()}</td><td className="p-2">{h.not_needed.toLocaleString()}</td><td className="p-2">{h.mismatches.toLocaleString()}</td><td className="p-2">{h.outside_wanted.toLocaleString()}</td><td className="p-2">{h.wanted_only.toLocaleString()}</td><td className="p-2">{h.errors.toLocaleString()}</td></tr>)}</tbody></table></div><p className="text-[11px] text-muted-foreground">Each row reconciles as: Probes = Not needed + Needed review + Errors/deferred. “Not needed” means the probe completed without finding a mismatch.</p></>}

      </details>

      {bulkProgress && (
        <div className="flex items-center gap-2 rounded-md border border-primary/40 bg-primary/10 px-3 py-2 text-sm text-foreground" role="status">
          <Loader2 size={14} className="animate-spin" />
          <span>{bulkAction === 'rejected' ? 'Keeping' : 'Applying'} {bulkProgress.done} of {bulkProgress.total}… ({bulkProgress.archived} archived, {bulkProgress.updated} language updated{bulkProgress.kept ? `, ${bulkProgress.kept} kept` : ''}{bulkProgress.failed ? `, ${bulkProgress.failed} failed` : ''}). Stay on this page until it finishes.</span>
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2 border border-border rounded-md bg-card px-3 py-2 text-xs">
        <span className="text-muted-foreground">{filteredRows.length} shown of {rows.length} pending mismatch{rows.length === 1 ? '' : 'es'}</span>
        <span className="text-muted-foreground">· {selected.size} selected</span>
        <details className="relative"><summary className="cursor-pointer rounded border border-border px-2 py-1 text-[11px] text-foreground">Provider{providerFilters.length ? ` (${providerFilters.length})` : ''}</summary><div className="absolute left-0 z-30 mt-1 max-h-60 min-w-48 overflow-auto rounded border border-border bg-card p-2 shadow-lg">{providerOptions.map((provider) => <label className="flex items-center gap-2 whitespace-nowrap py-1 text-[11px] text-foreground" key={provider}><input type="checkbox" checked={providerFilters.includes(provider)} onChange={() => setProviderFilters((old) => old.includes(provider) ? old.filter((value) => value !== provider) : [...old, provider])} />{provider}</label>)}{providerFilters.length > 0 && <button className="mt-1 text-[11px] text-primary" onClick={() => setProviderFilters([])}>Clear providers</button>}</div></details>
        <details className="relative"><summary className="cursor-pointer rounded border border-border px-2 py-1 text-[11px] text-foreground">Observed{observedFilters.length ? ` (${observedFilters.length})` : ''}</summary><div className="absolute left-0 z-30 mt-1 max-h-60 min-w-56 overflow-auto rounded border border-border bg-card p-2 shadow-lg">{observedOptions.map((observed) => <label className="flex items-center gap-2 whitespace-nowrap py-1 text-[11px] text-foreground" key={observed}><input type="checkbox" checked={observedFilters.includes(observed)} onChange={() => setObservedFilters((old) => old.includes(observed) ? old.filter((value) => value !== observed) : [...old, observed])} />{observed}</label>)}{observedFilters.length > 0 && <button className="mt-1 text-[11px] text-primary" onClick={() => setObservedFilters([])}>Clear observed</button>}</div></details>
        <button className="border border-border rounded px-2 py-1 hover:bg-accent" onClick={() => { setSelected((old) => old.size === filteredRows.length ? new Set() : new Set(filteredRows.map(key))); setSelectionAnchor(null) }}>{selected.size === filteredRows.length && filteredRows.length ? 'Clear selection' : 'Select all shown'}</button>
        <button className="inline-flex items-center gap-1.5 border border-emerald-500/40 text-emerald-400 rounded px-2 py-1 hover:bg-emerald-500/10 disabled:opacity-50" disabled={decide.isPending || !!bulkAction || !selected.size} onClick={() => runBulk('approved')}>{bulkAction === 'approved' ? <><Loader2 size={12} className="animate-spin" /> Approving selected…</> : 'Approve selected'}</button>
        <select aria-label="Language to apply to selected sources" title="Wanted playback languages" className="rounded border border-border bg-background px-2 py-1 text-foreground" value={chosenBulkLanguage} disabled={decide.isPending || !!bulkAction} onChange={(e) => setBulkLanguage(e.target.value)}>{wantedOptions.map((code) => <option key={code} value={code}>{code}</option>)}</select>
        <button title="Sets the chosen language on each selected source whose audio includes it. Other selected rows are left alone." className="border border-emerald-500/40 text-emerald-400 rounded px-2 py-1 hover:bg-emerald-500/10 disabled:opacity-50" disabled={decide.isPending || !!bulkAction || !languageTargetCount} onClick={() => runBulk('approved', false, chosenBulkLanguage)}>Apply {chosenBulkLanguage || '—'} to selected ({languageTargetCount})</button>
        <button className="inline-flex items-center gap-1.5 border border-amber-500/40 text-amber-400 rounded px-2 py-1 hover:bg-amber-500/10 disabled:opacity-50" disabled={decide.isPending || !!bulkAction || !selected.size} onClick={() => runBulk('rejected')}>{bulkAction === 'rejected' ? <><Loader2 size={12} className="animate-spin" /> Keeping selected…</> : 'Keep selected'}</button>
        <button className="inline-flex items-center gap-1.5 border border-emerald-500/40 text-emerald-400 rounded px-2 py-1 hover:bg-emerald-500/10 disabled:opacity-50" disabled={decide.isPending || !!bulkAction || !rows.length} onClick={() => runBulk('approved', true)}>{bulkAction === 'approved' ? <><Loader2 size={12} className="animate-spin" /> Approving all proposed…</> : 'Approve all proposed'}</button>
        <button className="inline-flex items-center gap-1.5 border border-amber-500/40 text-amber-400 rounded px-2 py-1 hover:bg-amber-500/10 disabled:opacity-50" disabled={decide.isPending || !!bulkAction || !rows.length} onClick={() => runBulk('rejected', true)}>{bulkAction === 'rejected' ? <><Loader2 size={12} className="animate-spin" /> Keeping all…</> : 'Keep all'}</button>
      </div>

      <details className="rounded-md border border-border/70 bg-background/50 px-3 py-2">
        <summary className="cursor-pointer text-[11px] font-medium">How decisions work</summary>
        <div className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-[11px] text-muted-foreground">
          <span><strong className="text-emerald-400">Apply language</strong> — records the one wanted language found in the audio. When two or more wanted languages are found, choose one on the row, or select rows and use Apply to selected.</span>
        <span><strong className="text-amber-400">Archive parent</strong> — when every observed language is unwanted, sets the source to that language (hiding it) and archives the parent unless another source has a wanted language.</span>
        <span><strong className="text-foreground">Keep as-is</strong> — makes no changes and stops future checks for that source.</span>
        </div>
      </details>

      {filteredRows.length === 0 ? <div className="border border-border rounded-md bg-card p-8 text-center text-sm text-muted-foreground">{rows.length === 0 ? 'No pending language mismatches.' : 'No mismatches match the selected filters.'}</div> : (
        <div className="overflow-x-auto border border-border rounded-md">
          <table className="w-full table-fixed text-xs text-white [&_.text-muted-foreground]:text-white">
            <thead className="bg-card text-muted-foreground"><tr className="text-left">
              <th className="p-2 w-8"><input type="checkbox" aria-label="Select all shown mismatches" checked={filteredRows.length > 0 && filteredRows.every((row) => selected.has(key(row)))} onChange={(e) => setSelected((old) => { const next = new Set(old); filteredRows.forEach((row) => e.target.checked ? next.add(key(row)) : next.delete(key(row))); return next })} /></th><th className="p-2 w-[42%]">Title / provider</th><th className="p-2 w-[11%]">Configured</th><th className="p-2 w-[18%]">Observed result</th><th className="p-2 w-[13%]">Proposed action</th><th className="p-2 w-[10%]">Checked</th><th className="p-2 w-[16%]">Decision</th>
            </tr></thead>
            <tbody>{filteredRows.map((row) => {
              const id = key(row); const disabled = !row.safe_to_apply
              return <tr key={id} className="border-t border-border/60 align-top">
                <td className="p-2"><input type="checkbox" checked={selected.has(id)} onChange={(e) => toggleRowSelection(row, filteredRows.indexOf(row), e)} /></td>
                <td className="p-2"><div className="font-medium flex items-center gap-1"><span className="mr-1 rounded border border-border px-1 text-[10px]">{row.kind === 'episode' ? 'S' : 'M'}</span>{row.title} {row.year ? `(${row.year})` : ''}</div><div className="text-white text-[11px]">{row.provider_name} · {row.kind === 'episode' ? `S${row.season_number}E${row.episode_number} · ${row.episode_name ?? ''}` : 'Movie'}{row.tmdb_id ? ` · TMDB ${row.tmdb_id}` : ''}</div></td>
                <td className="p-2">{languageLabel(row.configured_language)}</td>
                <td className="p-2"><div>{row.observed_languages.map(languageLabel).join(', ')}</div><div className={row.proposed_archive ? 'text-[11px] text-amber-400' : 'text-[11px] text-white'}>{row.proposed_archive ? 'All observed languages are unwanted' : 'At least one observed language is wanted'}</div></td>
                <td className="p-2">{row.proposed_archive ? <span className="text-amber-400">Archive parent; set source to {languageLabel(row.observed_languages.find((l) => l && l !== 'UNKNOWN'))}</span> : disabled ? 'Manual review required' : <>Apply {languageLabel(row.proposed_language)}</>}</td>
                <td className="p-2 text-muted-foreground">{row.language_probed_at ? new Date(row.language_probed_at).toLocaleString() : '—'}</td>
                <td className="p-2"><div className="flex flex-wrap items-center gap-1">{disabled && !row.proposed_archive && <select aria-label={`Language to record for ${row.title}`} className="rounded border border-border bg-background px-1 py-1" value={rowLanguages[id] ?? ''} onChange={(e) => setRowLanguages((old) => ({ ...old, [id]: e.target.value }))}><option value="">Choose language</option>{(row.wanted_languages ?? []).map((language) => <option key={language} value={language}>{languageLabel(language)}</option>)}</select>}{!row.proposed_archive && <button title="Record the selected observed language" disabled={decide.isPending || (disabled && !rowLanguages[id])} className="inline-flex items-center gap-1 px-1.5 py-1 rounded border border-emerald-500/40 text-emerald-400 hover:bg-emerald-500/10 disabled:opacity-40" onClick={() => confirmDecision(row, 'approved', rowLanguages[id] ?? row.proposed_language ?? undefined)}>{decide.isPending && decide.variables?.row.kind === row.kind && decide.variables.row.source_id === row.source_id ? <Loader2 size={13} className="animate-spin" /> : <Check size={13} />} {disabled ? 'Apply selected language' : 'Apply language'}</button>}{row.proposed_archive && <button title="Set the source to the observed language and archive the parent" disabled={decide.isPending} className="inline-flex items-center gap-1 px-1.5 py-1 rounded border border-amber-500/40 text-amber-400 hover:bg-amber-500/10 disabled:opacity-40" onClick={() => confirmArchiveParent(row)}>{decide.isPending && decide.variables?.row.kind === row.kind && decide.variables.row.source_id === row.source_id ? <Loader2 size={13} className="animate-spin" /> : null}{decide.isPending && decide.variables?.row.kind === row.kind && decide.variables.row.source_id === row.source_id ? 'Archiving…' : 'Archive parent'}</button>}<button title="Keep unchanged after confirmation" disabled={decide.isPending} className="inline-flex items-center gap-1 px-1.5 py-1 rounded border border-amber-500/40 text-amber-400 hover:bg-amber-500/10 disabled:opacity-40" onClick={() => confirmDecision(row, 'rejected')}><X size={13} /> Keep as-is</button></div><div className="mt-1 space-y-0.5 text-[10px] text-muted-foreground"><div>{disabled ? 'More than one wanted language is in the audio. Choose which one to record.' : row.proposed_archive ? `All observed languages are unwanted; approving sets the source to ${languageLabel(row.observed_languages.find((l) => l && l !== 'UNKNOWN'))} and archives the parent.` : 'Records the observed source language.'}</div><div>Keep as-is: no changes; no future checks</div></div></td>
              </tr>
            })}</tbody>
          </table>
        </div>
      )}
    </div>
  )
}
