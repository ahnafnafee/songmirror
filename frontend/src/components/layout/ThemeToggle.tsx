import { LuMonitor, LuMoon, LuSun } from 'react-icons/lu'

import { t, useTranslation } from '@/i18n'
import { modeLabel, setAppearance, useAppearance } from '@/lib/appearance'
import { cn } from '@/lib/cn'
import type { Mode } from '@/lib/themes'

const ORDER: Mode[] = ['light', 'dark', 'system']
const ICONS = { light: LuSun, dark: LuMoon, system: LuMonitor }

/** Quick color-mode switch for the app shell: each press moves to the next of
 * Light, Dark and System. The full choice lives in Settings > Appearance. */
export function ThemeToggle({ iconOnly = false, className }: { iconOnly?: boolean; className?: string }) {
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
      className={cn(
        'flex min-h-11 items-center gap-3 rounded-control text-sm font-medium text-text-2 transition-colors duration-fast hover:bg-surface-2 hover:text-text md:min-h-10',
        iconOnly ? 'min-w-11 justify-center md:min-w-10' : 'w-full px-3',
        className,
      )}
    >
      <Icon className="size-[18px] shrink-0" aria-hidden="true" />
      {!iconOnly && <span aria-hidden="true">{modeLabel(appearance.mode)}</span>}
    </button>
  )
}
