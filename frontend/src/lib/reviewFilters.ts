import type { ImportTrack } from '@/types'

export const AUTO_MATCH_THRESHOLD = 0.85

/** Every source row belongs to exactly one group, so filtered counts never double count. */
export type ReviewGroup = 'unmatched' | 'other' | 'auto' | 'skipped' | 'approved' | 'selected'
export type ReviewSort = 'source' | 'confidence-asc' | 'confidence-desc' | 'title' | 'artist'

export const NEEDS_REVIEW_GROUPS: readonly ReviewGroup[] = ['unmatched', 'other']

export function isAutoMatched(track: ImportTrack): boolean {
  return track.decision === 'auto' && Boolean(track.resolved_target_id) && (track.score || 0) >= AUTO_MATCH_THRESHOLD
}

export function needsReview(track: ImportTrack): boolean {
  if (track.decision === 'unmatched') return true
  if (track.decision !== 'auto') return false
  if (!track.resolved_target_id) return true
  return (track.score || 0) < AUTO_MATCH_THRESHOLD
}

/** Rows that "Skip All Unresolved" skips: nothing to write yet. */
export function isUnresolved(track: ImportTrack): boolean {
  return track.decision === 'unmatched' || (track.decision === 'auto' && !track.resolved_target_id)
}

export function reviewGroup(track: ImportTrack): ReviewGroup {
  if (track.decision === 'unmatched') return 'unmatched'
  if (track.decision === 'skipped') return 'skipped'
  if (track.decision === 'approved') return 'approved'
  if (track.decision === 'selected') return 'selected'
  return isAutoMatched(track) ? 'auto' : 'other'
}

export function displayTitle(track: ImportTrack): string {
  return track.title || track.raw_text || ''
}

function matchesQuery(track: ImportTrack, query: string): boolean {
  if (!query) return true
  return `${displayTitle(track)}\n${track.artist || ''}`.toLocaleLowerCase().includes(query)
}

function compareText(a: string, b: string): number {
  // Empty values sort last so blank parses do not crowd the top of the list.
  if (!a !== !b) return a ? -1 : 1
  return a.localeCompare(b, undefined, { sensitivity: 'base', numeric: true })
}

function compareTracks(a: ImportTrack, b: ImportTrack, sort: ReviewSort): number {
  switch (sort) {
    case 'confidence-asc':
    case 'confidence-desc': {
      const aMissing = a.score == null
      const bMissing = b.score == null
      if (aMissing || bMissing) return aMissing === bMissing ? 0 : aMissing ? 1 : -1
      return sort === 'confidence-asc' ? a.score! - b.score! : b.score! - a.score!
    }
    case 'title':
      return compareText(displayTitle(a), displayTitle(b))
    case 'artist':
      return compareText(a.artist || '', b.artist || '')
    default:
      return 0
  }
}

/** Filters and sorts the whole import before pagination. An empty group set means every status.
 * Returns a new array; the input order (destination playlist order) is never mutated. */
export function filterReviewTracks(
  tracks: readonly ImportTrack[],
  options: { groups: ReadonlySet<ReviewGroup>; query: string; sort: ReviewSort },
): ImportTrack[] {
  const query = options.query.trim().toLocaleLowerCase()
  return tracks
    .filter((track) => (options.groups.size === 0 || options.groups.has(reviewGroup(track))) && matchesQuery(track, query))
    .sort((a, b) => compareTracks(a, b, options.sort) || a.position - b.position)
}

export function countByGroup(tracks: readonly ImportTrack[]): Record<ReviewGroup, number> {
  const counts: Record<ReviewGroup, number> = { unmatched: 0, other: 0, auto: 0, skipped: 0, approved: 0, selected: 0 }
  for (const track of tracks) counts[reviewGroup(track)] += 1
  return counts
}
