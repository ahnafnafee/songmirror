import { t, Trans, useTranslation } from '@/i18n'
import { Fragment, useLayoutEffect, useRef, useState, type HTMLAttributes, type ReactNode } from 'react'
import { LuArrowLeft, LuArrowRight, LuCheck, LuInfo, LuTriangleAlert, LuX } from 'react-icons/lu'

import { api, errorMessage } from '@/api'
import { Button } from '@/components/ui/Button'
import { IntervalField } from '@/components/ui/IntervalField'
import { Modal } from '@/components/ui/Modal'
import { RadioCard } from '@/components/ui/RadioCard'
import { ServiceLogo } from '@/components/ui/ServiceLogo'
import { SettingsGroup } from '@/components/ui/SettingsGroup'
import { TextField } from '@/components/ui/TextField'
import { Toggle } from '@/components/ui/Toggle'
import { Tooltip } from '@/components/ui/Tooltip'
import { useSettings } from '@/hooks/useSettings'
import {
  canBeSyncSource,
  canParticipateInSync,
  canReceiveLikedTracks,
  canSyncAccount,
  hasFavorites,
  hasPlaylists,
  isListedAccount,
} from '@/lib/accountCapabilities'
import { cn } from '@/lib/cn'
import { SERVICE_GROUPS, serviceGroupOf, serviceLogoId, tagDot, tagLabel, tagText, type ServiceGroup } from '@/lib/constants'
import { intervalSeconds, isValidIntervalText, isValidPositiveInt } from '@/lib/format'
import { nativeLikedTracksName, providerLikedTracksLabel } from '@/lib/likedTracks'
import {
  authorityProvidersOf,
  buildSyncSummaryRows,
  canUseSyncAccount,
  enabledProvidersOf,
  lockedProvidersOf,
  parseCsv,
} from '@/lib/syncSummary'
import { PlaylistFilterField } from '../settings/PlaylistFilterField'
import { MergeDestinationFields, MergeSourcesFields } from './MergeFields'
import type {
  Account,
  LikedTrackRoute,
  LikedTrackRoutes,
  MergeRemovalStrategy,
  SyncDestination,
  SyncJob,
  SyncJobUpsertRequest,
  SyncMode,
  SyncSource,
} from '@/types'

// Kept as strings locally (not the SyncJob numbers) so they compose directly
// with TextField and the existing string-based validators; converted to
// numbers only in the request built at save time.
interface JobFormState {
  name: string
  enabled: boolean
  mode: SyncMode
  source: string
  authorities: string
  providers: string
  playlists: string
  playlist_name_template: string
  sync_playlists: boolean
  liked_tracks: boolean
  saved_albums: boolean
  liked_routes: LikedTrackRoutes
  interval: string
  release_days: string
  max_adds: string
  /** UI-only switch; persisted as max_removals (0 = off, the safe default). */
  mirror_removals: boolean
  max_removals: string
  apply_large_removals: boolean
  match_originals: boolean
  download: boolean
  sources: SyncSource[]
  destination: SyncDestination | null
  removal_strategy: MergeRemovalStrategy
}

const NEW_JOB_DEFAULTS: JobFormState = {
  name: '',
  enabled: true,
  mode: 'oneway',
  source: 'spotify',
  authorities: '',
  providers: '',
  playlists: '',
  playlist_name_template: '',
  sync_playlists: true,
  liked_tracks: false,
  saved_albums: false,
  liked_routes: {},
  interval: '15m',
  release_days: '',
  max_adds: '200',
  mirror_removals: false,
  max_removals: '25',
  apply_large_removals: false,
  match_originals: false,
  download: false,
  sources: [],
  destination: null,
  removal_strategy: 'append_only',
}

function formFromJob(job: SyncJob | null): JobFormState {
  if (!job) return { ...NEW_JOB_DEFAULTS, liked_routes: {} }
  return {
    name: job.name,
    enabled: job.enabled,
    mode: job.mode,
    source: job.source,
    authorities: job.authorities || '',
    providers: job.providers,
    playlists: job.playlists,
    playlist_name_template: job.playlist_name_template ?? '',
    sync_playlists: job.sync_playlists ?? true,
    liked_tracks: job.liked_tracks ?? false,
    saved_albums: job.saved_albums ?? false,
    liked_routes: { ...(job.liked_routes ?? {}) },
    interval: job.interval,
    release_days: String(job.release_days ?? ''),
    max_adds: String(job.max_adds),
    mirror_removals: job.mode === 'merge' ? job.removal_strategy === 'mirror' : job.max_removals > 0,
    // Keep a sane cap staged so switching mirroring on doesn't start from 0.
    max_removals: job.max_removals > 0 ? String(job.max_removals) : '25',
    apply_large_removals: job.apply_large_removals,
    match_originals: job.match_originals ?? false,
    download: job.download,
    sources: [...(job.sources ?? [])],
    destination: job.destination ? { ...job.destination } : null,
    removal_strategy: job.removal_strategy ?? 'append_only',
  }
}

/** Keep exactly one explicit destination choice for every participating peer
 * except the provider whose native liked collection is the source. Existing
 * choices survive service/source changes; newly-added destinations default to
 * their own native liked collection. */
function normalizedLikedRoutes(
  routes: LikedTrackRoutes,
  providerIds: Iterable<string>,
  sourceId: string,
  receivesLikes: (providerId: string) => boolean,
): LikedTrackRoutes {
  const normalized: LikedTrackRoutes = {}
  for (const providerId of providerIds) {
    if (providerId === sourceId) continue
    // A participant that cannot write its own liked collection gets no route
    // at all. Staging a default one here would save a job that fails per pass.
    if (!receivesLikes(providerId)) continue
    const current = routes[providerId]
    normalized[providerId] = current?.kind === 'playlist'
      ? { kind: 'playlist', name: current.name }
      : { kind: 'native' }
  }
  return normalized
}

// The wizard's five steps, in order. `intro` is the one friendly sentence
// shown above each step's fields; `label` is what the stepper shows.
const STEPS = [
  { get label() { return t("Direction") }, get intro() { return t("Which way changes flow between your services.") } },
  { get label() { return t("Services") }, get intro() { return t("Which services to keep in sync.") } },
  { get label() { return t("Playlists") }, get intro() { return t("Limit syncing to specific playlists, or leave empty to sync every same-named pair.") } },
  { get label() { return t("Schedule") }, get intro() { return t("Run this sync on its own schedule, or only when you trigger it yourself.") } },
  { get label() { return t("Limits & downloads") }, get intro() { return t("Guardrails so one pass can't make a huge change, plus an optional offline copy of what's synced.") } },
] as const

/** Everything the wizard may offer. A history service with no playlists of
 * its own can still supply tracks or receive loves, so it belongs here while
 * staying out of the transfer and playlist-link pickers. */
function syncCandidates(accounts: Account[]): Account[] {
  return accounts.filter((account) => isListedAccount(account) &&
    (account.transferable || canParticipateInSync(account)))
}

/** A followers/services toggle chip — `locked` marks whichever service is
 * currently this job's sync source, which is always included and can't be
 * toggled off. */
function ProviderChip({
  account,
  checked,
  locked,
  role,
  onToggle,
}: {
  account: Account
  checked: boolean
  locked: boolean
  role?: 'source' | 'order' | 'authority' | 'mirror'
  onToggle: () => void
}) {
  useTranslation()
  const connected = canParticipateInSync(account)
  const sourceOnly = connected && !canSyncAccount(account) && !canReceiveLikedTracks(account)
  // Connected, but playlist writes are unsupported. Last.fm can still be a
  // source and receive loves, so it stays togglable —
  // the annotation is what stops the chip reading as a playlist destination.
  const playlistless = connected && !hasPlaylists(account)
  const unavailableLabel = account.state === 'connected' ? t("catalog only") : t("not connected")
  const logoId = serviceLogoId(account.provider)

  return (
    <button
      type="button"
      onClick={connected && !locked && !sourceOnly ? onToggle : undefined}
      disabled={!connected || locked || sourceOnly}
      aria-pressed={connected ? checked : undefined}
      title={
        !connected
          ? account.state === 'connected'
            ? t("{{accountName}} has catalog-only access and cannot participate in syncing.", { accountName: account.name })
            : t("Connect {{accountName}} on the Accounts page to include it in syncing.", { accountName: account.name })
          : locked
            ? role === 'order'
              ? t('{{accountName}} is the order authority and is always included.', { accountName: account.name })
              : role === 'authority'
                ? t('{{accountName}} is an authority and is always included.', { accountName: account.name })
                : t('{{accountName}} is the sync source and is always included.', { accountName: account.name })
            : undefined
      }
      className={cn(
        'inline-flex h-9 items-center gap-2 rounded-chip border-[1.5px] px-3 text-[13px] font-semibold transition-colors duration-fast',
        !connected
          ? 'cursor-not-allowed border-dashed border-border text-text-3 opacity-60'
          : checked
            ? cn('border-accent bg-accent-soft text-accent', locked && 'cursor-default')
            : 'border-border-strong text-text-2 hover:bg-surface-2',
      )}
    >
      {logoId ? (
        <ServiceLogo service={logoId} className={cn('size-4 shrink-0', connected && tagText(account.provider))} />
      ) : (
        <span className={cn('size-2 shrink-0 rounded-full', tagDot(account.provider))} aria-hidden="true" />
      )}
      {account.name}
      {role && connected && checked && (
        <span className="rounded-full bg-accent px-1.5 py-[1px] font-mono text-[9px] font-bold uppercase tracking-wide text-on-accent">
          {{ source: t('source'), order: t('order'), authority: t('authority'), mirror: t('mirror') }[role]}
        </span>
      )}
      {playlistless && <span className="font-normal text-text-3">{sourceOnly ? t("Read-only") : t("no playlists")}</span>}
      {!connected && <span className="font-normal text-text-3">{unavailableLabel}</span>}
    </button>
  )
}

/** Single-select variant for the Direction step's "which provider is the
 * source of truth" picker — same visual language as ProviderChip, but
 * exclusive-choice (radio) rather than a toggle set. */
function SourceChip({ account, selected, onSelect }: { account: Account; selected: boolean; onSelect: () => void }) {
  useTranslation()
  // Reading is enough to be the source of truth, so a history service with no
  // playlists of its own still qualifies.
  const connected = canBeSyncSource(account)
  const unavailableLabel = account.state === 'connected' ? t("catalog only") : t("not connected")
  const logoId = serviceLogoId(account.provider)

  return (
    <button
      type="button"
      role="radio"
      aria-checked={connected ? selected : undefined}
      onClick={connected ? onSelect : undefined}
      disabled={!connected}
      title={
        !connected
          ? account.state === 'connected'
            ? t("{{accountName}} has catalog-only access and cannot be a sync source.", { accountName: account.name })
            : t("Connect {{accountName}} on the Accounts page to choose it as the source.", { accountName: account.name })
          : undefined
      }
      className={cn(
        'inline-flex h-9 items-center gap-2 rounded-chip border-[1.5px] px-3 text-[13px] font-semibold transition-colors duration-fast',
        !connected
          ? 'cursor-not-allowed border-dashed border-border text-text-3 opacity-60'
          : selected
            ? 'border-accent bg-accent-soft text-accent'
            : 'border-border-strong text-text-2 hover:bg-surface-2',
      )}
    >
      {logoId ? (
        <ServiceLogo service={logoId} className={cn('size-4 shrink-0', connected && tagText(account.provider))} />
      ) : (
        <span className={cn('size-2 shrink-0 rounded-full', tagDot(account.provider))} aria-hidden="true" />
      )}
      {account.name}
      {!connected && <span className="font-normal text-text-3">{unavailableLabel}</span>}
    </button>
  )
}

const SERVICE_GROUP_LABELS: Record<ServiceGroup, string> = {
  get streaming() { return t("Streaming services") },
  get self_hosted() { return t("Self-hosted servers") },
  get history() { return t("Listening history") },
}

/** Every service, sectioned by kind so the list still scans as it grows. */
function ServiceGroups({
  accounts,
  children,
  ...props
}: { accounts: Account[]; children: (account: Account) => ReactNode } & Omit<HTMLAttributes<HTMLDivElement>, 'children'>) {
  useTranslation()
  return (
    <div {...props} className="flex flex-col gap-3">
      {SERVICE_GROUPS.map((group) => {
        const members = accounts.filter((account) => serviceGroupOf(account.provider) === group)
        return members.length > 0 && (
          <div key={group} className="flex flex-col gap-1.5">
            <span className="font-mono text-[10px] font-semibold uppercase tracking-wide text-text-3">
              {SERVICE_GROUP_LABELS[group]}
            </span>
            <div className="flex flex-wrap gap-2">{members.map((account) => children(account))}</div>
          </div>
        )
      })}
    </div>
  )
}

/** Compact numbered stepper — always fits the modal at any width (no
 * horizontal scroll): small circular markers connected by lines that
 * flex-grow to fill the row, with the label shown only for the current step
 * (as a caption below) rather than on every marker. This is a config people
 * revisit, not a linear onboarding wizard, so every marker stays clickable
 * regardless of visited state. */
function StepTabs({ current, visited, onJump }: { current: number; visited: Set<number>; onJump: (i: number) => void }) {
  useTranslation()
  return (
    <div className="flex flex-col gap-2">
      <div role="radiogroup" aria-label={t("Sync setup steps")} className="flex items-center">
        {STEPS.map((s, i) => {
          const isCurrent = i === current
          const isVisited = visited.has(i) && !isCurrent
          return (
            <div key={s.label} className={cn('flex items-center', i < STEPS.length - 1 && 'flex-1')}>
              <button
                type="button"
                role="radio"
                aria-checked={isCurrent}
                aria-label={s.label}
                title={s.label}
                onClick={() => onJump(i)}
                className={cn(
                  'flex size-8 shrink-0 items-center justify-center rounded-full font-mono text-[11px] font-bold transition-colors duration-fast',
                  isCurrent
                    ? 'bg-accent text-on-accent ring-2 ring-accent/25'
                    : isVisited
                      ? 'bg-success-soft text-success hover:bg-success-soft/70'
                      : 'bg-surface-2 text-text-3 hover:bg-border',
                )}
              >
                {isVisited ? <LuCheck className="size-3.5" strokeWidth={3} aria-hidden="true" /> : i + 1}
              </button>
              {i < STEPS.length - 1 && (
                <span aria-hidden="true" className={cn('mx-1 h-px flex-1', i < current ? 'bg-success/50' : 'bg-border')} />
              )}
            </div>
          )
        })}
      </div>
      <p className="text-center font-mono text-[11px] font-semibold tracking-wide text-text-2">
        {t("Step {{current, number}} of {{value, number}} · {{value2}}", { current: current + 1, value: STEPS.length, value2: STEPS[current].label })}
      </p>
    </div>
  )
}

interface Props {
  open: boolean
  onClose: () => void
  /** null = creating a new sync job. */
  job: SyncJob | null
  /** Saved syncs, to warn when two one-way syncs copy into each other. */
  otherSyncs?: SyncJob[]
  accounts: Account[]
  accountsReady: boolean
  onSaved: () => void
}

const FORM_ID = 'sync-wizard-form'

/** Playlist filters overlap when either is empty ("every playlist") or they share a name. */
function playlistFiltersOverlap(left: string, right: string): boolean {
  const a = parseCsv(left).map((name) => name.toLocaleLowerCase())
  const b = new Set(parseCsv(right).map((name) => name.toLocaleLowerCase()))
  return a.length === 0 || b.size === 0 || a.some((name) => b.has(name))
}

function normalizeSourceFavorites(form: JobFormState, accounts: Account[]): JobFormState {
  const source = accounts.find((account) => account.id === form.source)
  if (!form.liked_tracks || !source || hasFavorites(source)) return form
  return { ...form, sync_playlists: true, liked_tracks: false, liked_routes: {} }
}

/** Create/edit a single named sync job — Direction (mode + one-way source),
 * Services (participating providers), Playlists, Schedule (this job's own
 * interval + active toggle), and Limits & downloads (safety caps + opting
 * into the global download mirror), ending with a plain-English review.
 * Saves via POST/PUT /api/syncs; the only /api/settings traffic is a
 * read-only fetch of the global download folder, purely to show it in the
 * review's Downloads row. */
export function SyncWizard({ open, onClose, job, otherSyncs = [], accounts, accountsReady, onSaved }: Props) {
  useTranslation()
  const { settings } = useSettings()
  const [form, setForm] = useState<JobFormState>(NEW_JOB_DEFAULTS)
  // N-way has no mirror-only service and saved albums carry no tracks, so neither can use originals.
  const supportsMatchOriginals = !form.saved_albums && form.mode !== 'nway'
  const [step, setStep] = useState(0)
  const [visited, setVisited] = useState<Set<number>>(() => new Set([0]))
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const session = useRef<{ jobId: string | null; accountsLoaded: boolean } | null>(null)

  // Fresh state every time the wizard (re)opens, so a previous attempt (or a
  // different job) never leaks into a new session. Layout effect: it must
  // apply BEFORE paint, or editing an N-way job flashes one frame of the
  // one-way defaults (Source-of-truth picker included).
  useLayoutEffect(() => {
    if (!open) {
      session.current = null
      return
    }
    const jobId = job?.id ?? null
    const connected = syncCandidates(accounts).filter(canSyncAccount)
    const providerIds = connected.map((account) => account.id).join(',')
    const defaultSource = connected.find((account) => account.provider === 'spotify')?.id ?? connected[0]?.id
    if (session.current?.jobId === jobId) {
      // An initially uncached account list may arrive after typing begins.
      // Seed its defaults once without replacing the draft or current step.
      if (!job && !session.current.accountsLoaded && accounts.length > 0) {
        session.current.accountsLoaded = true
        setForm((previous) => normalizeSourceFavorites({
          ...previous,
          providers: providerIds,
          source: defaultSource ?? previous.source,
        }, accounts))
      } else {
        setForm((previous) => normalizeSourceFavorites(previous, accounts))
      }
      return
    }
    session.current = { jobId, accountsLoaded: accounts.length > 0 }
    const initial = formFromJob(job)
    if (!job) {
      // Snapshot the connected peers now. Persisting an empty sentinel would
      // make this job silently gain every provider connected in the future.
      initial.providers = providerIds
      initial.source = defaultSource ?? initial.source
    }
    setForm(normalizeSourceFavorites(initial, accounts))
    setStep(0)
    setVisited(new Set([0]))
    setSaving(false)
    setError(null)
  }, [open, job, accounts])

  function goToStep(i: number) {
    setStep(i)
    setVisited((prev) => (prev.has(i) ? prev : new Set(prev).add(i)))
  }

  function setField<K extends keyof JobFormState>(key: K, value: JobFormState[K]) {
    setForm((prev) => ({ ...prev, [key]: value }))
  }

  const syncPeers = syncCandidates(accounts)

  // One-way uses this as its source of truth. In group mode it is the order
  // authority: playlist names and sequence follow it, while membership can be
  // changed on any authority.
  const syncSource = form.source || 'spotify'
  const sourceAccount = syncPeers.find((account) => account.id === syncSource)
  const soundCloudSource = form.mode !== 'nway' && sourceAccount?.provider === 'soundcloud'
  const authorityIds = authorityProvidersOf({ mode: form.mode, authorities: form.authorities })
  const lockedProviderIds = lockedProvidersOf({
    mode: form.mode,
    source: form.source,
    authorities: form.authorities,
  })
  if (form.liked_tracks) lockedProviderIds.add(syncSource)

  const availablePeers = syncPeers.filter((account) => canUseSyncAccount(form, account) ||
    (form.saved_albums && !hasPlaylists(account) && canReceiveLikedTracks(account)))
  const enabledProviders = enabledProvidersOf(form, availablePeers)
  const availableIds = new Set(availablePeers.map((account) => account.id))
  const configuredIds = new Set([...parseCsv(form.providers), ...(job ? lockedProviderIds : [])])
  const unavailableIds = new Set([...configuredIds].filter((id) => !availableIds.has(id)))
  const albumAccountsValid = form.mode === 'oneway' && enabledProviders.has(syncSource) &&
    enabledProviders.size >= 2 && [...enabledProviders].every((id) =>
      syncPeers.some((account) => account.id === id && canParticipateInSync(account)))
  // Two one-way syncs that copy into each other bring every deletion back: the
  // reverse sync restores what this sync's source lost. Empty lists mean "all".
  const reverseSync = form.mode === 'oneway' && form.sync_playlists
    ? otherSyncs.find((other) => {
        const otherTargets = parseCsv(other.providers)
        return other.id !== job?.id && other.enabled && other.mode === 'oneway' && other.sync_playlists
          && other.source !== syncSource && enabledProviders.has(other.source)
          && (otherTargets.length === 0 || otherTargets.includes(syncSource))
          && playlistFiltersOverlap(form.playlists, other.playlists)
      })
    : undefined
  const reverseSyncWarning = reverseSync ? (
    <p role="status" className="rounded-control bg-warning-soft px-3.5 py-2.5 text-xs leading-relaxed text-text-2">
      {t("The sync {{syncName}} already copies {{destination}} back to {{source}}, so songs you delete come back. Use one Bidirectional sync instead to keep deletions.", {
        syncName: reverseSync.name,
        destination: accounts.find((account) => account.id === reverseSync.source)?.name ?? reverseSync.source,
        source: sourceAccount?.name ?? syncSource,
      })}
    </p>
  ) : null
  // Which participants can actually write their own liked collection. Last.fm
  // only can once its session is authorized, so this is state, not a constant.
  const likeReceivers = new Set(accounts.filter(canReceiveLikedTracks).map((account) => account.id))
  const receivesLikes = (providerId: string) => likeReceivers.has(providerId)
  const connectedPeerIds = new Set(syncPeers.filter(canSyncAccount).map((account) => account.id))

  function csvInPeerOrder(ids: Set<string>) {
    const ordered = syncPeers.filter((account) => ids.has(account.id)).map((account) => account.id)
    const seen = new Set(ordered)
    return [...ordered, ...[...ids].filter((id) => !seen.has(id))].join(',')
  }

  function selectMode(mode: SyncMode) {
    setForm((prev) => {
      const next = { ...prev, mode }
      const connected = syncPeers.filter(canSyncAccount).map((account) => account.id)
      if (mode === 'group') {
        const spotifyAccount = syncPeers.find(
          (account) => account.state === 'connected' && account.provider === 'spotify',
        )?.id
        const source = connected.includes(prev.source)
          ? prev.source
          : spotifyAccount
            ? spotifyAccount
            : connected[0] || prev.source
        const authorities = new Set(parseCsv(prev.authorities).filter((id) => connected.includes(id)))
        if (source) authorities.add(source)
        if (authorities.size < 2) {
          const second = connected.find((id) => id !== source)
          if (second) authorities.add(second)
        }
        const providers = new Set(parseCsv(prev.providers))
        for (const id of authorities) providers.add(id)
        next.source = source
        next.authorities = csvInPeerOrder(authorities)
        next.providers = csvInPeerOrder(providers)
      } else if (mode === 'oneway') {
        const providers = new Set(parseCsv(prev.providers))
        if (prev.source) providers.add(prev.source)
        next.providers = csvInPeerOrder(providers)
      } else if (mode === 'merge') {
        next.sync_playlists = true
        next.liked_tracks = false
        next.liked_routes = {}
        next.download = false
        next.mirror_removals = next.removal_strategy === 'mirror'
      }
      if (mode !== 'oneway' && next.saved_albums) {
        next.saved_albums = false
        next.sync_playlists = true
      }
      if (next.liked_tracks) {
        next.liked_routes = normalizedLikedRoutes(next.liked_routes, parseCsv(next.providers), next.source, receivesLikes)
      }
      return normalizeSourceFavorites(next, accounts)
    })
  }

  function selectOrderAuthority(id: string) {
    setForm((prev) => {
      const providers = new Set(parseCsv(prev.providers))
      providers.add(id)
      if (prev.mode !== 'group') {
        const previousSource = accounts.find((account) => account.id === prev.source)
        if (prev.source !== id && (!previousSource || !canUseSyncAccount({ ...prev, source: id }, previousSource))) {
          providers.delete(prev.source)
        }
        const providerCsv = csvInPeerOrder(providers)
        return normalizeSourceFavorites({
          ...prev,
          source: id,
          providers: providerCsv,
          liked_routes: prev.liked_tracks
            ? normalizedLikedRoutes(prev.liked_routes, parseCsv(providerCsv), id, receivesLikes)
            : prev.liked_routes,
        }, accounts)
      }
      const authorities = new Set(parseCsv(prev.authorities))
      authorities.add(id)
      const providerCsv = csvInPeerOrder(providers)
      return normalizeSourceFavorites({
        ...prev,
        source: id,
        authorities: csvInPeerOrder(authorities),
        providers: providerCsv,
        liked_routes: prev.liked_tracks
          ? normalizedLikedRoutes(prev.liked_routes, parseCsv(providerCsv), id, receivesLikes)
          : prev.liked_routes,
      }, accounts)
    })
  }

  function toggleAuthority(id: string) {
    if (!connectedPeerIds.has(id)) return
    setForm((prev) => {
      const authorities = new Set(parseCsv(prev.authorities))
      if (authorities.has(id)) {
        if (id === (prev.source || 'spotify')) return prev
        authorities.delete(id)
      } else {
        authorities.add(id)
      }
      const providers = new Set(parseCsv(prev.providers))
      providers.add(id)
      const providerCsv = csvInPeerOrder(providers)
      return {
        ...prev,
        authorities: csvInPeerOrder(authorities),
        providers: providerCsv,
        liked_routes: prev.liked_tracks
          ? normalizedLikedRoutes(prev.liked_routes, parseCsv(providerCsv), prev.source, receivesLikes)
          : prev.liked_routes,
      }
    })
  }

  // Match the runner's N-way playlist ordering. The saved liked-track source
  // supplies the native collection and can be a different account.
  const playlistAccounts = availablePeers.filter((account) =>
    enabledProviders.has(account.id) && canSyncAccount(account))
  const playlistPickerProviderId = form.mode !== 'nway'
    ? syncSource
    : playlistAccounts.find((account) => account.provider === 'spotify')?.id
      ?? playlistAccounts.find((account) => account.id === syncSource)?.id
      ?? playlistAccounts[0]?.id
      ?? null

  const likedSourceName = syncPeers.find((account) => account.id === syncSource)?.name ?? syncSource
  const likedPlaylistSuggestion = providerLikedTracksLabel(sourceAccount?.provider, likedSourceName)
  // Every enabled participant is listed, including one that cannot receive
  // loves yet, so the reason is visible instead of the service just missing.
  const likedDestinations = syncPeers.filter(
    (account) => enabledProviders.has(account.id) && account.id !== syncSource,
  )

  function setLikedTracks(selected: boolean) {
    setForm((prev) => {
      if (!selected) {
        return { ...prev, sync_playlists: true, liked_tracks: false, liked_routes: {} }
      }
      const source = playlistPickerProviderId || prev.source
      const providers = new Set(parseCsv(prev.providers))
      if (source) providers.add(source)
      const providerCsv = csvInPeerOrder(providers)
      return {
        ...prev,
        source,
        providers: providerCsv,
        sync_playlists: prev.playlists.trim().length > 0,
        liked_tracks: true,
        liked_routes: normalizedLikedRoutes(prev.liked_routes, parseCsv(providerCsv), source, receivesLikes),
      }
    })
  }

  function setPlaylistFilter(value: string) {
    setForm((prev) => ({
      ...prev,
      playlists: value,
      sync_playlists: value.trim().length > 0 || !prev.liked_tracks,
    }))
  }

  function setLikedRoute(providerId: string, route: LikedTrackRoute) {
    setForm((prev) => ({
      ...prev,
      liked_routes: { ...prev.liked_routes, [providerId]: route },
    }))
  }

  function toggleProvider(id: string) {
    if (lockedProviderIds.has(id)) return
    const next = new Set(parseCsv(form.providers))
    for (const lockedId of lockedProviderIds) next.add(lockedId)
    if (next.has(id)) next.delete(id)
    else next.add(id)
    const providerCsv = csvInPeerOrder(next)
    setForm((prev) => ({
      ...prev,
      providers: providerCsv,
      liked_routes: prev.liked_tracks
        ? normalizedLikedRoutes(prev.liked_routes, parseCsv(providerCsv), prev.source, receivesLikes)
        : prev.liked_routes,
    }))
  }

  function removeUnavailableProvider(id: string) {
    setForm((previous) => {
      const likedRoutes = { ...previous.liked_routes }
      delete likedRoutes[id]
      return {
        ...previous,
        providers: parseCsv(previous.providers).filter((provider) => provider !== id).join(','),
        authorities: parseCsv(previous.authorities).filter((authority) => authority !== id).join(','),
        liked_routes: likedRoutes,
      }
    })
  }

  const nameValid = form.name.trim().length > 0
  const supportsPlaylistNameTemplate = form.mode === 'oneway' && form.sync_playlists && !form.saved_albums
  const playlistNameTemplate = supportsPlaylistNameTemplate ? form.playlist_name_template.trim() : ''
  const playlistNameTemplateValid = !/[{}]/.test(playlistNameTemplate.replace(/\{(name|author)\}/g, ''))
  const intervalValid = isValidIntervalText(form.interval) && (intervalSeconds(form.interval) ?? 0) > 0
  const releaseDays = form.saved_albums || !form.release_days ? null : Number(form.release_days)
  const releaseDaysValid = releaseDays === null ||
    (isValidPositiveInt(form.release_days) && Number.isSafeInteger(releaseDays))
  const maxAddsValid = isValidPositiveInt(form.max_adds)
  const maxRemovalsValid = !form.mirror_removals || isValidPositiveInt(form.max_removals)
  const groupValid =
    form.mode !== 'group' ||
    (authorityIds.size >= 2 && authorityIds.has(syncSource) &&
      [...authorityIds].every((id) => connectedPeerIds.has(id) && enabledProviders.has(id)))
  const preservingExpiredLikedSource = job?.liked_tracks === true && job.source === syncSource &&
    accounts.some((account) => account.id === syncSource && account.state === 'expired' && isListedAccount(account))
  const likedRoutesValid =
    !form.liked_tracks ||
    ((enabledProviders.has(syncSource) || preservingExpiredLikedSource) &&
      [...enabledProviders]
        .filter((providerId) => providerId !== syncSource && receivesLikes(providerId))
        .every((providerId) => {
          const route = form.liked_routes[providerId]
          return route?.kind === 'native' || (route?.kind === 'playlist' && route.name.trim().length > 0)
        }))
  const resourceSelectionValid = (form.sync_playlists || form.liked_tracks || form.saved_albums) &&
    (!form.saved_albums || albumAccountsValid)
  const mergeDestinationValid =
    form.mode !== 'merge' ||
    Boolean(form.destination?.provider && (form.destination.playlist_id || form.destination.name.trim()))
  const mergeSourcesValid =
    form.mode !== 'merge' ||
    (form.sources.length > 0 &&
      !form.sources.some(
        (source) =>
          source.provider === form.destination?.provider && source.playlist_id === form.destination?.playlist_id,
      ))
  const formValid =
    nameValid && intervalValid && releaseDaysValid && maxAddsValid && maxRemovalsValid && groupValid &&
    likedRoutesValid && resourceSelectionValid && mergeDestinationValid && mergeSourcesValid && playlistNameTemplateValid

  // Only Direction's name (always valid) aside, Schedule (interval) and
  // Limits (caps) are the only steps with a bad state to block Next on.
  const stepValid = [
    groupValid,
    mergeDestinationValid,
    form.mode === 'merge' ? mergeSourcesValid : likedRoutesValid && resourceSelectionValid && playlistNameTemplateValid,
    intervalValid,
    releaseDaysValid && maxAddsValid && maxRemovalsValid,
  ]
  const isLastStep = step === STEPS.length - 1

  const previewJob: SyncJob = {
    id: job?.id ?? '',
    name: form.name.trim() || t("This sync"),
    enabled: form.enabled,
    mode: form.mode,
    source: form.source,
    authorities: form.authorities,
    providers: form.providers,
    playlists: form.playlists,
    sync_playlists: form.sync_playlists,
    liked_tracks: form.liked_tracks,
    saved_albums: form.saved_albums,
    liked_routes: form.liked_routes,
    interval: form.interval,
    release_days: releaseDays,
    max_adds: Number(form.max_adds) || 0,
    max_removals: form.mirror_removals ? Number(form.max_removals) || 0 : 0,
    apply_large_removals: form.mirror_removals && form.apply_large_removals,
    match_originals: supportsMatchOriginals && form.match_originals,
    download: !soundCloudSource && form.download,
    sources: form.sources,
    destination: form.destination,
    removal_strategy: form.mode === 'merge'
      ? (form.mirror_removals ? 'mirror' : 'append_only')
      : form.removal_strategy,
  }
  const summaryRows = buildSyncSummaryRows(previewJob, syncPeers, settings?.DOWNLOAD_DIR)

  async function handleSave() {
    if (!formValid) return
    setSaving(true)
    setError(null)
    try {
      const values: SyncJobUpsertRequest = {
        name: form.name.trim(),
        enabled: form.enabled,
        mode: form.mode,
        source: form.mode === 'merge' ? (form.sources[0]?.provider || form.source) : form.source,
        authorities: form.authorities,
        providers: form.mode === 'merge'
          ? [...new Set([
              ...form.sources.map((source) => source.provider),
              ...(form.destination?.provider ? [form.destination.provider] : []),
            ])].join(',')
          : form.providers,
        playlists: form.playlists,
        playlist_name_template: playlistNameTemplate,
        sync_playlists: form.mode === 'merge' ? true : form.sync_playlists,
        liked_tracks: form.mode === 'merge' ? false : form.liked_tracks,
        saved_albums: form.saved_albums,
        liked_routes: form.mode === 'merge' ? {} : form.liked_routes,
        interval: form.interval,
        release_days: releaseDays,
        max_adds: Number(form.max_adds),
        max_removals: form.mirror_removals ? Number(form.max_removals) : 0,
        apply_large_removals: form.mirror_removals && form.apply_large_removals,
        match_originals: supportsMatchOriginals && form.match_originals,
        download: form.mode !== 'merge' && !soundCloudSource && form.download,
        sources: form.mode === 'merge' ? form.sources : [],
        destination: form.mode === 'merge' ? form.destination : null,
        removal_strategy: form.mode === 'merge'
          ? (form.mirror_removals ? 'mirror' : 'append_only')
          : form.removal_strategy,
      }
      if (job) await api.updateSync(job.id, values)
      else await api.createSync(values)
      onSaved()
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={job ? t("Edit \"{{jobName}}\"", { jobName: job.name }) : t("New sync")}
      description={t("A self-contained sync configuration: direction, services, playlists, schedule, and limits.")}
      footer={
        <>
          {!nameValid && (
            <p className="text-xs leading-relaxed text-text-3 sm:me-auto sm:self-center">
              {t("Enter a name at the top to save this sync.")}
            </p>
          )}
          <Button type="button" variant="secondary" onClick={onClose} disabled={saving}>
            {t("Cancel")}
          </Button>
          <Button type="submit" form={FORM_ID} loading={saving} disabled={!formValid}>
            {job ? t("Save changes") : t("Create sync")}
          </Button>
        </>
      }
    >
      <form
        id={FORM_ID}
        className="flex flex-col gap-4 py-1"
        onSubmit={(e) => {
          e.preventDefault()
          void handleSave()
        }}
      >
        {error && <p className="rounded-control bg-danger-soft px-3 py-2 text-sm text-danger">{error}</p>}

        <TextField
          label={t("Name")}
          help={t("Shown in your list of syncs, e.g. \"Workout playlists\" or \"Family Spotify\".")}
          placeholder={t("e.g. Default")}
          required
          value={form.name}
          onChange={(e) => setField('name', e.target.value)}
        />

        <StepTabs current={step} visited={visited} onJump={goToStep} />

        <SettingsGroup label={STEPS[step].label.toUpperCase()}>
          <p className="text-xs leading-relaxed text-text-3">{STEPS[step].intro}</p>

          {step === 0 && (
            <>
              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                <RadioCard
                  name="sync-mode"
                  value="oneway"
                  checked={form.mode === 'oneway'}
                  onChange={() => selectMode('oneway')}
                  title={t("One-way →")}
                  description={t("One provider is the source of truth. Everyone else follows it, and it's never modified.")}
                />
                <RadioCard
                  name="sync-mode"
                  value="nway"
                  checked={form.mode === 'nway'}
                  onChange={() => selectMode('nway')}
                  title={t("Bidirectional (N-way) ⇄")}
                  description={t("A track added on any connected service reaches all the others. Removals sync too when Sync removals is on.")}
                />
                <RadioCard
                  name="sync-mode"
                  value="group"
                  checked={form.mode === 'group'}
                  onChange={() => selectMode('group')}
                  title={t("Authority group ⇆")}
                  description={t("Two or more trusted services contribute changes; every other selected service only mirrors them.")}
                />
                <RadioCard
                  name="sync-mode"
                  value="merge"
                  checked={form.mode === 'merge'}
                  onChange={() => selectMode('merge')}
                  title={t("Merge sources →")}
                  description={t("Combine multiple library playlists or public links into one scheduled destination playlist.")}
                />
              </div>

              {form.mode === 'oneway' && (
                <div className="flex flex-col gap-2.5 border-t border-border pt-3.5">
                  <div>
                    <span className="text-[12.5px] font-semibold text-text-2">{t("Source of truth")}</span>
                    <p className="mt-1 text-xs leading-relaxed text-text-3">
                      {t("This provider's playlists are the source of truth. Every other service follows it, and it's never modified.")}
                    </p>
                  </div>
                  <ServiceGroups role="radiogroup" aria-label={t("Source of truth")} accounts={syncPeers}>
                    {(account) => (
                      <SourceChip
                        key={account.id}
                        account={account}
                        selected={syncSource === account.id}
                        onSelect={() => selectOrderAuthority(account.id)}
                      />
                    )}
                  </ServiceGroups>
                  {reverseSyncWarning}
                </div>
              )}

              {form.mode === 'group' && (
                <div className="flex flex-col gap-4 border-t border-border pt-3.5">
                  <div className="flex flex-col gap-2.5">
                    <div>
                      <span className="text-[12.5px] font-semibold text-text-2">{t("Order authority")}</span>
                      <p className="mt-1 text-xs leading-relaxed text-text-3">
                        {t("Playlist names and track sequence follow this service. New membership can still come from any authority below.")}
                      </p>
                    </div>
                    <ServiceGroups role="radiogroup" aria-label={t("Order authority")} accounts={syncPeers.filter(canSyncAccount)}>
                      {(account) => (
                        <SourceChip
                          key={account.id}
                          account={account}
                          selected={syncSource === account.id}
                          onSelect={() => selectOrderAuthority(account.id)}
                        />
                      )}
                    </ServiceGroups>
                  </div>

                  <div className="flex flex-col gap-2.5">
                    <div>
                      <span className="text-[12.5px] font-semibold text-text-2">{t("Membership authorities")}</span>
                      <p className="mt-1 text-xs leading-relaxed text-text-3">
                        {t("Additions and confirmed removals on any selected authority flow to the full group. Choose at least two; the order authority is always included.")}
                      </p>
                    </div>
                    <ServiceGroups accounts={syncPeers.filter(canSyncAccount)}>
                      {(account) => {
                        const selected = authorityIds.has(account.id)
                        const isOrder = account.id === syncSource
                        return (
                          <ProviderChip
                            key={account.id}
                            account={account}
                            checked={selected}
                            locked={isOrder}
                            role={isOrder && selected ? "order" : selected ? "authority" : undefined}
                            onToggle={() => toggleAuthority(account.id)}
                          />
                        )
                      }}
                    </ServiceGroups>
                    {!groupValid && (
                      <p className="text-xs leading-relaxed text-danger">
                        {t("Select at least two connected authorities, including the order authority.")}
                      </p>
                    )}
                  </div>
                </div>
              )}
            </>
          )}

          {step === 1 && (
            form.mode === 'merge' ? (
              <MergeDestinationFields
                accounts={accounts}
                destination={form.destination}
                onChange={(destination) => setField('destination', destination)}
              />
            ) : (
              <>
              {accountsReady && unavailableIds.size > 0 && (
                <section aria-labelledby="sync-unavailable-heading"
                  className="overflow-hidden rounded-control border border-warning/35 border-s-[3px] border-s-warning bg-warning-soft">
                  <div className="flex items-center gap-2.5 px-3 py-2.5">
                    <span className="grid size-7 shrink-0 place-items-center rounded-control bg-warning text-surface">
                      <LuTriangleAlert aria-hidden="true" className="size-4" />
                    </span>
                    <h3 id="sync-unavailable-heading" className="text-sm font-bold text-text">{t("Unavailable accounts")}</h3>
                  </div>
                  <ul className="divide-y divide-border border-t border-warning/25 bg-surface">
                    {[...unavailableIds].map((id) => {
                      const account = accounts.find((account) => account.id === id)
                      const name = account?.name ?? tagLabel(id)
                      const logo = serviceLogoId(account?.provider ?? id)
                      const required = id === syncSource && lockedProviderIds.has(id)
                      return (
                        <li key={id} className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5 px-3 py-2 text-sm text-text">
                          <span className="flex min-w-0 flex-1 basis-28 items-center gap-2 font-semibold">
                            {logo && <ServiceLogo service={logo} className="size-4 shrink-0" />}
                            <span className="min-w-0 break-words">{name}</span>
                          </span>
                          {required ? (
                            <Button variant="secondary" size="sm" className="ms-auto max-w-full" onClick={() => goToStep(form.mode === 'nway' ? 2 : 0)}>
                              {form.mode === 'nway' ? t("Playlists") : t("Choose a new source")}
                            </Button>
                          ) : (
                            <Button variant="secondary" size="sm" className="ms-auto max-w-full"
                              icon={<LuX aria-hidden="true" className="size-3.5 shrink-0" />}
                              aria-label={t("Remove {{sourceName}}", { sourceName: name })} onClick={() => removeUnavailableProvider(id)}>
                              {t("Remove")}
                            </Button>
                          )}
                        </li>
                      )
                    })}
                  </ul>
                </section>
              )}
              <ServiceGroups accounts={syncPeers.filter((account) => !unavailableIds.has(account.id) &&
                (account.state !== 'connected' || availableIds.has(account.id)))}>
                {(account) => {
                  const locked = lockedProviderIds.has(account.id)
                  const checked = locked || enabledProviders.has(account.id)
                  const role =
                    form.mode === 'group'
                      ? account.id === syncSource && authorityIds.has(account.id)
                        ? 'order'
                        : authorityIds.has(account.id)
                          ? 'authority'
                          : checked
                            ? 'mirror'
                            : undefined
                      : form.mode === 'oneway' && account.id === syncSource
                        ? 'source'
                        : form.liked_tracks && account.id === syncSource
                          ? 'source'
                        : undefined
                  return (
                    <ProviderChip
                      key={account.id}
                      account={account}
                      checked={checked}
                      locked={locked}
                      role={role}
                      onToggle={() => toggleProvider(account.id)}
                    />
                  )
                }}
              </ServiceGroups>
              {reverseSyncWarning}
              </>
            )
          )}

          {step === 2 && (
            form.mode === 'merge' ? (
              <MergeSourcesFields
                accounts={accounts}
                sources={form.sources}
                destination={form.destination}
                onChange={(sources) => setField('sources', sources)}
              />
            ) : (
            <div className="flex flex-col gap-4">
              <Toggle
                checked={form.saved_albums}
                disabled={!albumAccountsValid && !form.saved_albums}
                label={t("Saved albums")}
                description={t("One-way across all services. Uses native saved albums, album playlists, or liked tracks. Never removes albums.")}
                onChange={(selected) => setForm((previous) => ({
                  ...previous, saved_albums: selected, sync_playlists: !selected,
                  liked_tracks: false, liked_routes: {}, download: false,
                  mirror_removals: false, apply_large_removals: false, match_originals: false,
                }))}
              />
              {!albumAccountsValid && (
                <p className="text-xs text-text-3">{t("Select one-way sync with a source and at least one destination to sync saved albums.")}</p>
              )}
              {form.saved_albums ? (
                <div className="flex flex-col gap-2 text-xs leading-relaxed text-text-3">
                  <p>{t("All saved albums are included. Preview first, then run once or keep the schedule active.")}</p>
                  <p>{t("Connections without album-library access use album groups previously imported by SongMirror.")}</p>
                </div>
              ) : (
              <>
              <PlaylistFilterField
                value={form.playlists}
                onChange={setPlaylistFilter}
                preferredProviderId={playlistPickerProviderId}
                includeLikedTracks
                likedTracksAccount={form.liked_tracks ? sourceAccount : undefined}
                likedTracksSelected={form.liked_tracks}
                syncAllRegularPlaylists={form.sync_playlists}
                onLikedTracksChange={setLikedTracks}
              />

              {supportsPlaylistNameTemplate && (
                <TextField
                  label={t("Destination playlist name template")}
                  help={t("Leave blank to keep the source name. Use {name} for the playlist name and {author} for its creator.")}
                  placeholder={t("{author} - {name}")}
                  value={form.playlist_name_template}
                  onChange={(event) => setField('playlist_name_template', event.target.value)}
                  error={playlistNameTemplateValid ? undefined : t("Only {name} and {author} are supported placeholders.")}
                />
              )}

              {form.liked_tracks && (
                <section className="flex flex-col gap-3.5 border-t border-border pt-3.5">
                  {form.playlists.trim().length === 0 && (
                    <Toggle
                      checked={form.sync_playlists}
                      onChange={(selected) => setField('sync_playlists', selected)}
                      label={t("Also sync every regular playlist")}
                      description={t("Leave this off for a liked-tracks-only sync.")}
                    />
                  )}
                  <div>
                    <h3 className="text-[12.5px] font-semibold text-text-2">{t("Where should liked tracks go?")}</h3>
                    <p className="mt-1 text-xs leading-relaxed text-text-3">
                      {t("Choose each destination's built-in collection or create a regular playlist from {{likedPlaylistSuggestion}}.", { likedPlaylistSuggestion: likedPlaylistSuggestion })}
                    </p>
                  </div>

                  {likedDestinations.length === 0 ? (
                    <p className="rounded-control border border-dashed border-border-strong px-3 py-2.5 text-xs text-text-3">
                      {t("Add another service on the Services step to sync these liked tracks anywhere.")}
                    </p>
                  ) : (
                    <div className="flex flex-col gap-4">
                      {likedDestinations.map((account) => {
                        const route = form.liked_routes[account.id] ?? { kind: 'native' as const }
                        const playlistName = route.kind === 'playlist' ? route.name : ''
                        return (
                          <div key={account.id} className="flex flex-col gap-2">
                            <div className="flex items-center gap-2 text-[12.5px] font-semibold text-text-2">
                              {serviceLogoId(account.provider) ? (
                                <ServiceLogo service={serviceLogoId(account.provider)!} className={cn('size-4', tagText(account.provider))} />
                              ) : (
                                <span className={cn('size-2 rounded-full', tagDot(account.provider))} aria-hidden="true" />
                              )}
                              {account.name}
                            </div>
                            {!canReceiveLikedTracks(account) ? (
                              <p className="rounded-control border border-dashed border-border-strong px-3 py-2.5 text-xs text-text-3">
                                {t("Authorize {{accountName}} on the Accounts page before it can receive liked tracks.", { accountName: account.name })}
                              </p>
                            ) : (
                              <>
                                <div
                                  role="radiogroup"
                                  aria-label={t("{{accountName}} liked-track destination", { accountName: account.name })}
                                  className={cn('grid gap-2', hasPlaylists(account) && 'sm:grid-cols-2')}
                                >
                                  <RadioCard
                                    name={`liked-route-${account.id}`}
                                    value="native"
                                    checked={route.kind === 'native'}
                                    onChange={() => setLikedRoute(account.id, { kind: 'native' })}
                                    title={t("Use {{accountName}} {{nativeLikedTracksName}}", { accountName: account.name, nativeLikedTracksName: nativeLikedTracksName(account.provider) })}
                                    description={t("Sync directly into this service's built-in liked collection.")}
                                  />
                                  {hasPlaylists(account) && (
                                    <RadioCard
                                      name={`liked-route-${account.id}`}
                                      value="playlist"
                                      checked={route.kind === 'playlist'}
                                      onChange={() => setLikedRoute(account.id, { kind: 'playlist', name: likedPlaylistSuggestion })}
                                      title={t("Create a new playlist on {{accountName}}", { accountName: account.name })}
                                      description={t("Use a regular playlist with a name you can edit.")}
                                    />
                                  )}
                                </div>
                                {!hasPlaylists(account) && (
                                  <p className="text-xs text-text-3">
                                    {t("{{accountName}} has no playlists, so its own collection is the only destination.", { accountName: account.name })}
                                  </p>
                                )}
                                {route.kind === 'playlist' && (
                                  <TextField
                                    label={t("{{accountName}} playlist name", { accountName: account.name })}
                                    value={playlistName}
                                    aria-required="true"
                                    onChange={(event) => setLikedRoute(account.id, { kind: 'playlist', name: event.target.value })}
                                    error={!playlistName.trim() ? t("Enter a playlist name.") : undefined}
                                  />
                                )}
                              </>
                            )}
                          </div>
                        )
                      })}
                    </div>
                  )}
                </section>
              )}
              </>
              )}
            </div>
            )
          )}

          {step === 3 && (
            <>
              <Toggle
                checked={form.enabled}
                onChange={(v) => setField('enabled', v)}
                label={t("Active")}
                description={
                  form.enabled
                    ? t("Runs on its own schedule, and is included in \"Run all enabled\".")
                    : t("Paused, skipped by its schedule and by \"Run all enabled\". You can still sync it manually.")
                }
              />
              <IntervalField
                label={t("Interval")}
                help={t("How often this sync runs automatically.")}
                value={form.interval}
                onChange={(value) => setField('interval', value)}
                error={intervalValid ? undefined : t("Enter a positive whole-number interval.")}
              />
            </>
          )}

          {step === 4 && (
            <>
              <div className="flex flex-col gap-3.5">
                {!form.saved_albums && (
                  <TextField
                    label={t("Release window (days)")}
                    help={t("Leave blank for all tracks. Only add recent releases with a full date. Keep tracks as they age.")}
                    type="number"
                    min={1}
                    value={form.release_days}
                    onChange={(e) => setField('release_days', e.target.value)}
                    error={!releaseDaysValid ? t("Enter a whole number of 1 or more.") : undefined}
                  />
                )}
                <span className="text-[12.5px] font-semibold text-text-2">{t("Safety caps")}</span>
                <div className="grid grid-cols-2 gap-3">
                  <TextField
                    label={t("Max additions / pass")}
                    type="number"
                    min={1}
                    value={form.max_adds}
                    onChange={(e) => setField('max_adds', e.target.value)}
                    error={!maxAddsValid ? t("Enter a whole number of 1 or more.") : undefined}
                  />
                  {form.mirror_removals && (
                    <TextField
                      label={t("Max removals / pass")}
                      type="number"
                      min={1}
                      value={form.max_removals}
                      onChange={(e) => setField('max_removals', e.target.value)}
                      error={!maxRemovalsValid ? t("Enter a whole number of 1 or more.") : undefined}
                    />
                  )}
                </div>
                <div className="flex gap-2.5 rounded-control bg-warning-soft px-3.5 py-2.5">
                  <span className="font-mono text-xs font-semibold text-warning" aria-hidden="true">
                    ~
                  </span>
                  <p className="text-[12px] leading-relaxed text-text-2">
                    <Trans i18nKey={"A pass that would exceed a cap <span1>holds</span1> the excess instead of writing it. You'll see held rows in the feed and can review before anything is lost."} components={{ span1: <span className="font-semibold text-text" /> }} />
                  </p>
                </div>
                {!form.saved_albums && <div className="flex items-center gap-3">
                  <Toggle
                    className="flex-1"
                    checked={form.mirror_removals}
                    onChange={(v) => setField('mirror_removals', v)}
                    label={form.mode === 'merge' ? t("Remove tracks absent from every source") : form.mode === 'nway' ? t("Sync removals") : t("Mirror removals")}
                    description={
                      form.mode === 'merge'
                        ? t("Off: append-only; destination-only tracks are always kept. On: remove a track only after a complete pass confirms it is absent from every source, and only while the sources it came from still offer it.")
                        : form.mode === 'group'
                        ? t("Off (default): removals and mirror-only tracks are kept. On: confirmed removals from either authority, and tracks found only on mirrors, are pruned everywhere, capped per pass. A song an authority no longer offers never counts as a removal.")
                        : form.mode === 'nway'
                          ? t("Off (default): a track removed on one service is kept on the others. On: a removal syncs after two passes confirm it, capped per pass. A song a service no longer offers never counts as a removal.")
                          : t("Off (default): tracks missing from the source are kept on mirrors. On: source removals sync too, capped per pass. A song the source no longer offers is never removed.")
                    }
                  />
                  <Tooltip
                    content={
                      <>
                        {form.mode === 'merge' ? (
                          <>
                            {t("Every source must be read completely before a removal is allowed. Any failed or partial source read disables all removals for that pass.")}
                          </>
                        ) : form.mode === 'group' ? (
                          <>
                            <Trans i18nKey={"A confirmed removal on <span1>either authority</span1>, or a track added only to a mirror, is removed across the group. Mirror edits never become authoritative."} components={{ span1: <span className="font-semibold text-text" /> }} />
                          </>
                        ) : form.mode === 'nway' ? (
                          <>
                            <Trans i18nKey={"A track removed on <span1>any</span1> service is deleted from all the others after confirmation."} components={{ span1: <span className="font-semibold text-text" /> }} />
                          </>
                        ) : (
                          <>{t("A track absent from the source is removed from every selected mirror while the source still offers it.")}</>
                        )}{' '}
                        {t('Removals under the cap apply without review.')}
                      </>
                    }
                  >
                    <button
                      type="button"
                      aria-label={form.mode === 'merge' ? t("About aggregate removals") : t("About mirroring removals")}
                      className="cursor-help rounded-full p-1 text-text-3 transition-colors duration-fast hover:text-warning focus-visible:text-warning"
                    >
                      <LuInfo size={15} />
                    </button>
                  </Tooltip>
                </div>}
                {form.mirror_removals && (
                  <Toggle
                    checked={form.apply_large_removals}
                    onChange={(v) => setField('apply_large_removals', v)}
                    label={t("Apply large removals")}
                    description={t("Off (default): removals beyond the cap are held back for safety. On: they're deleted in capped batches over successive passes until cleared.")}
                  />
                )}
                {supportsMatchOriginals && <div className="flex items-center gap-3">
                  <Toggle
                    className="flex-1"
                    checked={form.match_originals}
                    onChange={(v) => setField('match_originals', v)}
                    label={t("Match the original song when this exact version is missing")}
                    description={t("Off (default): songs with no exact match stay missing. On: fan uploads, slowed or sped-up edits and covers this service doesn't have get the original song by the same artist instead.")}
                  />
                  <Tooltip content={<>{t("Matching is strict: the same title and the same artist, and never a different live, remix, acoustic or cover version. When SongMirror isn't sure, the song stays missing. In group syncs, only mirrors get originals.")}</>}>
                    <button
                      type="button"
                      aria-label={t("About matching original songs")}
                      className="cursor-help rounded-full p-1 text-text-3 transition-colors duration-fast hover:text-warning focus-visible:text-warning"
                    >
                      <LuInfo size={15} />
                    </button>
                  </Tooltip>
                </div>}
              </div>

              {!form.saved_albums && (!soundCloudSource || form.mode === 'merge') && <div className="border-t border-border pt-3.5">
                {form.mode === 'merge' ? (
                  <p className="text-xs leading-relaxed text-text-3">
                    {t("Aggregate jobs write one provider playlist. The separate download mirror currently follows ordinary Spotify-led playlist jobs and is unavailable here.")}
                  </p>
                ) : (
                  <Toggle
                    checked={form.download}
                    onChange={(v) => setField('download', v)}
                    label={t("Download this sync's playlists")}
                    description={t("Uses the folder and format configured in Settings → Download mirror.")}
                  />
                )}
              </div>}

              <div className="flex flex-col gap-2.5 rounded-control border border-border bg-surface-2/40 p-3.5">
                <span className="font-mono text-[10px] font-semibold tracking-[0.1em] text-text-3">{t("REVIEW")}</span>
                <dl className="grid grid-cols-[5rem_1fr] gap-x-3 gap-y-2">
                  {summaryRows.map((row) => (
                    <Fragment key={row.label}>
                      <dt className="pt-px font-mono text-[10px] font-semibold uppercase tracking-wide text-text-3">{row.label}</dt>
                      <dd className="min-w-0 text-[13px] leading-relaxed text-text">{row.value}</dd>
                    </Fragment>
                  ))}
                </dl>
              </div>
            </>
          )}
        </SettingsGroup>

        <div className="flex items-center gap-2">
          {step > 0 && (
            <Button
              type="button"
              variant="secondary"
              icon={<LuArrowLeft className="size-4 rtl:-scale-x-100" aria-hidden="true" />}
              onClick={() => goToStep(step - 1)}
            >
              {t("Back")}
            </Button>
          )}
          {!isLastStep && (
            <Button type="button" onClick={() => goToStep(step + 1)} disabled={!stepValid[step]} className="ms-auto">
              {t("Next")}
              <LuArrowRight className="size-4 rtl:-scale-x-100" aria-hidden="true" />
            </Button>
          )}
        </div>
      </form>
    </Modal>
  )
}
