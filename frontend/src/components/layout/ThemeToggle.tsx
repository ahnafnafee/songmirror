import { LuMonitor, LuMoon, LuSun } from 'react-icons/lu'

import { t, useTranslation } from '@/i18n'
import { modeLabel, setAppearance, useAppearance } from '@/lib/appearance'
import { cn } from '@/lib/cn'
import type { Mode } from '@/lib/themes'

const ORDER: Mode[] = ['light', 'dark', 'system']
const ICONS = { light: LuSun, dark: LuMoon, system: LuMonitor }

/** Quick color-mode switch for the app shell: each press moves to the next of
 * Light, Dark and System. The full choice lives in Settings > Appearance. */
export function ThemeToggle({ iconOnly = false, variant = 'rail' }: { iconOnly?: boolean; variant?: 'rail' | 'header' }) {
  const header = variant === 'header'
  useTranslation()
  const { appearance } = useAppearance()
  const next = ORDER[(ORDER.indexOf(appearance.mode) + 1) % ORDER.length]
  const Icon = ICONS[appearance.mode]
  const label = t('Color mode: {{mode}}. Switch to {{next}}.', { mode: modeLabel(appearance.mode), next: modeLabel(next) })
  return (
    <button
      type="button"
      title={label}
      aria-label={label}
      data-testid="theme-quick-toggle"
      onClick={() => setAppearance((current) => ({ ...current, mode: next }))}
      className={header
        ? 'inline-flex size-11 shrink-0 items-center justify-center rounded-control border border-border bg-surface-2 text-text'
        // Matches the nav rows above it (height, inset, icon size, gap) so it reads as part of the rail.
        : cn('flex h-10 w-full items-center gap-2.5 rounded-[9px] text-sm font-medium text-text-2 transition-colors duration-fast hover:bg-surface-2 hover:text-text',
          iconOnly ? 'justify-center' : 'px-3')}
    >
      <Icon className={header ? 'size-5 shrink-0' : 'size-[18px] shrink-0'} aria-hidden="true" />
      {!iconOnly && !header && <span aria-hidden="true">{modeLabel(appearance.mode)}</span>}
    </button>
  )
}
