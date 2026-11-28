import { useCallback, useEffect, useState } from 'react'
import { LuDownload } from 'react-icons/lu'

import { api, errorMessage } from '@/api'
import { EventFeedList } from '@/components/events/EventFeedList'
import { Button } from '@/components/ui/Button'
import { BUTTON_BASE_CLASSES, BUTTON_SIZE_CLASSES, BUTTON_VARIANT_CLASSES } from '@/components/ui/buttonStyles'
import { t, useTranslation } from '@/i18n'
import { cn } from '@/lib/cn'
import { formatDateTime } from '@/lib/format'
import type { Account, AuditEntry, HistoryPage, SyncRun } from '@/types'

const STATUS = {
  get finished() { return t('Finished') },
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

function activityTime(ts: number) {
  return formatDateTime(ts * 1000, { dateStyle: 'medium', timeStyle: 'short' })
}

// Holding a single page in state avoids retaining every page the owner visits.
function useHistoryPage<T>(load: (query: string, signal: AbortSignal) => Promise<T>) {
  const [query, setQuery] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [result, setResult] = useState<{ query: string; data?: T; error?: string }>()

  useEffect(() => {
    const controller = new AbortController()
    load(query, controller.signal).then(
      (data) => { if (!controller.signal.aborted) setResult({ query, data }) },
      (error) => { if (!controller.signal.aborted) setResult({ query, error: errorMessage(error) }) },
    )
    return () => controller.abort()
  }, [load, query, attempt])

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

function RunLog({ id, accounts }: { id: number; accounts: Account[] | null }) {
  const load = useCallback((query: string, signal: AbortSignal) => api.getSyncRun(id, query, signal), [id])
  const { query, data, error, setQuery, retry } = useHistoryPage(load)
  if (!data) return <LoadMessage error={error} retry={retry} />
  return (
    <div className="flex flex-col gap-2">
      {data.truncated && <p className="text-xs text-text-2">{t('Only the most recent log entries are shown.')}</p>}
      <EventFeedList key={query} events={data.events} accounts={accounts} ariaLabel={t('Sync history')}
        emptyTitle={t('No activity yet')} emptyDescription="" />
      <PageButtons label={t('Activity')} query={query} page={data} empty={!data.events.length} onPage={setQuery} />
    </div>
  )
}

function RunHistory({ accounts }: { accounts: Account[] | null }) {
  const [selected, setSelected] = useState<number | null>(null)
  const { query, data, error, setQuery, retry } = useHistoryPage(api.getSyncHistory)
  if (!data) return <LoadMessage error={error && t('Could not load sync history: {{error}}', { error })} retry={retry} />
  return (
    <div className="flex min-w-0 flex-col gap-3">
      {data.runs.length === 0 ? <p className="text-sm text-text-3">{t('No activity yet')}</p> : (
        <ul className="thin-scrollbar max-h-72 divide-y divide-border overflow-y-auto rounded-card border border-border">
          {data.runs.map((run) => (
            <li key={run.id} className="flex min-w-0 items-center gap-2 px-2 py-1.5">
              <button type="button" aria-pressed={run.id === selected}
                onClick={() => setSelected(run.id === selected ? null : run.id)}
                className={cn('min-w-0 flex-1 rounded-control px-2 py-1.5 text-start hover:bg-inset focus-visible:outline-2 focus-visible:outline-accent',
                  run.id === selected && 'bg-inset')}>
                <span className="block break-words text-sm font-semibold text-text">{run.job}</span>
                <span className="block text-xs text-text-2">
                  {activityTime(run.started_at)}{' · '}{run.execute ? t('Sync') : t('Preview')}{' · '}{STATUS[run.status]}
                </span>
              </button>
              <a href={api.syncRunDownloadUrl(run.id)} download
                aria-label={t('Download sync log')} title={t('Download sync log')}
                className={cn(BUTTON_BASE_CLASSES, BUTTON_SIZE_CLASSES.sm, BUTTON_VARIANT_CLASSES.ghost, 'shrink-0')}>
                <LuDownload className="size-4" aria-hidden="true" />
                <span className="hidden sm:inline">{t('Download')}</span>
              </a>
            </li>
          ))}
        </ul>
      )}
      <PageButtons label={t('Sync history')} query={query} page={data} empty={!data.runs.length}
        onPage={(next) => { setSelected(null); setQuery(next) }} />
      {selected !== null && <RunLog key={selected} id={selected} accounts={accounts} />}
    </div>
  )
}

function AuditLog() {
  const { query, data, error, setQuery, retry } = useHistoryPage(api.getAuditLog)
  if (!data) return <LoadMessage error={error} retry={retry} />
  return (
    <div className="flex flex-col gap-2">
      {data.entries.length === 0 ? <p className="text-sm text-text-3">{t('No activity yet')}</p> : (
        <ul className="thin-scrollbar max-h-80 divide-y divide-border overflow-y-auto rounded-card border border-border">
          {data.entries.map((entry) => (
            <li key={entry.id} className="flex flex-wrap justify-between gap-x-4 gap-y-1 px-3 py-2">
              <span className="text-sm font-semibold text-text">{RESOURCE[entry.resource]}{' · '}{ACTION[entry.action]}</span>
              <span className="text-xs text-text-2">{activityTime(entry.ts)}</span>
            </li>
          ))}
        </ul>
      )}
      <PageButtons label={t('Audit log')} query={query} page={data} empty={!data.entries.length} onPage={setQuery} />
    </div>
  )
}

export function ActivityHistory({ accounts }: { accounts: Account[] | null }) {
  useTranslation()
  const [audit, setAudit] = useState(false)
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant={audit ? 'ghost' : 'secondary'} aria-pressed={!audit} onClick={() => setAudit(false)}>
          {t('Sync history')}
        </Button>
        <Button size="sm" variant={audit ? 'secondary' : 'ghost'} aria-pressed={audit} onClick={() => setAudit(true)}>
          {t('Audit log')}
        </Button>
      </div>
      {audit ? <AuditLog /> : <RunHistory accounts={accounts} />}
    </div>
  )
}
