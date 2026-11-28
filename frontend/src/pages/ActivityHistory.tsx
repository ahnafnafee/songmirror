import { useCallback, useEffect, useState } from 'react'
import { LuChevronDown, LuDownload } from 'react-icons/lu'
import { NavLink, useMatch } from 'react-router-dom'

import { api, errorMessage } from '@/api'
import { EventFeedList } from '@/components/events/EventFeedList'
import { Button } from '@/components/ui/Button'
import { BUTTON_BASE_CLASSES, BUTTON_SIZE_CLASSES, BUTTON_VARIANT_CLASSES } from '@/components/ui/buttonStyles'
import { useAccounts } from '@/hooks/useAccounts'
import { t, useTranslation } from '@/i18n'
import { isListedAccount } from '@/lib/accountCapabilities'
import { cn } from '@/lib/cn'
import { formatDateTime } from '@/lib/format'
import type { Account, ActiveSyncRun, AuditEntry, HistoryPage, SyncRun } from '@/types'

const STATUS = {
  get finished() { return t('Finished') },
  get issues() { return t('Completed with issues') },
  get failed() { return t('Failed') },
  get paused() { return t('Paused') },
  get stopped() { return t('Stopped') },
} satisfies Record<SyncRun['status'], string>

const RESOURCE = {
  get settings() { return t('Settings') },
  get account() { return t('Account') },
  get sync() { return t('Sync') },
  get playlist() { return t('Playlist') },
  get tracks() { return t('tracks') },
  get link() { return t('Playlist link') },
  get transfer() { return t('Transfers') },
  get backup() { return t('Playlist backups') },
} satisfies Record<AuditEntry['resource'], string>

const ACTION = {
  get added() { return t('Added') },
  get updated() { return t('Updated') },
  get removed() { return t('Removed') },
  get queued() { return t('Queued') },
  get disconnected() { return t('Disconnected') },
} satisfies Record<AuditEntry['action'], string>

const STATUS_COLOUR = {
  finished: 'bg-success-soft text-success',
  issues: 'bg-warning-soft text-warning',
  failed: 'bg-danger-soft text-danger',
  paused: 'bg-warning-soft text-warning',
  stopped: 'bg-inset text-text-2',
  running: 'bg-info-soft text-info',
} satisfies Record<SyncRun['status'] | 'running', string>

const ACTION_COLOUR = {
  added: 'bg-success-soft text-success',
  updated: 'bg-info-soft text-info',
  queued: 'bg-warning-soft text-warning',
  removed: 'bg-danger-soft text-danger',
  disconnected: 'bg-danger-soft text-danger',
} satisfies Record<AuditEntry['action'], string>

function ActivityLabel({ colour, children }: { colour: string; children: string }) {
  return <span className={cn('w-fit rounded-chip px-2 py-0.5 text-xs font-semibold', colour)}>{children}</span>
}

function activityTime(ts: number) {
  return formatDateTime(ts * 1000, { dateStyle: 'medium', timeStyle: 'short' })
}

// Holding a single page in state avoids retaining every page the owner visits.
function useHistoryPage<T>(load: (query: string, signal: AbortSignal) => Promise<T>, refreshMs = 0) {
  const [query, setQuery] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [result, setResult] = useState<{ query: string; data?: T; error?: string }>()

  useEffect(() => {
    const controller = new AbortController()
    let timer: number | undefined

    async function loadPage() {
      try {
        const data = await load(query, controller.signal)
        if (!controller.signal.aborted) setResult({ query, data })
      } catch (error) {
        if (!controller.signal.aborted) {
          setResult((previous) => previous?.query === query && previous.data
            ? previous
            : { query, error: errorMessage(error) })
        }
      } finally {
        if (refreshMs && !query && !controller.signal.aborted) {
          timer = window.setTimeout(loadPage, refreshMs)
        }
      }
    }

    void loadPage()
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [load, query, attempt, refreshMs])

  return {
    query,
    data: result?.query === query ? result.data : undefined,
    error: result?.query === query ? result.error : undefined,
    setQuery,
    retry: () => { setResult(undefined); setAttempt((value) => value + 1) },
  }
}

function PageButtons({ label, query, page, empty, onPage }: {
  label: string; query: string; page: HistoryPage; empty: boolean; onPage: (query: string) => void
}) {
  const canReset = Boolean(query && empty)
  if (!canReset && page.newer === null && page.older === null) return null
  return (
    <nav aria-label={label} className="flex flex-wrap justify-end gap-2">
      <Button size="sm" variant="secondary" disabled={!canReset && page.newer === null}
        onClick={() => onPage(page.newer === null ? '' : `?after=${page.newer}`)}>
        {t('Previous')}
      </Button>
      <Button size="sm" variant="secondary" disabled={page.older === null}
        onClick={() => onPage(`?before=${page.older}`)}>
        {t('Next')}
      </Button>
    </nav>
  )
}

function LoadMessage({ error, retry }: { error?: string; retry: () => void }) {
  if (!error) return <p role="status" className="text-sm text-text-3">{t('Loading…')}</p>
  return (
    <div className="flex flex-wrap items-center gap-2">
      <p role="alert" className="min-w-0 flex-1 text-sm text-danger">{error}</p>
      <Button size="sm" variant="secondary" onClick={retry}>{t('Retry')}</Button>
    </div>
  )
}

function RunLog({ run, accounts }: { run: SyncRun; accounts: Account[] | null }) {
  const [warnings, setWarnings] = useState(run.status === 'issues' || run.status === 'failed')
  const load = useCallback((query: string, signal: AbortSignal) => {
    const params = new URLSearchParams(query)
    if (warnings) params.set('warnings', 'true')
    return api.getSyncRun(run.id, params.size ? `?${params}` : '', signal)
  }, [run.id, warnings])
  const { query, data, error, setQuery, retry } = useHistoryPage(load)
  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap gap-2">
        {[false, true].map((onlyWarnings) => (
          <Button key={String(onlyWarnings)} size="sm" variant={warnings === onlyWarnings ? 'secondary' : 'ghost'}
            aria-pressed={warnings === onlyWarnings}
            onClick={() => { if (warnings !== onlyWarnings) { setQuery(''); retry(); setWarnings(onlyWarnings) } }}>
            {onlyWarnings ? t('Warnings') : t('All events')}
          </Button>
        ))}
      </div>
      {data ? <>
        {data.truncated && <p className="text-xs text-text-2">{t('Only the most recent log entries are shown.')}</p>}
        <EventFeedList key={query} events={data.events} accounts={accounts} ariaLabel={t('Sync history')}
          emptyTitle={warnings ? t('No warnings in this run.') : t('No activity yet')} emptyDescription="" showActionLabels />
        <PageButtons label={t('Sync log')} query={query} page={data} empty={!data.events.length} onPage={setQuery} />
      </> : <LoadMessage error={error} retry={retry} />}
    </div>
  )
}

function CurrentRun({ run, accounts }: { run: ActiveSyncRun; accounts: Account[] | null }) {
  return (
    <section aria-label={t('Live sync activity')} className="flex min-w-0 flex-col gap-2 rounded-card border border-border bg-surface p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="break-words text-sm font-semibold text-text">{run.job}</h2>
          <p className="text-xs text-text-2">{activityTime(run.started_at)}{' · '}{run.execute ? t('Sync') : t('Preview')}</p>
        </div>
        <ActivityLabel colour={STATUS_COLOUR.running}>{t('Running')}</ActivityLabel>
      </div>
      <EventFeedList events={run.events} accounts={accounts} ariaLabel={t('Live sync activity')}
        emptyTitle={t('No activity yet')} emptyDescription="" showActionLabels />
    </section>
  )
}

function RunHistory() {
  const { accounts } = useAccounts()
  const listedAccounts = accounts?.filter(isListedAccount) ?? null
  const [selected, setSelected] = useState<number | null>(null)
  const { query, data, error, setQuery, retry } = useHistoryPage(api.getSyncHistory, 5000)

  useEffect(() => {
    if (query.startsWith('?after=') && data?.newer === null) setQuery('')
  }, [query, data?.newer, setQuery])

  if (!data) return <LoadMessage error={error && t('Could not load sync history: {{error}}', { error })} retry={retry} />
  return (
    <div className="flex min-w-0 flex-col gap-3">
      {data.current && <CurrentRun key={data.current.started_at} run={data.current} accounts={listedAccounts} />}
      {data.runs.length === 0 ? (
        <p className="text-sm text-text-3">
          {query ? t('No activity yet') : t('Completed syncs and previews appear here automatically.')}
        </p>
      ) : (
        <ul className="divide-y divide-border rounded-card border border-border bg-surface">
          {data.runs.map((run) => (
            <li key={run.id} className="min-w-0 p-2 sm:px-3">
              <div className="flex min-w-0 items-center gap-2">
                <button type="button" aria-expanded={run.id === selected}
                  onClick={() => setSelected(run.id === selected ? null : run.id)}
                  className={cn('flex min-w-0 flex-1 flex-wrap items-center gap-2 rounded-control px-2 py-2 text-start hover:bg-inset focus-visible:outline-2 focus-visible:outline-accent',
                    run.id === selected && 'bg-inset')}>
                  <LuChevronDown aria-hidden="true" className={cn('size-4 shrink-0 -rotate-90 text-text-3 transition-transform rtl:rotate-90',
                    run.id === selected && 'rotate-0 rtl:rotate-0')} />
                  <span className="min-w-0 flex-1 basis-32">
                    <span className="block break-words text-sm font-semibold text-text">{run.job}</span>
                    <span className="block text-xs text-text-2">
                      {activityTime(run.started_at)}{' · '}{run.execute ? t('Sync') : t('Preview')}
                    </span>
                  </span>
                  <ActivityLabel colour={STATUS_COLOUR[run.status]}>{STATUS[run.status]}</ActivityLabel>
                </button>
                <a href={api.syncRunDownloadUrl(run.id)} download
                  aria-label={t('Download sync log')} title={t('Download sync log')}
                  className={cn(BUTTON_BASE_CLASSES, BUTTON_SIZE_CLASSES.sm, BUTTON_VARIANT_CLASSES.ghost, 'shrink-0')}>
                  <LuDownload className="size-4" aria-hidden="true" />
                  <span className="hidden sm:inline">{t('Download')}</span>
                </a>
              </div>
              {run.id === selected && (
                <div className="mt-2"><RunLog run={run} accounts={listedAccounts} /></div>
              )}
            </li>
          ))}
        </ul>
      )}
      <PageButtons label={t('Sync history')} query={query} page={data} empty={!data.runs.length}
        onPage={(next) => { setSelected(null); setQuery(next) }} />
    </div>
  )
}

function AuditLog() {
  const { query, data, error, setQuery, retry } = useHistoryPage(api.getAuditLog)
  if (!data) return <LoadMessage error={error} retry={retry} />
  return (
    <div className="flex flex-col gap-2">
      {data.entries.length === 0 ? (
        <p className="text-sm text-text-3">{t('Settings changes, account additions, and other actions appear here.')}</p>
      ) : (
        <ul className="divide-y divide-border rounded-card border border-border bg-surface">
          {data.entries.map((entry) => (
            <li key={entry.id} className="flex flex-wrap justify-between gap-x-4 gap-y-1 px-3 py-2">
              <span className="flex flex-wrap items-center gap-2">
                <span className="text-sm font-semibold text-text">{RESOURCE[entry.resource]}</span>
                <ActivityLabel colour={ACTION_COLOUR[entry.action]}>{ACTION[entry.action]}</ActivityLabel>
              </span>
              <span className="text-xs text-text-2">{activityTime(entry.ts)}</span>
            </li>
          ))}
        </ul>
      )}
      <PageButtons label={t('Audit log')} query={query} page={data} empty={!data.entries.length} onPage={setQuery} />
    </div>
  )
}

export default function ActivityHistory() {
  useTranslation()
  const showAudit = Boolean(useMatch('/activity/audit'))

  return (
    <div className="flex min-w-0 flex-col gap-5">
      <h1 className="text-xl font-bold tracking-tight text-text sm:text-[22px]">{t('Activity')}</h1>
      <nav aria-label={t('Activity')} className="flex flex-wrap gap-5 border-b border-border">
        {[
          { to: '/activity', label: t('Sync history') },
          { to: '/activity/audit', label: t('Audit log') },
        ].map(({ to, label }) => (
          <NavLink
            key={to}
            to={to}
            end
            className={({ isActive }) => cn(
              '-mb-px inline-flex min-h-11 items-center border-b-2 px-1 text-sm font-medium transition-colors',
              isActive ? 'border-accent text-accent' : 'border-transparent text-text-3 hover:border-border-strong hover:text-text',
            )}
          >
            {label}
          </NavLink>
        ))}
      </nav>
      {showAudit ? <AuditLog /> : <RunHistory />}
    </div>
  )
}
