import { t, useTranslation } from '@/i18n'
import { LuChevronDown, LuChevronUp } from 'react-icons/lu'

import { useStickToBottom } from '@/hooks/useStickToBottom'
import type { Account, SyncEvent } from '@/types'

import { EmptyState } from '../ui/EmptyState'
import { EventRow } from './EventRow'

interface EventFeedListProps {
  events: SyncEvent[]
  emptyTitle: string
  emptyDescription: string
  ariaLabel: string
  newestFirst?: boolean
  accounts?: Account[] | null
  showActionLabels?: boolean
}

/** The scrollable, auto-following list of event rows shared by the
 * Dashboard's live feed and the Transfers page's live feed. Sticks to the
 * newest line while the user is at (or near) the bottom - the standard
 * chat-log pattern - but leaves their scroll position alone once they've
 * scrolled up to read older lines, surfacing a floating "jump to newest"
 * button instead of yanking them back down. */
export function EventFeedList({ events, emptyTitle, emptyDescription, ariaLabel, newestFirst = false, accounts, showActionLabels }: EventFeedListProps) {
  useTranslation()
  const { containerRef, isAtBottom, newCount, scrollToBottom } = useStickToBottom<HTMLUListElement>(
    events.length,
    newestFirst ? 'top' : 'bottom',
  )

  if (events.length === 0) {
    return <EmptyState title={emptyTitle} description={emptyDescription} />
  }

  return (
    <div className="relative">
      <ul
        ref={containerRef}
        tabIndex={0}
        role="log"
        aria-label={ariaLabel}
        // `relative` is load-bearing: rows carry sr-only labels, which are
        // position:absolute with auto offsets. Without a positioned ancestor
        // INSIDE this scroll container, their containing block becomes the
        // outer relative wrapper, they escape the ul's clip, and their static
        // positions (one per row, in unscrolled content coordinates) extend
        // the document's scrollable area by the feed's full height — an
        // endlessly scrollable page of blank.
        className="thin-scrollbar relative flex max-h-80 flex-col gap-0.5 overflow-y-auto overflow-x-hidden rounded-card border border-border bg-inset p-1.5 focus:outline-none sm:max-h-[28rem]"
      >
        {events.map((event, i) => (
          // No backend id exists, so combine immutable event fields. The index
          // only disambiguates genuinely identical lines and sorting can safely
          // reverse the list without lending one row another row's identity.
          <EventRow
            key={`${event.ts}:${event.kind}:${event.tag}:${event.message}:${i}`}
            event={event}
            account={accounts?.find((candidate) => candidate.id === event.tag)}
            showActionLabel={showActionLabels}
          />
        ))}
      </ul>
      {!isAtBottom && (
        <button
          type="button"
          onClick={() => scrollToBottom()}
          aria-label={newCount > 0 ? t("Jump to newest, {{newCount, number}} new", { newCount: newCount }) : t("Jump to newest")}
          className="absolute bottom-2.5 end-2.5 inline-flex h-8 items-center gap-1.5 rounded-full bg-accent px-3 text-xs font-semibold text-on-accent shadow-(--shadow-key) transition-colors duration-fast hover:bg-accent-hover active:bg-accent-active"
        >
          {newCount > 0 && <span className="tabular-nums">{t("{{newCount}} new", { newCount: newCount > 99 ? '99+' : newCount })}</span>}
          {newestFirst
            ? <LuChevronUp className="size-4" aria-hidden="true" />
            : <LuChevronDown className="size-4" aria-hidden="true" />}
        </button>
      )}
    </div>
  )
}
