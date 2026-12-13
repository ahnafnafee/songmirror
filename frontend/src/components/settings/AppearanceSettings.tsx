import { useRef, useState } from 'react'
import type { CSSProperties, KeyboardEvent, ReactNode } from 'react'
import { LuCheck, LuCopy, LuDownload, LuPencil, LuRotateCcw, LuTrash2, LuUpload } from 'react-icons/lu'

import { FontSettingsPanel } from '@/components/settings/FontPicker'
import { Button } from '@/components/ui/Button'
import { ConfirmDialog } from '@/components/ui/ConfirmDialog'
import { Segmented } from '@/components/ui/Segmented'
import { SettingsGroup } from '@/components/ui/SettingsGroup'
import { TextField } from '@/components/ui/TextField'
import { Toggle } from '@/components/ui/Toggle'
import { t, useTranslation } from '@/i18n'
import { computeVariant, findTheme, modeLabel, setAppearance, themePalette, useAppearance } from '@/lib/appearance'
import { cn } from '@/lib/cn'
import {
  ACCENT_PRESETS, ACCESSIBILITY_THEME_IDS, BUILT_IN_THEMES, DEFAULT_THEME_ID, MAX_CUSTOM_THEMES, MAX_THEME_JSON, THEME_KEYS,
  newCustomId, normalizeColor, normalizeName, parseThemeJson, themeToJson, themeVariants,
} from '@/lib/themes'
import type { Appearance, ContrastNote, Mode, Radius, Theme, ThemeImportError, ThemeKey, Variant } from '@/lib/themes'

function themeName(state: Appearance, id: string): string {
  if (id === DEFAULT_THEME_ID) return t('Putty')
  if (id === 'slate') return t('Slate')
  if (id === 'fern') return t('Fern')
  if (id === 'ink') return t('Ink')
  if (id === 'high-contrast') return t('High contrast')
  if (id === 'colorblind') return t('Colorblind friendly')
  if (id === 'tritanopia') return t('Tritanopia friendly')
  if (id === 'dimmed') return t('Dimmed')
  return state.customThemes.find((theme) => theme.id === id)?.name ?? id
}

function themeDescription(id: string): string | null {
  return ({
    'high-contrast': t('Maximum contrast and stronger borders'),
    colorblind: t('Protanopia and deuteranopia: blue and orange instead of green and red'),
    tritanopia: t('Tritanopia: red and blue instead of blue and yellow'),
    dimmed: t('A softer, lower-glare dark'),
  } as Record<string, string>)[id] ?? null
}

function presetName(id: string): string {
  return ({ blue: t('Blue'), teal: t('Teal'), green: t('Green'), rose: t('Rose'), graphite: t('Graphite') } as Record<string, string>)[id] ?? id
}

function keyLabel(key: ThemeKey): string {
  return { bg: t('Background'), surface: t('Surface'), text: t('Text'), border: t('Border'), accent: t('Accent') }[key]
}

function importError(error: ThemeImportError): string {
  if (error === 'too-large') return t('That file is too large to be a theme.')
  if (error === 'invalid-name') return t('The theme needs a name of 1 to 40 characters.')
  if (error === 'invalid-colors') return t('Every color must be a hex, rgb() or oklch() value.')
  return t('That file is not a SongMirror theme.')
}

/** Arrow-key selection for a custom radiogroup (one tab stop, RTL aware). */
function radioKeys(event: KeyboardEvent<HTMLElement>, count: number, index: number, select: (index: number) => void) {
  const rtl = getComputedStyle(event.currentTarget).direction === 'rtl'
  const step = { ArrowRight: rtl ? -1 : 1, ArrowLeft: rtl ? 1 : -1, ArrowDown: 1, ArrowUp: -1 }[event.key]
  if (!step) return
  event.preventDefault()
  const next = (Math.max(index, 0) + step + count) % count
  select(next)
  event.currentTarget.querySelectorAll<HTMLElement>('[role="radio"]')[next]?.focus()
}

function NoteList({ notes, empty }: { notes: { variant: Variant; note: ContrastNote }[]; empty?: ReactNode }) {
  return (
    <div aria-live="polite" className="flex flex-col gap-1.5">
      {notes.length ? notes.map(({ variant, note }) => (
        <p key={variant + note.key} className="flex items-center gap-2 rounded-control bg-warning-soft px-3 py-2 text-xs text-text-2">
          <span className="swatch size-3.5 shrink-0 rounded-chip border border-border-strong" style={{ background: note.to }} aria-hidden="true" />
          {t('{{mode}}: {{color}} was adjusted to {{adjusted}} so text stays readable.', {
            color: note.from, adjusted: note.to, mode: modeLabel(variant),
          })}
        </p>
      )) : empty}
    </div>
  )
}

/** A miniature of the app in one theme variant, painted with that variant's
 * own tokens so it stays accurate whatever the page is currently showing. */
function ThemePreview({ vars, className, children }: { vars: Record<string, string>; className?: string; children?: ReactNode }) {
  return (
    <div style={vars as CSSProperties} className={cn('swatch overflow-hidden rounded-control border border-border bg-bg text-text', className)}>
      {children ?? (
        <div className="flex h-full gap-1.5 p-2" aria-hidden="true">
          <div className="w-1/4 rounded-chip bg-surface-2" />
          <div className="flex flex-1 flex-col gap-1 rounded-chip border border-border bg-surface p-1.5">
            <div className="h-1.5 w-3/4 rounded-full bg-text" />
            <div className="h-1.5 w-1/2 rounded-full bg-text-3" />
            <div className="mt-auto h-2.5 w-1/3 rounded-full bg-accent" />
          </div>
        </div>
      )}
    </div>
  )
}

function swatchVars(state: Appearance, theme: Theme | null, variant: Variant): Record<string, string> {
  const vars = computeVariant({ ...state, accent: null }, variant, theme ?? undefined).vars
  if (theme) return vars
  // The default theme sets no overrides; spell out its key tokens so the swatch
  // shows them even while another theme is active on the page.
  const palette = themePalette(null, variant)
  return { ...Object.fromEntries(THEME_KEYS.map((key) => [`--color-${key}`, palette[key]])), '--color-surface-2': palette.surface, '--color-text-3': palette.text }
}

export function AppearanceSettings() {
  useTranslation()
  const { appearance, variant, contrast } = useAppearance()
  const [editingId, setEditingId] = useState<string | null>(null)
  const [deleting, setDeleting] = useState<Theme | null>(null)
  const [message, setMessage] = useState<{ tone: 'error' | 'ok'; text: string } | null>(null)
  const fileInput = useRef<HTMLInputElement>(null)

  const accessible = (id: string) => ACCESSIBILITY_THEME_IDS.includes(id)
  const groups: { key: string; label: string; items: { id: string; theme: Theme | null }[] }[] = [
    {
      key: 'themes',
      label: t('Themes'),
      items: [
        { id: DEFAULT_THEME_ID, theme: null },
        ...BUILT_IN_THEMES.filter((theme) => !accessible(theme.id)).map((theme) => ({ id: theme.id, theme })),
        ...appearance.customThemes.map((theme) => ({ id: theme.id, theme })),
      ],
    },
    { key: 'accessibility', label: t('Accessibility'), items: BUILT_IN_THEMES.filter((theme) => accessible(theme.id)).map((theme) => ({ id: theme.id, theme })) },
  ]
  // Arrow keys move through both groups in reading order.
  const ordered = groups.flatMap((group) => group.items)
  const selectedIndex = ordered.findIndex((item) => item.id === appearance.themeId)
  const selectedCustom = appearance.customThemes.find((theme) => theme.id === appearance.themeId) ?? null
  const editing = appearance.customThemes.find((theme) => theme.id === editingId) ?? null
  const full = appearance.customThemes.length >= MAX_CUSTOM_THEMES

  function selectTheme(id: string) {
    setAppearance((current) => ({ ...current, themeId: id }))
    if (id !== editingId) setEditingId(null)
  }

  function addTheme(theme: Omit<Theme, 'id'>, edit: boolean) {
    const id = newCustomId()
    setAppearance((current) => ({ ...current, themeId: id, customThemes: [...current.customThemes, { ...theme, id }] }))
    setEditingId(edit ? id : null)
  }

  function duplicate() {
    const source = findTheme(appearance, appearance.themeId)
    const name = normalizeName(t('{{name}} copy', { name: themeName(appearance, appearance.themeId) })) ?? t('Custom theme')
    const { id: _id, name: _name, ...rest } = source ?? { id: '', name: '', radius: 'default' as const }
    addTheme({
      ...rest,
      name,
      light: { ...themePalette(source, 'light') },
      dark: { ...themePalette(source, 'dark') },
    }, true)
    setMessage(null)
  }

  function updateTheme(id: string, patch: Partial<Theme>) {
    setAppearance((current) => ({
      ...current,
      customThemes: current.customThemes.map((theme) => (theme.id === id ? { ...theme, ...patch } : theme)),
    }))
  }

  function exportTheme(theme: Theme) {
    const url = URL.createObjectURL(new Blob([themeToJson(theme)], { type: 'application/json' }))
    const link = document.createElement('a')
    link.href = url
    link.download = `songmirror-theme-${theme.name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'custom'}.json`
    link.click()
    setTimeout(() => URL.revokeObjectURL(url), 0)
  }

  async function importFile(file: File | undefined) {
    if (!file) return
    const result = file.size > MAX_THEME_JSON ? { error: 'too-large' as const } : parseThemeJson(await file.text())
    if ('error' in result) {
      setMessage({ tone: 'error', text: importError(result.error) })
      return
    }
    addTheme(result.theme, false)
    setMessage({ tone: 'ok', text: t('Imported “{{name}}”.', { name: result.theme.name }) })
  }

  return (
    <div className="flex flex-col gap-4">
      <SettingsGroup label={t('COLOR MODE')}>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <Segmented
            ariaLabel={t('Color mode')}
            value={appearance.mode}
            onChange={(mode) => setAppearance((current) => ({ ...current, mode: mode as Mode }))}
            options={(['light', 'dark', 'system'] as Mode[]).map((mode) => ({ value: mode, label: modeLabel(mode) }))}
          />
          <p className="text-xs text-text-3">{t('System follows your device and switches with it.')}</p>
        </div>
        <Toggle
          checked={appearance.matchContrast}
          onChange={(matchContrast) => setAppearance((current) => ({ ...current, matchContrast }))}
          label={t('Match system contrast')}
          description={contrast === 'high' && appearance.matchContrast && !ACCESSIBILITY_THEME_IDS.includes(appearance.themeId)
            ? t('Your device asks for more contrast, so the high-contrast form of this theme is showing.')
            : t('Use the high-contrast form of your theme when your device asks for more contrast.')}
        />
      </SettingsGroup>

      <SettingsGroup label={t('THEME')}>
        <div
          role="radiogroup"
          aria-label={t('Theme')}
          onKeyDown={(event) => radioKeys(event, ordered.length, selectedIndex, (index) => selectTheme(ordered[index].id))}
          className="flex flex-col gap-4"
        >
          {groups.map((group) => (
            <div key={group.key} role="group" aria-labelledby={`theme-group-${group.key}`} className="flex flex-col gap-2">
              <h3 id={`theme-group-${group.key}`} className="text-[12.5px] font-semibold text-text-2">{group.label}</h3>
              <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-4">
                {group.items.map(({ id, theme }) => {
                  const active = id === appearance.themeId
                  const index = ordered.findIndex((item) => item.id === id)
                  const description = themeDescription(id)
                  return (
                    <button
                      key={id}
                      type="button"
                      role="radio"
                      aria-checked={active}
                      aria-describedby={description ? `theme-desc-${id}` : undefined}
                      tabIndex={active || (selectedIndex < 0 && index === 0) ? 0 : -1}
                      onClick={() => selectTheme(id)}
                      className={cn(
                        'flex min-w-0 flex-col gap-2 rounded-card border p-2 text-start transition-colors duration-fast',
                        active ? 'border-accent bg-accent-soft' : 'border-border hover:border-border-strong hover:bg-surface-2',
                      )}
                    >
                      <span className={cn('grid h-16 gap-1', themeVariants(theme).length === 2 && 'grid-cols-2')} aria-hidden="true">
                        {themeVariants(theme).map((v) => <ThemePreview key={v} vars={swatchVars(appearance, theme, v)} className="h-full" />)}
                      </span>
                      <span className="flex min-w-0 items-center gap-1.5 px-0.5">
                        <span className="min-w-0 flex-1 truncate text-[13px] font-semibold text-text">{themeName(appearance, id)}</span>
                        {theme && !BUILT_IN_THEMES.includes(theme) && <span className="shrink-0 text-[11px] text-text-3">{t('Custom')}</span>}
                        {active && <LuCheck className="size-4 shrink-0 text-accent" aria-hidden="true" />}
                      </span>
                      {description && <span id={`theme-desc-${id}`} className="px-0.5 text-xs leading-snug text-text-3">{description}</span>}
                    </button>
                  )
                })}
              </div>
            </div>
          ))}
        </div>

        <div className="flex flex-wrap gap-2">
          <Button type="button" variant="secondary" size="sm" onClick={duplicate} disabled={full}>
            <LuCopy className="size-3.5" aria-hidden="true" />
            {selectedCustom ? t('Duplicate') : t('Customize a copy')}
          </Button>
          {selectedCustom && (
            <>
              <Button type="button" variant="secondary" size="sm" aria-expanded={editingId === selectedCustom.id}
                onClick={() => setEditingId(editingId === selectedCustom.id ? null : selectedCustom.id)}>
                <LuPencil className="size-3.5" aria-hidden="true" />
                {t('Edit')}
              </Button>
              <Button type="button" variant="secondary" size="sm" onClick={() => exportTheme(selectedCustom)}>
                <LuDownload className="size-3.5" aria-hidden="true" />
                {t('Export')}
              </Button>
              <Button type="button" variant="ghost" size="sm" className="text-danger" onClick={() => setDeleting(selectedCustom)}>
                <LuTrash2 className="size-3.5" aria-hidden="true" />
                {t('Delete')}
              </Button>
            </>
          )}
          <Button type="button" variant="ghost" size="sm" onClick={() => fileInput.current?.click()} disabled={full}>
            <LuUpload className="size-3.5" aria-hidden="true" />
            {t('Import theme')}
          </Button>
          <input
            ref={fileInput}
            type="file"
            accept="application/json,.json"
            className="hidden"
            aria-label={t('Import theme')}
            data-testid="theme-import-input"
            onChange={(event) => {
              void importFile(event.target.files?.[0])
              event.target.value = ''
            }}
          />
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="ms-auto"
            disabled={appearance.themeId === DEFAULT_THEME_ID && !appearance.accent && !appearance.fonts.ui && !appearance.fonts.mono}
            onClick={() => {
              setAppearance((current) => ({ ...current, themeId: DEFAULT_THEME_ID, accent: null, fonts: { ...current.fonts, ui: '', mono: '' } }))
              setEditingId(null)
              setMessage(null)
            }}
          >
            <LuRotateCcw className="size-3.5" aria-hidden="true" />
            {t('Reset to default')}
          </Button>
        </div>
        <div aria-live="polite">
          {message && <p className={cn('text-xs', message.tone === 'error' ? 'text-danger' : 'text-success')}>{message.text}</p>}
          {full && <p className="text-xs text-text-3">{t('You have reached the limit of {{limit}} custom themes.', { limit: MAX_CUSTOM_THEMES })}</p>}
        </div>
      </SettingsGroup>

      {editing && (
        <ThemeEditor
          key={editing.id}
          theme={editing}
          appearance={appearance}
          initialVariant={variant}
          onChange={(patch) => updateTheme(editing.id, patch)}
          onDone={() => setEditingId(null)}
        />
      )}

      <AccentSettings appearance={appearance} />

      <FontSettingsPanel />

      <ConfirmDialog
        open={deleting !== null}
        title={t('Delete theme?')}
        description={t('“{{name}}” will be removed from this device. Export it first if you want to keep a copy.', { name: deleting?.name ?? '' })}
        confirmLabel={t('Delete')}
        danger
        onCancel={() => setDeleting(null)}
        onConfirm={() => {
          const id = deleting?.id
          setAppearance((current) => ({
            ...current,
            themeId: current.themeId === id ? DEFAULT_THEME_ID : current.themeId,
            customThemes: current.customThemes.filter((theme) => theme.id !== id),
          }))
          if (editingId === id) setEditingId(null)
          setDeleting(null)
        }}
      />
    </div>
  )
}

function ColorRow({ label, value, onCommit }: { label: string; value: string; onCommit: (color: string) => void }) {
  useTranslation()
  const [draft, setDraft] = useState(value)
  const [error, setError] = useState(false)
  const [synced, setSynced] = useState(value)
  if (synced !== value) {
    setSynced(value)
    setDraft(value)
    setError(false)
  }
  function commit(text: string) {
    const color = normalizeColor(text)
    setError(!color)
    if (color) onCommit(color)
  }
  return (
    <div className="flex items-end gap-2">
      <input
        type="color"
        value={value}
        aria-label={t('{{name}} color picker', { name: label })}
        onChange={(event) => onCommit(event.target.value)}
        className="h-11 w-11 shrink-0 cursor-pointer rounded-control border border-border bg-field p-1 md:h-10 md:w-10"
      />
      <div className="min-w-0 flex-1">
        <TextField
          label={label}
          value={draft}
          spellCheck={false}
          dir="ltr"
          maxLength={64}
          error={error ? t('Enter a hex, rgb() or oklch() color.') : undefined}
          onChange={(event) => setDraft(event.target.value)}
          onBlur={() => commit(draft)}
          onKeyDown={(event) => {
            if (event.key === 'Enter') {
              event.preventDefault()
              commit(draft)
            }
          }}
        />
      </div>
    </div>
  )
}

function ThemeEditor({ theme, appearance, initialVariant, onChange, onDone }: {
  theme: Theme
  appearance: Appearance
  initialVariant: Variant
  onChange: (patch: Partial<Theme>) => void
  onDone: () => void
}) {
  useTranslation()
  const [chosenVariant, setEditVariant] = useState<Variant>(initialVariant)
  const editVariant: Variant = theme.darkOnly ? 'dark' : chosenVariant
  const [name, setName] = useState(theme.name)
  const nameValid = normalizeName(name) !== null
  const preview = computeVariant(appearance, editVariant, theme).vars
  const notes = themeVariants(theme).flatMap((variant) =>
    computeVariant({ ...appearance, accent: null }, variant, theme).notes.map((note) => ({ variant, note })))

  return (
    <section aria-label={t('Edit theme')} className="flex flex-col gap-4 rounded-card border border-accent bg-surface p-4 shadow-sm sm:p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-[15px] font-bold text-text">{t('Edit theme')}</h2>
        <Button type="button" size="sm" onClick={onDone}>{t('Done')}</Button>
      </div>
      <TextField
        label={t('Theme name')}
        value={name}
        maxLength={40}
        error={nameValid ? undefined : t('The theme needs a name of 1 to 40 characters.')}
        onChange={(event) => {
          setName(event.target.value)
          const valid = normalizeName(event.target.value)
          if (valid) onChange({ name: valid })
        }}
      />
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <div className="flex flex-col gap-3">
          <div hidden={theme.darkOnly}>
          <Segmented
            ariaLabel={t('Variant to edit')}
            value={editVariant}
            onChange={(value) => setEditVariant(value === 'dark' ? 'dark' : 'light')}
            options={[{ value: 'light', label: t('Light variant') }, { value: 'dark', label: t('Dark variant') }]}
          />
          </div>
          {THEME_KEYS.map((key) => (
            <ColorRow
              key={editVariant + key}
              label={keyLabel(key)}
              value={theme[editVariant][key]}
              onCommit={(color) => onChange({ [editVariant]: { ...theme[editVariant], [key]: color } })}
            />
          ))}
          <div className="flex flex-col gap-1.5">
            <span className="text-[12.5px] font-semibold text-text-2">{t('Corners')}</span>
            <div>
            <Segmented
              ariaLabel={t('Corners')}
              value={theme.radius}
              onChange={(value) => onChange({ radius: value as Radius })}
              options={[{ value: 'sharp', label: t('Sharp') }, { value: 'default', label: t('Default') }, { value: 'round', label: t('Round') }]}
            />
            </div>
          </div>
        </div>
        <div className="flex flex-col gap-2">
          <span className="text-[12.5px] font-semibold text-text-2">{t('Preview')}</span>
          <ThemePreview vars={preview} className="p-3">
            <div className="flex flex-col gap-3 rounded-card border border-border bg-surface p-4 shadow-sm">
              <p className="text-[15px] font-bold">{t('Weekly mix')}</p>
              <p className="text-sm text-text-2">{t('Mirrored to 3 services. Next sync in 2 hours.')}</p>
              <div className="flex flex-wrap gap-1.5 text-xs font-semibold">
                <span className="rounded-full bg-success-soft px-2 py-0.5 text-success">{t('Added')}</span>
                <span className="rounded-full bg-danger-soft px-2 py-0.5 text-danger">{t('Removed')}</span>
                <span className="rounded-full bg-svc-spotify-soft px-2 py-0.5 text-svc-spotify">{'Spotify'}</span>
              </div>
              <div className="rounded-control bg-inset px-3 py-2 font-mono text-xs text-text-3">{t('12 tracks · 48 min')}</div>
              <div className="flex flex-wrap gap-2">
                <span className="inline-flex h-9 items-center rounded-control bg-accent px-3.5 text-sm font-semibold text-on-accent shadow-(--shadow-key)">{t('Sync now')}</span>
                <span className="inline-flex h-9 items-center rounded-control border border-border-strong bg-surface-2 px-3.5 text-sm font-semibold text-text">{t('Details')}</span>
              </div>
              <span className="text-[13px] font-semibold text-accent">{t('Open playlist')}</span>
            </div>
          </ThemePreview>
          <NoteList notes={notes} />
        </div>
      </div>
    </section>
  )
}

function AccentSettings({ appearance }: { appearance: Appearance }) {
  useTranslation()
  const choice = appearance.accent
  const customColor = choice && 'color' in choice ? choice.color : null
  type Option = string | null
  // "Custom" appears as a choice once a custom color has been applied.
  const options: Option[] = [null, ...ACCENT_PRESETS.map((preset) => preset.id), ...(customColor ? ['custom'] : [])]
  const current = !choice ? null : 'preset' in choice ? choice.preset : 'custom'
  const selectedIndex = options.indexOf(current)
  const themeAccent = (variant: Variant) => themePalette(findTheme(appearance, appearance.themeId), variant).accent
  const [draft, setDraft] = useState(customColor ?? themeAccent('light'))
  const [invalid, setInvalid] = useState(false)
  const notes = choice
    ? (['light', 'dark'] as Variant[]).flatMap((variant) =>
      computeVariant(appearance, variant).notes.filter((note) => note.key === 'accent').map((note) => ({ variant, note })))
    : []

  function choose(option: Option) {
    if (option === 'custom') {
      const color = normalizeColor(draft)
      setInvalid(!color)
      if (color) setAppearance((s) => ({ ...s, accent: { color } }))
    } else {
      setAppearance((s) => ({ ...s, accent: option ? { preset: option } : null }))
    }
  }

  function swatch(option: Option): { light: string; dark: string } {
    if (option === null) return { light: themeAccent('light'), dark: themeAccent('dark') }
    if (option === 'custom') return { light: customColor ?? draft, dark: customColor ?? draft }
    const preset = ACCENT_PRESETS.find((p) => p.id === option)!
    return { light: preset.light, dark: preset.dark }
  }

  return (
    <SettingsGroup label={t('ACCENT COLOR')}>
      <div
        role="radiogroup"
        aria-label={t('Accent color')}
        onKeyDown={(event) => radioKeys(event, options.length, selectedIndex, (index) => choose(options[index]))}
        className="flex flex-wrap gap-2"
      >
        {options.map((option, index) => {
          const active = option === current
          const colors = swatch(option)
          const label = option === null ? t('Theme default') : option === 'custom' ? t('Custom') : presetName(option)
          return (
            <button
              key={option ?? 'default'}
              type="button"
              role="radio"
              aria-checked={active}
              tabIndex={active || (selectedIndex < 0 && index === 0) ? 0 : -1}
              onClick={() => choose(option)}
              className={cn(
                'flex min-h-11 items-center gap-2 rounded-control border py-1.5 pe-3 ps-1.5 text-[13px] font-medium transition-colors duration-fast',
                active ? 'border-accent bg-accent-soft text-text' : 'border-border text-text-2 hover:border-border-strong hover:bg-surface-2',
              )}
            >
              <span className="swatch flex size-7 shrink-0 overflow-hidden rounded-full border border-border-strong" aria-hidden="true">
                <span className="h-full w-1/2" style={{ background: colors.light }} />
                <span className="h-full w-1/2" style={{ background: colors.dark }} />
              </span>
              {label}
              {active && <LuCheck className="size-4 text-accent" aria-hidden="true" />}
            </button>
          )
        })}
      </div>
      <div className="flex flex-wrap items-end gap-2">
        <input
          type="color"
          value={normalizeColor(draft) ?? '#000000'}
          aria-label={t('Custom accent color picker')}
          onChange={(event) => {
            setDraft(event.target.value)
            setInvalid(false)
            setAppearance((s) => ({ ...s, accent: { color: event.target.value } }))
          }}
          className="h-11 w-11 shrink-0 cursor-pointer rounded-control border border-border bg-field p-1 md:h-10 md:w-10"
        />
        <div className="min-w-[12rem] flex-1">
          <TextField
            label={t('Custom accent')}
            value={draft}
            spellCheck={false}
          dir="ltr"
            maxLength={64}
            placeholder="#2457c5"
            aria-describedby={invalid ? undefined : "custom-accent-help"}
            error={invalid ? t('Enter a hex, rgb() or oklch() color.') : undefined}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter') {
                event.preventDefault()
                choose('custom')
              }
            }}
          />
        </div>
        <Button type="button" variant="secondary" onClick={() => choose('custom')}>{t('Apply')}</Button>
      </div>
      <p id="custom-accent-help" className="-mt-1.5 text-xs text-text-3">
        {t('Hex, rgb() or oklch(). It is tuned per mode so text on and around it stays readable.')}
      </p>
      <NoteList notes={notes} />
    </SettingsGroup>
  )
}
