import { t, useTranslation } from '@/i18n'
import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { LuArrowRight } from 'react-icons/lu'

import { api, errorMessage } from '@/api'
import { FeatureGuide } from '@/components/onboarding/FeatureGuide'
import { LanguageSelector } from '@/components/layout/LanguageSelector'
import { AppearanceSettings } from '@/components/settings/AppearanceSettings'
import { OwnerSignInSettings } from '@/components/settings/OwnerSignInSettings'
import { ScheduledPlaylistBackups } from '@/components/settings/ScheduledPlaylistBackups'
import { Button } from '@/components/ui/Button'
import { FolderField } from '@/components/ui/FolderField'
import { SelectField } from '@/components/ui/SelectField'
import { LoadingStatus, Skeleton } from '@/components/ui/Skeleton'
import { Segmented } from '@/components/ui/Segmented'
import { SettingsGroup } from '@/components/ui/SettingsGroup'
import { TextField } from '@/components/ui/TextField'
import { Toggle } from '@/components/ui/Toggle'
import { useFeatureGuides } from '@/hooks/useFeatureGuides'
import { useSettings } from '@/hooks/useSettings'
import { modeLabel, setAppearance, useAppearance } from '@/lib/appearance'
import { cn } from '@/lib/cn'
import { DOWNLOAD_FORMAT_OPTIONS } from '@/lib/constants'
import type { Mode } from '@/lib/themes'
import type { Settings as SettingsMap } from '@/types'

// Settings owns identity, local display preference, and the *global*
// download mirror location — direction, providers, scheduling, playlists,
// and caps all live on the Sync tab (per sync job). Kept as its own small
// default map (rather than the full backend contract) so saving here only
// ever touches these keys — the settings store merges by key, so this can't
// clobber a sync job's own fields (those live under /api/syncs, not here).
const DEFAULTS: SettingsMap = {
  DISPLAY_NAME: '',
  DOWNLOAD_DIR: '',
  LOCAL_MIRROR_FORMAT: '',
  ACTIVITY_HISTORY_DAYS: '7',
  create_playlist_default_source: 'file',
}

function sameSettings(left: SettingsMap, right: SettingsMap): boolean {
  const keys = new Set([...Object.keys(left), ...Object.keys(right)])
  return [...keys].every((key) => left[key] === right[key])
}

function settingsForm(settings: SettingsMap): SettingsMap {
  return Object.fromEntries(Object.entries(DEFAULTS).map(([key, fallback]) => [key, settings[key] ?? fallback]))
}

export default function Settings() {
  useTranslation()
  const [guidesVisible, setGuidesVisible] = useFeatureGuides()
  const [params] = useSearchParams()
  const { appearance } = useAppearance()
  const section = ['appearance', 'backups', 'downloads'].includes(params.get('section') ?? '') ? params.get('section')! : 'general'
  const { settings, loading, error, refresh } = useSettings()
  const initialServerForm = settings ? settingsForm(settings) : null
  const [form, setForm] = useState<SettingsMap | null>(() => initialServerForm)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [justSaved, setJustSaved] = useState(false)
  const previousServerForm = useRef<SettingsMap | null>(initialServerForm)

  useEffect(() => {
    if (!settings) return
    const nextServerForm = settingsForm(settings)
    const previous = previousServerForm.current
    previousServerForm.current = nextServerForm

    setForm((currentForm) => {
      // Hydrate an empty form, and keep an untouched form in step with a
      // background refresh. Once the user has edited anything, their local
      // draft wins until they explicitly save or discard it.
      if (!currentForm || !previous || sameSettings(currentForm, previous)) return nextServerForm
      return currentForm
    })
  }, [settings])

  function setField(key: string, value: string) {
    setForm((prev) => (prev ? { ...prev, [key]: value } : prev))
    setJustSaved(false)
  }

  function discard() {
    if (settings) setForm((current) => current && {
      ...current, ...Object.fromEntries(sectionKeys.map((key) => [key, settingsForm(settings)[key]])),
    })
    setSaveError(null)
  }

  const sectionKeys =
    section === 'downloads'
      ? ['DOWNLOAD_DIR', 'LOCAL_MIRROR_FORMAT']
      : ['DISPLAY_NAME', 'create_playlist_default_source', 'ACTIVITY_HISTORY_DAYS']
  const dirty = Boolean(form && settings && sectionKeys.some((key) => form[key] !== settingsForm(settings)[key]))

  async function save() {
    if (!form || !settings) return
    setSaving(true)
    setSaveError(null)
    try {
      const baseline = settingsForm(settings)
      const dirtyKeys = sectionKeys.filter((key) => form[key] !== baseline[key])
      await api.saveSettings(Object.fromEntries(dirtyKeys.map((key) => [key, form[key]])))
      const saved = settingsForm(await api.getSettings())
      setForm((current) => current && {
        ...current,
        ...Object.fromEntries(dirtyKeys.filter((key) => current[key] === form[key]).map((key) => [key, saved[key]])),
      })
      setJustSaved(true)
      await refresh()
    } catch (err) {
      setSaveError(errorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-xl font-bold tracking-tight text-text sm:text-[22px]">{t("Settings")}</h1>
        <p className="mt-1 text-sm text-text-3">
          {t("Profile, appearance, downloads, and persistent playlist archives. Provider credentials live on the Accounts page.")}
        </p>
        <Link
          to="/sync"
          className="mt-1.5 inline-flex items-center gap-1 text-[13px] font-semibold text-accent hover:text-accent-hover"
        >
          {t("Manage your syncs on the Sync tab")}
          <LuArrowRight className="size-3.5 rtl:-scale-x-100" aria-hidden="true" />
        </Link>
      </div>

      {error && <p className="rounded-control bg-danger-soft px-3 py-2 text-sm text-danger">{t("Could not load settings: {{error}}", { error: error })}</p>}

      <nav aria-label={t("Settings sections")} className="flex flex-wrap gap-1 rounded-card border border-border bg-surface p-1.5">
        {[['general', t('General')], ['appearance', t('Appearance')], ['backups', t('Playlist backups')], ['downloads', t('Downloads & Jellyfin')]].map(([key, title]) => (
          <Link key={key} to={key === 'general' ? "/settings" : `/settings?section=${key}`}
            aria-current={section === key ? "page" : undefined}
            className={cn('flex min-h-11 items-center rounded-control px-4 text-sm font-semibold',
              section === key ? 'bg-accent-soft text-accent' : 'text-text-3 hover:bg-surface-2 hover:text-text')}>
            {title}
          </Link>
        ))}
      </nav>

      {section !== 'appearance' && <FeatureGuide page={section === 'backups' ? 'backups' : section === 'downloads' ? 'downloads' : 'settings'} />}

      {section === 'general' && (
      <SettingsGroup data-tour="settings-appearance" label={t("APPEARANCE")}>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <span className="text-sm font-medium text-text">{t('Color mode')}</span>
          <Segmented
            ariaLabel={t('Color mode')}
            value={appearance.mode}
            onChange={(mode) => setAppearance((current) => ({ ...current, mode: mode as Mode }))}
            options={(['light', 'dark', 'system'] as Mode[]).map((mode) => ({ value: mode, label: modeLabel(mode) }))}
          />
        </div>
        <Link
          to="/settings?section=appearance"
          className="inline-flex w-fit items-center gap-1 text-[13px] font-semibold text-accent hover:text-accent-hover"
        >
          {t('Themes, accent color and font')}
          <LuArrowRight className="size-3.5 rtl:-scale-x-100" aria-hidden="true" />
        </Link>
        <LanguageSelector />
        <Toggle
          checked={guidesVisible}
          onChange={setGuidesVisible}
          label={t('Show feature guides')}
          description={t('Show quick guides and tour buttons on all feature pages.')}
        />
        <p className="text-xs leading-relaxed text-text-3">
          {t("Applies instantly and is remembered on this device, separate from your account settings.")}
        </p>
      </SettingsGroup>
      )}

      {section === 'general' && <OwnerSignInSettings />}

      {section === 'appearance' && <AppearanceSettings />}

      {section === 'backups' && (
      <SettingsGroup label={t("PLAYLIST ARCHIVE")}>
        <ScheduledPlaylistBackups />
      </SettingsGroup>
      )}

      {section !== 'backups' && section !== 'appearance' && (loading && !form ? (
        <LoadingStatus label={t("Loading settings…")}>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Skeleton className="h-32 w-full rounded-card" />
            <Skeleton className="h-40 w-full rounded-card" />
          </div>
        </LoadingStatus>
      ) : form ? (
        <form
          className="flex flex-col gap-4"
          onSubmit={(e) => {
            e.preventDefault()
            void save()
          }}
        >
          <div className="grid grid-cols-1 items-start gap-4">
            {section === 'general' && (
            <>
            <SettingsGroup data-tour="settings-profile" label={t("PROFILE")}>
              <TextField
                label={t("Display name")}
                help={t("Optional, used only for the dashboard's greeting.")}
                placeholder={t("e.g. Maya")}
                value={form.DISPLAY_NAME ?? ''}
                onChange={(e) => setField('DISPLAY_NAME', e.target.value)}
              />
            </SettingsGroup>
            <SettingsGroup label={t("CREATE PLAYLIST")}>
              <SelectField
                label={t("Default source")}
                help={t("Choose which input method is selected by default when creating a playlist")}
                value={form.create_playlist_default_source || 'file'}
                onChange={(e) => setField('create_playlist_default_source', e.target.value)}
                options={[
                  { value: 'file', label: t('File') },
                  { value: 'text', label: t('Text') },
                  { value: 'url', label: t('URL') },
                ]}
              />
            </SettingsGroup>
            <SettingsGroup label={t('Activity history')}>
              <TextField
                type="number"
                min={1}
                step={1}
                required
                label={t('Activity retention (days)')}
                value={form.ACTIVITY_HISTORY_DAYS}
                onChange={(e) => setField('ACTIVITY_HISTORY_DAYS', e.target.value)}
              />
            </SettingsGroup>
            </>
            )}

            {section === 'downloads' && (
            <SettingsGroup label={t("DOWNLOAD MIRROR")}>
              <p className="text-xs leading-relaxed text-text-3">
                {t("Optional: where offline audio copies land for any sync that opts in (\"Download this sync's playlists\", on the Sync tab).")}
              </p>
              <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
                <div data-tour="download-folder"><FolderField
                  label={t("Download folder")}
                  help={t("Use a folder your Jellyfin music library can access. Enter an empty path to disable downloads.")}
                  value={form.DOWNLOAD_DIR ?? ''}
                  onChange={(value) => setField('DOWNLOAD_DIR', value)}
                /></div>
                <div data-tour="download-format"><SelectField
                  label={t("Audio format")}
                  help={t("Only used when a download folder is set above.")}
                  options={DOWNLOAD_FORMAT_OPTIONS}
                  value={form.LOCAL_MIRROR_FORMAT ?? ''}
                  onChange={(e) => setField('LOCAL_MIRROR_FORMAT', e.target.value)}
                /></div>
              </div>
              <p className="text-xs text-text-3">{t("Downloads follow each sync's schedule. Choose its frequency on the Sync tab.")}</p>
            </SettingsGroup>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-3 rounded-card border border-border bg-surface p-3.5 sm:p-4">
            <span
              className={cn('size-2 shrink-0 rounded-full', dirty ? 'bg-warning' : 'bg-success')}
              aria-hidden="true"
            />
            <span className="text-[13px] text-text-2">{dirty ? t("Unsaved changes") : justSaved ? t("Saved") : t("Up to date")}</span>
            {saveError && <span className="text-xs text-danger">{saveError}</span>}
            <div className="ms-auto flex gap-2">
              {dirty && (
                <Button type="button" variant="secondary" size="sm" onClick={discard} disabled={saving}>
                  {t("Discard")}
                </Button>
              )}
              <Button data-tour="settings-save" type="submit" size="sm" loading={saving} disabled={!dirty}>
                {t("Save changes")}
              </Button>
            </div>
          </div>
        </form>
      ) : null)}
    </div>
  )
}
