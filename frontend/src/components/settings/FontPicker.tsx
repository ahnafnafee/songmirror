import { useEffect, useId, useMemo, useRef, useState } from 'react'
import type { CSSProperties, KeyboardEvent } from 'react'
import { LuCheck, LuMonitor, LuPencil, LuRotateCcw, LuSearch, LuTrash2, LuUpload } from 'react-icons/lu'

import { Button } from '@/components/ui/Button'
import { Segmented } from '@/components/ui/Segmented'
import { SettingsGroup } from '@/components/ui/SettingsGroup'
import { TextField } from '@/components/ui/TextField'
import { t, useTranslation } from '@/i18n'
import { setAppearance, useAppearance } from '@/lib/appearance'
import { cn } from '@/lib/cn'
import { FALLBACK, MAX_UPLOADS, fontStack, nameFromFile, sanitizeFamily, uploadFamily, validateFontFile, withRecent } from '@/lib/fonts'
import type { FontFileError, FontPick, FontSettings, FontSlot } from '@/lib/fonts'
import {
  canQueryLocalFonts, deleteFontFile, detectCommonFamilies, isInstalled, isMonospaced, loadUploadedFont,
  queryInstalledFamilies, saveFontFile, unloadUploadedFont,
} from '@/lib/fontStore'

/** Rendered rows of installed families; typing narrows the rest. */
const RENDER_CAP = 150
/** A family name is a proper noun, so the example is not translated. */
const SAMPLE_FAMILY = 'Atkinson Hyperlegible'

const BUNDLED: Record<FontSlot, { name: string; stack: string }> = {
  ui: { name: 'Google Sans Flex', stack: `'Google Sans Flex Variable', ${FALLBACK.ui}` },
  mono: { name: 'Google Sans Code', stack: `'Google Sans Code Variable', ${FALLBACK.mono}` },
}

interface Option {
  pick: FontPick
  label: string
  stack: string
  group: 'recent' | 'built-in' | 'uploaded' | 'device'
  tag?: string
}

function fileError(error: FontFileError): string {
  if (error === 'too-large') return t('Font files can be at most 5 MB.')
  if (error === 'empty') return t('That file is empty.')
  if (error === 'content') return t('That file is not a valid font, or its contents do not match its extension.')
  return t('Choose a WOFF2, WOFF, TTF or OTF font file.')
}

function groupLabel(group: Option['group']): string {
  return { recent: t('Recent'), 'built-in': t('Built in'), uploaded: t('Uploaded'), device: t('On this device') }[group]
}

export function FontSettingsPanel() {
  useTranslation()
  const { appearance } = useAppearance()
  const { fonts } = appearance
  const [slot, setSlot] = useState<FontSlot>('ui')
  const [families, setFamilies] = useState<string[] | null>(null)
  const [source, setSource] = useState<'common' | 'device'>('common')
  const [status, setStatus] = useState<{ tone: 'error' | 'ok' | 'info'; text: string } | null>(null)
  const fileInput = useRef<HTMLInputElement>(null)

  useEffect(() => {
    let live = true
    void document.fonts.ready.then(() => {
      if (live) setFamilies((current) => current ?? detectCommonFamilies())
    })
    for (const upload of fonts.uploads) void loadUploadedFont(upload.id)
    return () => {
      live = false
    }
    // Uploaded faces only need registering once per visit.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const update = (change: (current: FontSettings) => FontSettings) =>
    setAppearance((current) => ({ ...current, fonts: change(current.fonts) }))
  const choose = (pick: FontPick) => update((current) => withRecent(current, slot, pick))

  async function showDeviceFonts() {
    const found = await queryInstalledFamilies()
    if (found && found.length) {
      setFamilies(found)
      setSource('device')
      setStatus({ tone: 'ok', text: t('Found {{total}} font families on this device.', { total: found.length }) })
    } else {
      setStatus({ tone: 'info', text: t('This browser did not share its font list, so common families found on this device are shown instead.') })
    }
  }

  async function upload(file: File | undefined) {
    if (!file) return
    if (fonts.uploads.length >= MAX_UPLOADS) {
      setStatus({ tone: 'error', text: t('You can keep up to {{limit}} uploaded fonts.', { limit: MAX_UPLOADS }) })
      return
    }
    // Size is checked before the file is read into memory.
    const data = file.size > 5 * 1024 * 1024 ? new ArrayBuffer(5 * 1024 * 1024 + 1) : await file.arrayBuffer()
    const result = validateFontFile(file.name, file.type, new Uint8Array(data))
    if ('error' in result) {
      setStatus({ tone: 'error', text: fileError(result.error) })
      return
    }
    const id = Math.floor(Math.random() * 36 ** 8).toString(36).padStart(8, '0')
    if (!(await loadUploadedFont(id, data.slice(0)))) {
      setStatus({ tone: 'error', text: fileError('content') })
      return
    }
    try {
      await saveFontFile({ id, format: result.format, data })
    } catch {
      setStatus({ tone: 'error', text: t('The font could not be saved in this browser.') })
      return
    }
    const name = nameFromFile(file.name)
    update((current) => withRecent({ ...current, uploads: [...current.uploads, { id, name }] }, slot, `upload:${id}`))
    setStatus({ tone: 'ok', text: t('Uploaded “{{name}}”.', { name }) })
  }

  return (
    <SettingsGroup label={t('FONT')}>
      <div>
        <Segmented
          ariaLabel={t('Font to change')}
          value={slot}
          onChange={(value) => setSlot(value === 'mono' ? 'mono' : 'ui')}
          options={[{ value: 'ui', label: t('Interface') }, { value: 'mono', label: t('Monospace') }]}
        />
      </div>
      <p className="text-xs text-text-3">
        {slot === 'ui'
          ? t('Used for all interface text.')
          : t('Used for code, counters and small labels. Monospaced families are listed first.')}
      </p>

      <FontPicker key={slot} slot={slot} fonts={fonts} families={families} onChoose={choose} />

      <div className="flex flex-wrap gap-2">
        {canQueryLocalFonts() && source === 'common' && (
          <Button type="button" variant="secondary" size="sm" onClick={() => void showDeviceFonts()}>
            <LuMonitor className="size-3.5" aria-hidden="true" />
            {t('Show fonts installed on this device')}
          </Button>
        )}
        <Button type="button" variant="secondary" size="sm" onClick={() => fileInput.current?.click()} disabled={fonts.uploads.length >= MAX_UPLOADS}>
          <LuUpload className="size-3.5" aria-hidden="true" />
          {t('Upload a font file')}
        </Button>
        <input
          ref={fileInput}
          type="file"
          accept=".woff2,.woff,.ttf,.otf,font/woff2,font/woff,font/ttf,font/otf"
          className="hidden"
          aria-label={t('Upload a font file')}
          data-testid="font-upload-input"
          onChange={(event) => {
            void upload(event.target.files?.[0])
            event.target.value = ''
          }}
        />
        <Button type="button" variant="ghost" size="sm" className="ms-auto" disabled={!fonts[slot]} onClick={() => update((current) => ({ ...current, [slot]: '' }))}>
          <LuRotateCcw className="size-3.5" aria-hidden="true" />
          {t('Reset to default')}
        </Button>
      </div>
      <div aria-live="polite">
        {status && <p className={cn('text-xs', status.tone === 'error' ? 'text-danger' : status.tone === 'ok' ? 'text-success' : 'text-text-2')}>{status.text}</p>}
      </div>
      {source === 'common' && (
        <p className="text-xs text-text-3">
          {t('Browsers only list installed fonts with your permission, so common families are checked instead. Any other installed family can be typed below.')}
        </p>
      )}

      <CustomFamily slot={slot} onUse={(family) => choose(`family:${family}`)} />

      {fonts.uploads.length > 0 && (
        <UploadedFonts
          fonts={fonts}
          onRename={(id, name) => update((current) => ({ ...current, uploads: current.uploads.map((u) => (u.id === id ? { ...u, name } : u)) }))}
          onRemove={(id) => {
            unloadUploadedFont(id)
            void deleteFontFile(id).catch(() => undefined)
            const gone = `upload:${id}`
            update((current) => ({
              ...current,
              ui: current.ui === gone ? '' : current.ui,
              mono: current.mono === gone ? '' : current.mono,
              recent: { ui: current.recent.ui.filter((p) => p !== gone), mono: current.recent.mono.filter((p) => p !== gone) },
              uploads: current.uploads.filter((u) => u.id !== id),
            }))
          }}
        />
      )}
    </SettingsGroup>
  )
}

function FontPicker({ slot, fonts, families, onChoose }: {
  slot: FontSlot
  fonts: FontSettings
  families: string[] | null
  onChoose: (pick: FontPick) => void
}) {
  useTranslation()
  const listId = useId()
  const listRef = useRef<HTMLDivElement>(null)
  const [query, setQuery] = useState('')
  // null: highlight the selected font until the user moves the highlight.
  const [active, setActive] = useState<number | null>(null)
  const selected = fonts[slot]

  const { options, hidden } = useMemo(() => {
    const label = (pick: FontPick): string => {
      if (!pick) return BUNDLED[slot].name
      if (pick === 'system') return t('System font')
      if (pick.startsWith('upload:')) return fonts.uploads.find((u) => u.id === pick.slice(7))?.name ?? pick
      return pick.slice(7)
    }
    const make = (pick: FontPick, group: Option['group'], tag?: string): Option => ({
      pick, group, tag, label: label(pick), stack: pick ? fontStack(pick, slot, fonts.uploads) ?? FALLBACK[slot] : BUNDLED[slot].stack,
    })
    const device = [...(families ?? [])]
    const mono = new Set(slot === 'mono' ? device.filter(isMonospaced) : [])
    if (slot === 'mono') device.sort((a, b) => Number(mono.has(b)) - Number(mono.has(a)))
    const all: Option[] = [
      make('', 'built-in', t('Default')),
      make('system', 'built-in'),
      ...fonts.uploads.map((u) => make(`upload:${u.id}`, 'uploaded')),
      ...device.map((family) => make(`family:${family}`, 'device', mono.has(family) ? t('Monospaced') : undefined)),
    ]
    // A typed family that is not in the list still shows as the selection.
    if (selected && !all.some((o) => o.pick === selected)) all.splice(2, 0, make(selected, 'built-in'))
    const recent = fonts.recent[slot].filter((pick) => pick !== selected && all.some((o) => o.pick === pick))
    const ordered = [
      ...recent.map((pick) => ({ ...all.find((o) => o.pick === pick)!, group: 'recent' as const })),
      ...all.filter((o) => !recent.includes(o.pick)),
    ]
    const needle = query.trim().toLowerCase()
    const matches = needle ? ordered.filter((o) => o.label.toLowerCase().includes(needle)) : ordered
    let shownDevice = 0
    const visible = matches.filter((o) => o.group !== 'device' || ++shownDevice <= RENDER_CAP)
    return { options: visible, hidden: matches.length - visible.length }
  }, [families, fonts.recent, fonts.uploads, query, selected, slot])

  const selectedIndex = Math.max(0, options.findIndex((o) => o.pick === selected))
  const current = Math.min(active ?? selectedIndex, Math.max(options.length - 1, 0))
  const preview = options[current] ?? null

  useEffect(() => {
    listRef.current?.querySelector('[data-active="true"]')?.scrollIntoView({ block: 'nearest' })
  }, [current])

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    const step = { ArrowDown: 1, ArrowUp: -1, PageDown: 8, PageUp: -8 }[event.key]
    if (step) {
      event.preventDefault()
      setActive(Math.max(0, Math.min(options.length - 1, current + step)))
    } else if (event.key === 'Enter' && preview) {
      event.preventDefault()
      onChoose(preview.pick)
    } else if (event.key === 'Escape' && query) {
      event.preventDefault()
      setQuery('')
      setActive(0)
    }
  }

  const optionId = (index: number) => `${listId}-option-${index}`

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
      <div className="flex min-w-0 flex-col gap-2">
        <div className="relative">
          <LuSearch className="pointer-events-none absolute start-3 top-1/2 size-4 -translate-y-1/2 text-text-3" aria-hidden="true" />
          <input
            type="search"
            role="combobox"
            aria-expanded="true"
            aria-controls={listId}
            aria-autocomplete="list"
            aria-activedescendant={options.length ? optionId(current) : undefined}
            aria-label={slot === 'ui' ? t('Search interface fonts') : t('Search monospace fonts')}
            placeholder={t('Search fonts')}
            value={query}
            onChange={(event) => {
              setQuery(event.target.value)
              setActive(0)
            }}
            onKeyDown={onKeyDown}
            className="h-11 w-full rounded-control border border-border bg-field ps-9 pe-3 text-sm text-text placeholder:text-text-3 focus:border-accent md:h-10"
          />
        </div>
        <div
          ref={listRef}
          id={listId}
          role="listbox"
          aria-label={slot === 'ui' ? t('Interface fonts') : t('Monospace fonts')}
          className="thin-scrollbar max-h-80 overflow-y-auto rounded-control border border-border bg-surface p-1"
        >
          {options.length === 0 && <p className="px-3 py-4 text-sm text-text-3">{t('No fonts match “{{query}}”.', { query })}</p>}
          {options.map((option, index) => {
            const isSelected = option.pick === selected
            const heading = index === 0 || options[index - 1].group !== option.group
            return (
              <div key={option.group + option.pick} role="presentation">
                {heading && (
                  <div role="presentation" className="px-2.5 pb-1 pt-2 font-mono text-[10.5px] font-semibold tracking-[0.08em] text-text-3">
                    {groupLabel(option.group)}
                  </div>
                )}
                <div
                  id={optionId(index)}
                  role="option"
                  aria-selected={isSelected}
                  data-active={index === current}
                  data-pick={option.pick}
                  onMouseMove={() => index !== current && setActive(index)}
                  onClick={() => onChoose(option.pick)}
                  className={cn(
                    'flex min-h-12 cursor-pointer items-center gap-3 rounded-[7px] px-2.5 py-1.5',
                    index === current && 'bg-surface-2 outline-2 -outline-offset-2 outline-accent',
                    isSelected && 'bg-accent-soft',
                  )}
                >
                  <span className="flex min-w-0 flex-1 flex-col" style={{ fontFamily: option.stack } as CSSProperties}>
                    <span className="truncate text-[15px] text-text">{option.label}</span>
                    <span className="truncate text-xs text-text-3" aria-hidden="true">{'Aa Bb Cc 0123456789'}</span>
                  </span>
                  {option.tag && <span className="shrink-0 rounded-chip bg-surface-2 px-1.5 py-0.5 text-[11px] text-text-2">{option.tag}</span>}
                  {isSelected && (
                    <span className="flex shrink-0 items-center gap-1 text-xs font-semibold text-accent">
                      <LuCheck className="size-4" aria-hidden="true" />
                      {t('Selected')}
                    </span>
                  )}
                </div>
              </div>
            )
          })}
          {hidden > 0 && <p className="px-3 py-2 text-xs text-text-3">{t('{{hidden}} more. Type to narrow the list.', { hidden })}</p>}
        </div>
      </div>
      <FontPreview slot={slot} label={preview?.label ?? ''} stack={preview?.stack ?? BUNDLED[slot].stack} />
    </div>
  )
}

/** App-like sample text in the highlighted font, painted by overriding the
 * slot's variable locally so every utility in it picks the font up. */
function FontPreview({ slot, label, stack }: { slot: FontSlot; label: string; stack: string }) {
  useTranslation()
  const vars = { [slot === 'ui' ? '--font-sans' : '--font-mono']: stack, fontFamily: 'var(--font-sans)' } as CSSProperties
  return (
    <div style={vars} className="flex min-w-0 flex-col gap-3 self-start rounded-card border border-border bg-bg p-4" data-testid="font-preview" aria-label={t('Preview of {{font}}', { font: label })} role="group">
      <span className="font-mono text-[10.5px] font-semibold tracking-[0.1em] text-text-3">{t('PREVIEW')} · {label}</span>
      <p className="text-display text-2xl leading-tight text-text">{t('Weekly mix')}</p>
      <p className="text-sm text-text-2">{t('Mirrored to 3 services. Next sync in 2 hours.')}</p>
      <div className="grid grid-cols-[1fr_auto_auto] gap-x-4 rounded-control bg-surface px-3 py-2 text-sm">
        <span className="truncate text-text">{t('Playlists')}</span>
        <span className="font-mono tabular-nums text-text-2">{'1,284'}</span>
        <span className="font-mono tabular-nums text-success">{'+36'}</span>
      </div>
      <span className="inline-flex h-9 w-fit items-center rounded-control bg-accent px-3.5 text-sm font-semibold text-on-accent shadow-(--shadow-key)">{t('Sync now')}</span>
    </div>
  )
}

function CustomFamily({ slot, onUse }: { slot: FontSlot; onUse: (family: string) => void }) {
  useTranslation()
  const [draft, setDraft] = useState('')
  const family = sanitizeFamily(draft)
  const detected = family ? isInstalled(family) : false
  return (
    <div className="flex flex-col gap-2 rounded-control border border-border p-3">
      <div className="flex flex-wrap items-end gap-2">
        <div className="min-w-[12rem] flex-1">
          <TextField
            label={t('Font family name')}
            value={draft}
            maxLength={64}
            spellCheck={false}
            placeholder={SAMPLE_FAMILY}
            error={draft.trim() && !family ? t('Use letters, numbers, spaces and . _ \' & + - only.') : undefined}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && family) {
                event.preventDefault()
                onUse(family)
              }
            }}
          />
        </div>
        <Button type="button" variant="secondary" disabled={!family} onClick={() => family && onUse(family)}>{t('Use this font')}</Button>
      </div>
      {family && (
        <div className="flex flex-col gap-1" aria-live="polite">
          <p className="truncate text-lg text-text" style={{ fontFamily: fontStack(`family:${family}`, slot, []) ?? undefined }}>
            {family} · {'Aa Bb 0123'}
          </p>
          <p className={cn('text-xs', detected ? 'text-success' : 'text-text-3')} data-testid="custom-font-status">
            {detected ? t('Found on this device.') : t('Not found on this device. The fallback font is shown instead.')}
          </p>
        </div>
      )}
    </div>
  )
}

function UploadedFonts({ fonts, onRename, onRemove }: {
  fonts: FontSettings
  onRename: (id: string, name: string) => void
  onRemove: (id: string) => void
}) {
  useTranslation()
  const [renaming, setRenaming] = useState<string | null>(null)
  const [draft, setDraft] = useState('')
  return (
    <div className="flex flex-col gap-1.5">
      <span className="text-[12.5px] font-semibold text-text-2">{t('Uploaded fonts')}</span>
      <ul className="flex flex-col divide-y divide-border rounded-control border border-border">
        {fonts.uploads.map((upload) => (
          <li key={upload.id} className="flex flex-wrap items-center gap-2 px-3 py-2">
            {renaming === upload.id ? (
              <form
                className="flex min-w-0 flex-1 items-end gap-2"
                onSubmit={(event) => {
                  event.preventDefault()
                  const name = sanitizeFamily(draft)
                  if (name) onRename(upload.id, name)
                  setRenaming(null)
                }}
              >
                <div className="min-w-0 flex-1">
                  <TextField label={t('Font name')} value={draft} maxLength={64} autoFocus onChange={(event) => setDraft(event.target.value)} />
                </div>
                <Button type="submit" size="sm" disabled={!sanitizeFamily(draft)}>{t('Save')}</Button>
              </form>
            ) : (
              <>
                <span className="min-w-0 flex-1 truncate text-[15px] text-text" style={{ fontFamily: `"${uploadFamily(upload.id)}", ${FALLBACK.ui}` }}>{upload.name}</span>
                <Button type="button" variant="ghost" size="sm" aria-label={t('Rename {{name}}', { name: upload.name })} onClick={() => {
                  setDraft(upload.name)
                  setRenaming(upload.id)
                }}>
                  <LuPencil className="size-3.5" aria-hidden="true" />
                  {t('Rename')}
                </Button>
                <Button type="button" variant="ghost" size="sm" className="text-danger" aria-label={t('Remove {{name}}', { name: upload.name })} onClick={() => onRemove(upload.id)}>
                  <LuTrash2 className="size-3.5" aria-hidden="true" />
                  {t('Remove')}
                </Button>
              </>
            )}
          </li>
        ))}
      </ul>
    </div>
  )
}
