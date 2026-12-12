import type { ResolveCacheQuality, ResolveCacheQualityTally } from '../types.ts'

export type EditionBadge =
  | { kind: 'resolution'; text: string }
  | { kind: 'hires' }
  | { kind: 'cd' }

/** Sampling rates arrive in kHz already: 96 -> "96", 44.1 -> "44.1". */
export function formatSamplingRate(khz: number): string {
  return String(Number(khz.toFixed(1)))
}

const positive = (n: unknown): n is number => typeof n === 'number' && n > 0

/** The badge for an edition, rendered from `tier`; unknown has no badge. */
export function editionBadge(q?: ResolveCacheQuality | null): EditionBadge | null {
  if (!q) return null
  if (q.tier === 'cd') return { kind: 'cd' }
  if (q.tier !== 'hires') return null
  if (positive(q.bit_depth) && positive(q.sampling_rate)) {
    return { kind: 'resolution', text: `${q.bit_depth}/${formatSamplingRate(q.sampling_rate)}` }
  }
  return { kind: 'hires' }
}

export function hasKnownEditions(tally?: ResolveCacheQualityTally | null): boolean {
  return !!tally && tally.hires + tally.cd > 0
}
