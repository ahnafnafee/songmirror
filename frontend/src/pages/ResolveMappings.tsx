import { formatNumber } from '@/lib/format'
import { t, useTranslation } from '@/i18n'
import { useEffect, useState } from 'react'

import { api, errorMessage } from '@/api'
import { FeatureGuide } from '@/components/onboarding/FeatureGuide'
import { MappingRow } from '@/components/mappings/MappingRow'
import { Button } from '@/components/ui/Button'
import { Card } from '@/components/ui/Card'
import { ConfirmDialog } from '@/components/ui/ConfirmDialog'
import { EmptyState } from '@/components/ui/EmptyState'
import { Segmented } from '@/components/ui/Segmented'
import { ServiceLogo } from '@/components/ui/ServiceLogo'
import { LoadingStatus, Skeleton } from '@/components/ui/Skeleton'
import { TextField } from '@/components/ui/TextField'
import {
  useDebounced, useResolveCachePage, useResolveCacheProviders,
} from '@/hooks/useResolveCache'
import { cn } from '@/lib/cn'
import { serviceLogoId, tagText } from '@/lib/constants'
import { hasKnownEditions } from '@/lib/quality'
import type { ResolveCacheKind, ResolveCacheProvider } from '@/types'

const PAGE_SIZE = 25

export default function ResolveMappings() {
  useTranslation()
  const { providers, error: providersError, refresh: refreshProviders } = useResolveCacheProviders()
  const [provider, setProvider] = useState('')
  const [search, setSearch] = useState('')
  const [kind, setKind] = useState<ResolveCacheKind>('all')
  const [offset, setOffset] = useState(0)
  const [clearing, setClearing] = useState(false)
  const [clearError, setClearError] = useState<string | null>(null)
  const [confirmingClear, setConfirmingClear] = useState(false)

  const query = useDebounced(search)
  const { entries, total, loading, error, reload } = useResolveCachePage({
    provider, query, kind, offset, limit: PAGE_SIZE,
  })

  // Land on the first provider that has anything cached.
  useEffect(() => {
    if (!provider && providers?.length) setProvider(providers[0].id)
  }, [providers, provider])

  // Any change to what is being listed invalidates the page number.
  useEffect(() => {
    setOffset(0)
  }, [provider, query, kind])

  const current = providers?.find((p) => p.id === provider)
  const showEditions = hasKnownEditions(current?.quality)
  const kindOptions = [
    { value: 'all', label: t("All") },
    { value: 'manual', label: t("Set by hand") },
    { value: 'original', label: t("Original song") },
    ...(showEditions ? [{ value: 'cd', label: t("CD quality") }] : []),
    { value: 'unmatched', label: t("No match") },
  ]

  // The CD filter only exists for accounts with known editions.
  useEffect(() => {
    if (kind === 'cd' && current && !showEditions) setKind('all')
  }, [kind, current, showEditions])

  function afterWrite() {
    reload()
    void refreshProviders()
  }

  async function clearUnmatched() {
    setClearing(true)
    setClearError(null)
    try {
      await api.clearResolveCacheUnmatched(provider)
      setConfirmingClear(false)
      afterWrite()
    } catch (err) {
      setClearError(errorMessage(err))
    } finally {
      setClearing(false)
    }
  }

  return (
    <div className="flex flex-col gap-8">
      <div>
        <h1 className="text-xl font-bold tracking-tight text-text sm:text-[22px]">{t("Mappings")}</h1>
        <p className="mt-1 max-w-2xl text-sm text-text-3">
          {t("Review how SongMirror pairs tracks with each service. Use this page when a track is missing or linked to the wrong result.")}
        </p>
      </div>

      <FeatureGuide page="mappings" />

      {providersError && (
        <p className="rounded-control bg-danger-soft px-3 py-2 text-sm text-danger">
          {t("Could not load mappings: {{providersError}}", { providersError: providersError })}
        </p>
      )}

      {!providers ? (
        <LoadingStatus label={t("Loading mappings…")}>
          <Skeleton className="h-40 w-full" />
        </LoadingStatus>
      ) : providers.length === 0 ? (
        <div data-tour="mapping-empty"><EmptyState
          title={t("Nothing cached yet")}
          description={t("Mappings appear here once a sync or a transfer has looked up tracks on a service.")}
        /></div>
      ) : (
        <>
          <div className="flex flex-col gap-3">
            <div className="flex flex-wrap gap-2">
              {providers.map((row) => (
                <ProviderTab
                  key={row.id}
                  row={row}
                  active={row.id === provider}
                  onSelect={() => setProvider(row.id)}
                />
              ))}
            </div>
            {/* The edition mix for the selected account. Rows with no quality
                metadata are counted apart: unknown is not the same as CD. */}
            {current?.quality && showEditions && (
              <p className="text-xs text-text-3">
                {t("{{hires, number}} hi-res · {{cd, number}} CD · {{unknown, number}} unknown", {
                  hires: current.quality.hires,
                  cd: current.quality.cd,
                  unknown: current.quality.unknown,
                })}
              </p>
            )}
          </div>

          <Card className="flex flex-col overflow-hidden">
            <div data-tour="mapping-filters" className="flex flex-wrap items-end gap-3 p-4 sm:p-6">
              <div className="min-w-[220px] flex-1">
                <TextField
                  label={t("Search")}
                  placeholder={t("Title, artist, or resolved id…")}
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                />
              </div>
              <div className="flex flex-col gap-1.5">
                <span className="text-[12.5px] font-semibold text-text-2">{t("Show")}</span>
                <Segmented
                  ariaLabel={t("Which mappings to show")}
                  options={kindOptions}
                  value={kind}
                  onChange={(v) => setKind(v as ResolveCacheKind)}
                />
              </div>
              {current && current.unmatched > 0 && (
                <Button variant="danger-ghost" onClick={() => setConfirmingClear(true)}>
                  {t("Clear {{count, number}} no-match entry", { count: current.unmatched, defaultValue_one: "Clear {{count, number}} no-match entry", defaultValue_other: "Clear {{count, number}} no-match entries" })}
                </Button>
              )}
            </div>

            {clearError && <p className="px-4 pb-3 text-sm text-danger sm:px-6">{clearError}</p>}
            {error && <p className="px-4 pb-3 text-sm text-danger sm:px-6">{error}</p>}

            {loading && entries.length === 0 ? (
              <div className="border-t border-border p-4 sm:p-6">
                <LoadingStatus label={t("Loading mappings…")}>
                  <Skeleton className="h-24 w-full" />
                </LoadingStatus>
              </div>
            ) : entries.length === 0 ? (
              <div className="border-t border-border p-4 sm:p-6">
                <EmptyState
                  title={t("No mappings match")}
                  description={search ? t("Try a different search, or switch the filter.") : t("Nothing cached under this filter.")}
                />
              </div>
            ) : (
              <ul className="flex flex-col divide-y divide-border border-t border-border">
                {entries.map((entry) => (
                  <MappingRow
                    key={entry.key}
                    provider={provider}
                    entry={entry}
                    onChanged={afterWrite}
                  />
                ))}
              </ul>
            )}

            {total > PAGE_SIZE && (
              <div className="flex items-center justify-between gap-3 border-t border-border px-4 py-3 sm:px-6">
                <span className="font-mono text-xs text-text-3">
                  {t("{{offset, number}}-{{value, number}} of {{total, number}}", { offset: offset + 1, value: Math.min(offset + PAGE_SIZE, total), total: total })}
                </span>
                <div className="flex gap-1.5">
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={offset === 0}
                    onClick={() => setOffset((n) => Math.max(0, n - PAGE_SIZE))}
                  >
                    {t("Previous")}
                  </Button>
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={offset + PAGE_SIZE >= total}
                    onClick={() => setOffset((n) => n + PAGE_SIZE)}
                  >
                    {t("Next")}
                  </Button>
                </div>
              </div>
            )}
          </Card>
        </>
      )}

      <ConfirmDialog
        open={confirmingClear}
        title={t("Clear every no-match entry?")}
        description={
          t('Clear stored no-match results on {{provider}}.', {
            count: current?.unmatched ?? 0,
            provider: current?.name ?? '',
            defaultValue_one: 'This forgets {{count, number}} "searched, found nothing" result on {{provider}}. The next sync or transfer will search for that track again, which takes longer and can hit the service’s rate limits. Matches you have already made are kept.',
            defaultValue_other: 'This forgets {{count, number}} "searched, found nothing" results on {{provider}}. The next sync or transfer will search for those tracks again, which takes longer and can hit the service’s rate limits. Matches you have already made are kept.',
          })
        }
        confirmLabel={t("Clear entries")}
        loading={clearing}
        onConfirm={() => void clearUnmatched()}
        onCancel={() => setConfirmingClear(false)}
      />
    </div>
  )
}

function ProviderTab({ row, active, onSelect }: { row: ResolveCacheProvider; active: boolean; onSelect: () => void }) {
  useTranslation()
  const provider = row.provider ?? row.id
  const logoId = serviceLogoId(provider)
  return (
    <button
      data-tour="mapping-providers"
      type="button"
      onClick={onSelect}
      aria-pressed={active}
      className={cn(
        // Selected reads as the app's active-nav language (accent fill + rule),
        // not a one-step-darker surface, which is invisible on a dark theme.
        'inline-flex items-center gap-2 rounded-card border px-3 py-2 text-start transition-colors duration-fast',
        active
          ? 'border-accent bg-accent-soft text-text shadow-[inset_0_-2px_0_var(--color-accent)]'
          : 'border-border bg-surface text-text-3 hover:bg-surface-2 hover:text-text-2',
      )}
    >
      {logoId && <ServiceLogo service={logoId} className={`size-4 ${tagText(provider)}`} />}
      <span className={cn('text-sm', active ? 'font-bold' : 'font-semibold')}>{row.name}</span>
      <span className={cn('font-mono text-xs', active ? 'text-accent' : 'text-text-3')}>{formatNumber(row.total)}</span>
    </button>
  )
}
