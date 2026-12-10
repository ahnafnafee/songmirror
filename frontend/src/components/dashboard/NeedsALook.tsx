import { formatNumber } from '@/lib/format'
import { browserDataCacheEnabled, DISMISSED_ALERTS_CACHE_KEY as STORAGE_KEY } from '@/lib/browserDataCache'
import { t, useTranslation } from '@/i18n'
import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { LuCircleAlert, LuTriangleAlert, LuX } from 'react-icons/lu'
import type { IconType } from 'react-icons'

import type { Account, ChangeDiagnostic, ChangeDiagnosticCategory, SyncStatus } from '@/types'
import { needsSoundCloudVerification } from '@/lib/accountCapabilities'
import { cn } from '@/lib/cn'

import { BUTTON_BASE_CLASSES, BUTTON_SIZE_CLASSES, BUTTON_VARIANT_CLASSES } from '../ui/buttonStyles'
import { LinkButton } from '../ui/LinkButton'

/** Enough held-back removals to see the pattern without turning a summary card
 * into a track listing; the remainder is reported as a count. */
const HELD_REMOVAL_PREVIEW = 6

/** Fewer than the held-removal preview: a failure line carries a whole error
 * message, and a pass that fails several playlists usually fails them all for the
 * same reason, which the first few already name. */
const FAILURE_PREVIEW = 4



function formatCount(value: number): string {
  return formatNumber(value)
}

interface NeedsLookItem {
  key: string
  icon: IconType
  title: string
  description: string
  /** Specifics behind the headline count — rendered verbatim, one line each. */
  details?: string[]
  action?: { label: string; to: string }
  soundCloudVerification?: boolean
  containerStorageHelp?: boolean
}

function diagnosticDetails(rows: ChangeDiagnostic[]): string[] {
  const lines = rows
    .slice(0, HELD_REMOVAL_PREVIEW)
    .map((row) => `${row.provider} · ${row.playlist}: ${formatCount(row.count)} — ${row.evidence}`)
  if (rows.length > lines.length) lines.push(t("+{{rowsLength, number}} more evidence records", { rowsLength: rows.length - lines.length }))
  return lines
}

function diagnosticsByCategory(
  rows: ChangeDiagnostic[],
  ...categories: ChangeDiagnosticCategory[]
): ChangeDiagnostic[] {
  const wanted = new Set(categories)
  return rows.filter((row) => wanted.has(row.category))
}

function diagnosticCount(rows: ChangeDiagnostic[]): number {
  return rows.reduce((sum, row) => sum + row.count, 0)
}

/** Every item here traces back to a real field — account state/detail, or the
 * last pass's own ok flag and per-target errors/held/deferred/removals-skipped counts.
 * Nothing is invented (no fabricated "last synced" claims). */
function buildItems(accounts: Account[] | null, status: SyncStatus | null): NeedsLookItem[] {
  const items: NeedsLookItem[] = []
  const accountProblems = new Set(
    (accounts ?? []).filter((account) => account.state !== 'connected').map((account) => account.name),
  )

  for (const a of accounts ?? []) {
    if (a.state === 'expired') {
      items.push({
        key: `acct-${a.id}`,
        icon: LuTriangleAlert,
        title: t("{{aName}} sign-in expired", { aName: a.name }),
        description: a.detail || t("Reconnect to resume the syncs that touch it."),
        action: { label: t("Reconnect"), to: '/accounts' },
        soundCloudVerification: needsSoundCloudVerification(a.detail),
      })
    } else if (a.state === 'error') {
      items.push({
        key: `acct-${a.id}`,
        icon: LuCircleAlert,
        title: t("{{aName}} connection error", { aName: a.name }),
        description: a.detail || t("Passes skip this service until the error clears."),
        action: { label: t("Fix"), to: '/accounts' },
        soundCloudVerification: needsSoundCloudVerification(a.detail),
      })
    } else if (a.state === 'unconfigured') {
      items.push({
        key: `acct-${a.id}`,
        icon: LuTriangleAlert,
        title: t("{{aName}} isn't set up", { aName: a.name }),
        description: a.detail || t("Connect it to include it in syncs. It's skipped until then."),
        action: { label: t("Connect"), to: '/accounts' },
      })
    }
  }

  if (status?.last && !status.last.ok) {
    items.push({
      key: 'last-pass-error',
      icon: LuCircleAlert,
      title: status.last.storage_error ? t("SongMirror cannot write to its database") : t("The last pass failed"),
      description: status.last.error || t("It didn't complete successfully. The services it reached are unaffected."),
      containerStorageHelp: status.last.storage_error === 'container',
    })
  }

  for (const target of status?.last?.per_target ?? []) {
    if (!target.directory_incomplete || !target.error) continue
    items.push({
      key: `target-directory-${target.name}`,
      icon: LuCircleAlert,
      title: t("{{targetName}} library was incomplete", { targetName: target.name }),
      description: target.error,
      details: [t("No {{targetName}} playlists were changed. SongMirror will retry on the next pass.", { targetName: target.name })],
    })
  }

  // Account status normally reports the same expired session. Keep the
  // per-target result as a fallback for the interval before that independent
  // snapshot refreshes, without rendering two cards for one provider.
  for (const target of status?.last?.per_target ?? []) {
    if (!target.auth_error || !target.error || accountProblems.has(target.name)) continue
    items.push({
      key: `target-auth-${target.name}`,
      icon: LuTriangleAlert,
      title: t("{{targetName}} was skipped", { targetName: target.name }),
      description: target.error,
      details: [t("Other destinations and post-sync work continued.")],
      action: { label: t("Reconnect"), to: '/accounts' },
      soundCloudVerification: needsSoundCloudVerification(target.error),
    })
  }

  // A pass carries on past a playlist it can't sync, so `ok` stays true and this is
  // the only place that failure surfaces after the live feed has scrolled away.
  const failedTotal = status?.last?.per_target.reduce((sum, t) => sum + (t.failed ?? 0), 0) ?? 0
  if (failedTotal > 0) {
    const listed = status?.last?.per_target.flatMap((t) => t.failures ?? []) ?? []
    const details = listed.slice(0, FAILURE_PREVIEW).map((f) => `${f.playlist}: ${f.error}`)
    if (listed.length > details.length) {
      details.push(t("+{{listedLength, number}} more", { listedLength: listed.length - details.length }))
    }
    items.push({
      key: 'playlists-failed',
      icon: LuCircleAlert,
      title: t("{{count, number}} playlist failed to sync", { count: failedTotal, defaultValue_one: "{{count, number}} playlist failed to sync", defaultValue_other: "{{count, number}} playlists failed to sync" }),
      description: t("The rest of the pass finished. These were left exactly as they were and are retried next pass."),
      details,
    })
  }

  const targets = status?.last?.per_target ?? []
  const diagnostics = targets.flatMap((target) => target.change_diagnostics ?? [])

  const authorityBaselineRows = diagnosticsByCategory(diagnostics, 'authority_baseline')
  if (authorityBaselineRows.length > 0) {
    items.push({
      key: 'authority-baseline',
      icon: LuTriangleAlert,
      title: t("An authoritative baseline is being established"),
      description:
        t("This authority set has not completed a trusted pass before. Additions may proceed, but SongMirror held every removal until the next complete pass can compare against this baseline."),
      details: diagnosticDetails(authorityBaselineRows),
    })
  }

  const recreatedRows = diagnosticsByCategory(diagnostics, 'playlist_recreated')
  if (recreatedRows.length > 0) {
    items.push({
      key: 'playlist-recreated',
      icon: LuTriangleAlert,
      title: t("{{count, number}} provider playlist recreated", { count: recreatedRows.length, defaultValue_one: "{{count, number}} provider playlist recreated", defaultValue_other: "{{count, number}} provider playlists recreated" }),
      description:
        t("The playlist kept its name but received a new provider ID. SongMirror discarded that side’s stale baseline and rebuilt it from the replacement instead of treating the smaller read as a deletion."),
      details: diagnosticDetails(recreatedRows),
    })
  }

  const isrcFallback = targets.reduce((sum, t) => sum + (t.isrc_fallback ?? 0), 0)
  if (isrcFallback > 0) {
    items.push({
      key: 'isrc-fallback',
      icon: LuTriangleAlert,
      title: t("{{count, number}} Spotify lookup used the legacy API path", { count: isrcFallback, defaultValue_one: "{{count, number}} Spotify lookup used the legacy API path", defaultValue_other: "{{count, number}} Spotify lookups used the legacy API path" }),
      description:
        t("This summary came from the older developer-app connection. Reconnect Spotify with its signed-in web session to remove the API-key and Premium dependency."),
      action: { label: t("Use web session"), to: '/accounts' },
    })
  }

  const firstSeenRows = diagnosticsByCategory(diagnostics, 'unconfirmed_absence')
  const firstSeenTotal = Math.max(
    diagnosticCount(firstSeenRows),
    targets.reduce((sum, target) => sum + (target.unconfirmed_absences ?? 0), 0),
  )
  if (firstSeenTotal > 0) {
    items.push({
      key: 'unconfirmed-absence',
      icon: LuTriangleAlert,
      title: t("{{count, number}} playlist absence awaiting verification", { count: firstSeenTotal, defaultValue_one: "{{count, number}} playlist absence awaiting verification", defaultValue_other: "{{count, number}} playlist absences awaiting verification" }),
      description:
        t("Each track was missing from one complete provider read. That is not treated as a deletion: SongMirror kept it everywhere, froze the baseline, and requires the same source-local absence on a second trusted pass."),
      details: diagnosticDetails(firstSeenRows),
    })
  }

  const readAnomalyRows = diagnosticsByCategory(diagnostics, 'incomplete_read', 'mirror_read_failed', 'ambiguous_identity')
  const readAnomalyTotal = Math.max(
    diagnosticCount(readAnomalyRows),
    targets.reduce((sum, target) => sum + (target.read_anomalies ?? 0), 0),
  )
  if (readAnomalyTotal > 0) {
    items.push({
      key: 'read-anomaly',
      icon: LuCircleAlert,
      title: t("{{count, number}} provider read signal rejected as unsafe", { count: readAnomalyTotal, defaultValue_one: "{{count, number}} provider read signal rejected as unsafe", defaultValue_other: "{{count, number}} provider read signals rejected as unsafe" }),
      description:
        t("SongMirror skips changes from an incomplete read. When a recording’s identity is uncertain, it holds changes to the affected recordings and checks again on the next sync."),
      details: diagnosticDetails(readAnomalyRows),
    })
  }

  const blockedReplacementRows = diagnosticsByCategory(diagnostics, 'replacement_blocked')
  const blockedReplacementTotal = diagnosticCount(blockedReplacementRows)
  if (blockedReplacementTotal > 0) {
    items.push({
      key: 'replacement-blocked',
      icon: LuTriangleAlert,
      title: t("{{count, number}} replacement could not be completed safely", { count: blockedReplacementTotal, defaultValue_one: "{{count, number}} replacement could not be completed safely", defaultValue_other: "{{count, number}} replacements could not be completed safely" }),
      description:
        t("SongMirror could not prove or apply every required addition first, so it performed no related removals and kept the baseline unchanged for a safe retry."),
      details: diagnosticDetails(blockedReplacementRows),
    })
  }

  const unavailableRows = diagnosticsByCategory(diagnostics, 'unavailable_on_provider')
  const unavailableTotal = diagnosticCount(unavailableRows)
  if (unavailableTotal > 0) {
    items.push({
      key: 'unavailable-on-provider',
      icon: LuTriangleAlert,
      title: t("Songs a service no longer offers: {{total, number}}", { total: unavailableTotal }),
      description:
        t("These songs left a playlist on a service whose catalog no longer has them. SongMirror did not count that as a deletion: it kept them on the other services and will not try to add them back to that service."),
      details: diagnosticDetails(unavailableRows),
    })
  }

  const uncertainRows = diagnosticsByCategory(diagnostics, 'uncertain_match')
  const structuredHeldTotal = diagnosticCount(uncertainRows)
  const heldTotal = targets.reduce((sum, target) => sum + target.held, 0)
  const hasUncertainTotal = targets.some((target) => target.uncertain_matches !== undefined)
  const reportedUncertainTotal = targets.reduce(
    (sum, target) => sum + (target.uncertain_matches ?? 0),
    0,
  )
  // Exact evidence is intentionally bounded by the backend. Its dedicated
  // aggregate remains authoritative when more matches exist than fit in that
  // detail window. Older saved passes fall back to the original held count.
  const legacyHeldTotal = !hasUncertainTotal && diagnostics.length === 0 ? heldTotal : 0
  const total = Math.max(structuredHeldTotal, reportedUncertainTotal, legacyHeldTotal)
  if (total > 0) {
    const details = structuredHeldTotal > 0
      ? diagnosticDetails(uncertainRows)
      : targets.filter((target) => target.held > 0)
        .map((target) => t("{{targetName}}: {{formatCount}} kept", { targetName: target.name, formatCount: formatCount(target.held) }))
    items.push({
      key: 'uncertain-match',
      icon: LuTriangleAlert,
      title: t("{{count, number}} destination match remained uncertain", { count: total, defaultValue_one: "{{count, number}} destination match remained uncertain", defaultValue_other: "{{count, number}} destination matches remained uncertain" }),
      description:
        t("The catalog evidence was not strong enough to call two releases the same recording. SongMirror kept the existing copy and made no destructive change."),
      details,
      action: { label: t('Mappings'), to: '/mappings' },
    })
  }

  const deferredTotal = targets.reduce((sum, target) => sum + target.deferred, 0)
  if (deferredTotal > 0) {
    const details = targets
      .filter((target) => target.deferred > 0)
      .map((target) => t("{{targetName}}: {{formatCount}} waiting", { targetName: target.name, formatCount: formatCount(target.deferred) }))
    items.push({
      key: 'deferred-additions',
      icon: LuTriangleAlert,
      title: t("{{count, number}} addition deferred by the cap", { count: deferredTotal, defaultValue_one: "{{count, number}} addition deferred by the cap", defaultValue_other: "{{count, number}} additions deferred by the cap" }),
      description:
        t("These tracks weren't skipped. SongMirror will continue adding them in later passes, up to each playlist's configured limit per pass."),
      details,
      action: { label: t("Review caps"), to: '/sync' },
    })
  }

  const removalsSkipped = targets.reduce((sum, t) => sum + (t.removals_skipped ?? 0), 0)
  const confirmedHeldRows = diagnosticsByCategory(
    diagnostics, 'confirmed_removal_disabled', 'removal_cap',
  )
  const confirmedHeldTotal = diagnosticCount(confirmedHeldRows)
  if (confirmedHeldTotal > 0) {
    const listed = targets.flatMap((t) => t.held_removals ?? [])
      .filter((held) => held.category === 'confirmed_removal_disabled' || held.category === 'removal_cap')
    const details = listed
      .slice(0, HELD_REMOVAL_PREVIEW)
      .map((h) => t("{{hTrack}}{{hArtist}} · {{hPlaylist}} on {{hTarget}}", { hTrack: h.track, hArtist: h.artist ? ` — ${h.artist}` : '', hPlaylist: h.playlist, hTarget: h.target }))
    if (listed.length > details.length) {
      details.push(t("+{{listedLength, number}} more", { listedLength: listed.length - details.length }))
    }
    items.push({
      key: 'removals-skipped',
      icon: LuTriangleAlert,
      title: t("{{count, number}} confirmed removal candidate kept", { count: confirmedHeldTotal, defaultValue_one: "{{count, number}} confirmed removal candidate kept", defaultValue_other: "{{count, number}} confirmed removal candidates kept" }),
      description:
        t("The same source-local absence appeared in two consecutive complete reads, so it is now a removal candidate—not an identity repair. It still was not deleted because removal mirroring is off or the cap held it."),
      details,
      action: { label: t("Open sync"), to: '/sync' },
    })
  } else if (removalsSkipped > 0 && diagnostics.length === 0) {
    // Compatibility for summaries recorded before evidence categories existed.
    const listed = targets.flatMap((t) => t.held_removals ?? [])
    const reasons = [...new Set(listed.map((held) => held.reason))]
    const details = listed
      .slice(0, HELD_REMOVAL_PREVIEW)
      .map((held) => t("{{heldTrack}}{{heldArtist}} · {{heldPlaylist}} on {{heldTarget}}", { heldTrack: held.track, heldArtist: held.artist ? ` — ${held.artist}` : '', heldPlaylist: held.playlist, heldTarget: held.target }))
    if (listed.length > details.length) details.push(t("+{{listedLength, number}} more", { listedLength: listed.length - details.length }))
    items.push({
      key: 'removals-skipped-legacy',
      icon: LuTriangleAlert,
      title: t("{{count, number}} removal held back for safety", { count: removalsSkipped, defaultValue_one: "{{count, number}} removal held back for safety", defaultValue_other: "{{count, number}} removals held back for safety" }),
      description: reasons.length
        ? t("These are still on the services below. Held because {{reasonsJoin}}.", { reasonsJoin: reasons.join('; and ') })
        : t("The older pass summary did not record enough evidence to classify these holds more precisely."),
      details,
      action: { label: t("Open sync"), to: '/sync' },
    })
  }

  return items
}

/** Identity of an item's CURRENT state, not just its slot: the title and
 * description carry the counts, account name and error text, so a dismissal
 * only silences the exact situation the user saw. Two held removals dismissed,
 * then five held next pass -> a new signature, so it surfaces again. */
function signature(item: NeedsLookItem): string {
  return `${item.key}|${item.title}|${item.description}|${(item.details ?? []).join(',')}`
}

/** Never throws — an unavailable or corrupted store just means "nothing
 * dismissed" rather than a render crash (mirrors the live feed's persistence). */
function loadDismissed(): string[] {
  if (!browserDataCacheEnabled()) return []
  try {
    if (typeof window === 'undefined' || !window.localStorage) return []
    const parsed: unknown = JSON.parse(window.localStorage.getItem(STORAGE_KEY) || '[]')
    return Array.isArray(parsed) ? (parsed as string[]) : []
  } catch {
    try {
      window.localStorage?.removeItem(STORAGE_KEY)
    } catch {
      // Storage inaccessible even for a clear — nothing more we can do.
    }
    return []
  }
}

/** Real, actionable problems only — hidden entirely when there's nothing to
 * flag rather than showing an empty section. Each card can be dismissed; the
 * dismissal persists across reloads until that situation changes or clears. */
export function NeedsALook({ accounts, status }: { accounts: Account[] | null; status: SyncStatus | null }) {
  useTranslation()
  const [dismissed, setDismissed] = useState<string[]>(loadDismissed)
  const items = buildItems(accounts, status)
  const live = items.map(signature).join('\n')
  // Both sources must have answered before "this item is gone" means anything —
  // while they're still in flight there are no items at all, and pruning then
  // would drop every dismissal on each page load.
  const loaded = accounts !== null && status !== null

  // Forget dismissals whose situation is gone, so the store can't grow without
  // bound and a problem that recurs later is surfaced fresh rather than staying
  // silenced by a dismissal from weeks ago.
  useEffect(() => {
    if (!loaded) return
    const active = new Set(live ? live.split('\n') : [])
    setDismissed((prev) => {
      const next = prev.filter((k) => active.has(k))
      return next.length === prev.length ? prev : next
    })
  }, [loaded, live])

  useEffect(() => {
    if (!browserDataCacheEnabled()) return
    try {
      window.localStorage?.setItem(STORAGE_KEY, JSON.stringify(dismissed))
    } catch {
      // Unavailable/full storage — dismissals just won't survive this reload.
    }
  }, [dismissed])

  const visible = items.filter((item) => !dismissed.includes(signature(item)))
  if (visible.length === 0) return null

  return (
    <div className="flex flex-col gap-2.5">
      <div className="flex items-center gap-2.5">
        <h2 className="text-base font-extrabold tracking-tight text-text">{t("Needs a look")}</h2>
        <span className="inline-flex h-5 min-w-5 items-center justify-center rounded-chip bg-warning-soft px-1.5 font-mono text-xs font-bold text-warning">
          {formatNumber(visible.length)}
        </span>
      </div>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        {visible.map((item) => (
          <div
            key={item.key}
            className={cn('flex items-center gap-3 rounded-card border border-border border-s-[3px] border-s-warning bg-surface p-4 shadow-sm',
              item.soundCloudVerification && 'flex-wrap')}
          >
            {/* Solid bg-warning + text-surface (not the soft-tinted bg-warning-soft
                text-warning used elsewhere), matching the app's other solid chips
                (e.g. the primary button's bg-accent text-on-accent) — an
                outline glyph in the same hue as a light fill is too
                low-contrast to read as anything but blank. --color-surface
                inverts appropriately per theme (light in light mode, dark in
                dark mode), so this stays legible against --color-warning's
                own per-theme fill in both. */}
            <span className="flex size-8 shrink-0 items-center justify-center rounded-control bg-warning text-surface">
              <item.icon className="size-[18px]" aria-hidden="true" />
            </span>
            <div className="min-w-0 flex-1">
              <p className="text-sm font-bold text-text">{item.title}</p>
              <p className="text-xs leading-relaxed text-text-2">{item.description}</p>
              {item.containerStorageHelp && (
                <LinkButton
                  href="https://github.com/ahnafnafee/songmirror/blob/main/docs/docker-image.md#sync-reports-that-it-cannot-open-the-database"
                  target="_blank"
                  rel="noopener noreferrer"
                  size="sm"
                  variant="secondary"
                  className="mt-2"
                >
                  {t("Fix Docker storage")}
                </LinkButton>
              )}
              {item.details && item.details.length > 0 && (
                <ul className="mt-1.5 flex flex-col gap-0.5">
                  {item.details.map((line) => (
                    <li key={line} className="truncate font-mono text-[11px] leading-relaxed text-text-3" title={line}>
                      {line}
                    </li>
                  ))}
                </ul>
              )}
            </div>
            {(item.soundCloudVerification || item.action) && (
              <div className={item.soundCloudVerification ? 'order-last flex w-full flex-wrap gap-2 ps-11' : 'shrink-0'}>
                {item.soundCloudVerification && (
                  <LinkButton href="https://soundcloud.com/you/sets" target="_blank" rel="noopener noreferrer" size="sm">
                    {t('Open SoundCloud')}
                  </LinkButton>
                )}
                {item.action && (
                  <Link
                    to={item.action.to}
                    className={`${BUTTON_BASE_CLASSES} ${BUTTON_SIZE_CLASSES.sm} ${BUTTON_VARIANT_CLASSES[item.soundCloudVerification ? 'secondary' : 'primary']}`}
                  >
                    {item.action.label}
                  </Link>
                )}
              </div>
            )}
            <button
              type="button"
              onClick={() => setDismissed((prev) => [...prev, signature(item)])}
              title={t("Dismiss")}
              aria-label={t("Dismiss: {{itemTitle}}", { itemTitle: item.title })}
              className="flex size-7 shrink-0 items-center justify-center rounded-control text-text-3 transition-colors duration-fast hover:bg-surface-2 hover:text-text"
            >
              <LuX className="size-4" aria-hidden="true" />
            </button>
          </div>
        ))}
      </div>
    </div>
  )
}
