import { t, useTranslation } from '@/i18n'
import { useState } from 'react'
import { FeatureGuide } from '@/components/onboarding/FeatureGuide'
import { Hero } from '@/components/dashboard/Hero'
import { LiveFeed } from '@/components/dashboard/LiveFeed'
import { NeedsALook } from '@/components/dashboard/NeedsALook'
import { OngoingTransfers } from '@/components/dashboard/OngoingTransfers'
import { SyncControlCard } from '@/components/dashboard/SyncControlCard'
import { ActivityHistory } from '@/components/dashboard/ActivityHistory'
import { SyncsPanel } from '@/components/dashboard/SyncsPanel'
import { YourServices } from '@/components/dashboard/YourServices'
import { WhatsNew } from '@/components/dashboard/WhatsNew'
import { Card } from '@/components/ui/Card'
import { Button } from '@/components/ui/Button'
import { useAccounts } from '@/hooks/useAccounts'
import { useSettings } from '@/hooks/useSettings'
import { useSyncs } from '@/hooks/useSyncs'
import { useSyncStatus } from '@/hooks/useSyncStatus'
import { isListedAccount } from '@/lib/accountCapabilities'

/** The hero's headline stands in for the page's h1 (see Hero.tsx) — a
 * separate "Dashboard" title above it would just repeat what the sentence
 * already says. */
export default function Dashboard() {
  useTranslation()
  const { accounts } = useAccounts()
  const { status, error, refresh } = useSyncStatus()
  const { settings } = useSettings()
  const { syncs, refresh: refreshSyncs } = useSyncs()
  const [showHistory, setShowHistory] = useState(false)
  const listedAccounts = accounts?.filter(isListedAccount) ?? null

  function refreshAll() {
    void refresh()
    void refreshSyncs()
  }

  return (
    <div className="flex flex-col gap-7">
      {error && <p className="rounded-control bg-danger-soft px-3 py-2 text-sm text-danger">{t("Could not load sync status: {{error}}", { error: error })}</p>}

      <div className="flex flex-col gap-5 lg:flex-row lg:items-stretch lg:gap-6">
        <div className="flex min-w-0 flex-1 flex-col items-start gap-3">
          <Hero accounts={listedAccounts} status={status} displayName={settings?.DISPLAY_NAME} />
          <WhatsNew />
        </div>
        <SyncControlCard status={status} statusError={Boolean(error)} onQueued={refreshAll} />
      </div>

      <NeedsALook accounts={listedAccounts} status={status} />

      <FeatureGuide page="dashboard" />

      <SyncsPanel syncs={syncs} status={status} accounts={accounts} onChanged={refreshAll} />

      <OngoingTransfers />

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[1.65fr_1fr] lg:items-start">
        <Card className="flex flex-col gap-3 overflow-hidden p-4 sm:p-5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-[15px] font-extrabold text-text">{showHistory ? t('Activity history') : t('Recent activity')}</h2>
            <Button size="sm" variant="secondary" aria-expanded={showHistory}
              aria-controls="sync-history-panel" onClick={() => setShowHistory((value) => !value)}>
              {showHistory ? t('Live sync activity') : t('Activity history')}
            </Button>
          </div>
          <div hidden={showHistory}><LiveFeed accounts={listedAccounts} syncs={syncs} /></div>
          <div id="sync-history-panel" hidden={!showHistory}>
            {showHistory && <ActivityHistory accounts={listedAccounts} />}
          </div>
        </Card>
        <YourServices accounts={listedAccounts} status={status} />
      </div>
    </div>
  )
}
