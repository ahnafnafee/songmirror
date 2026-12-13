import assert from 'node:assert/strict'
import { test } from 'node:test'

import type { ImportTrack } from '../src/types.ts'
import { countByGroup, filterReviewTracks, isUnresolved, needsReview, NEEDS_REVIEW_GROUPS } from '../src/lib/reviewFilters.ts'
import type { ReviewGroup, ReviewSort } from '../src/lib/reviewFilters.ts'

function track(position: number, fields: Partial<ImportTrack> = {}): ImportTrack {
  return { import_id: 'i', position, parse_status: 'ok', decision: 'auto', write_status: 'pending', ...fields } as ImportTrack
}

// 690 rows like the reported import: 32 unmatched, 1 tie with no selected candidate, the rest auto-matched.
const big: ImportTrack[] = Array.from({ length: 690 }, (_, i) => {
  if (i >= 650 && i < 682) return track(i, { title: `Lost ${i}`, artist: 'Nobody', decision: 'unmatched' })
  if (i === 689) return track(i, { title: 'Tie', artist: 'Two Picks', score: 0.6 })
  return track(i, { title: `Song ${i}`, artist: `Artist ${i % 7}`, resolved_target_id: `t${i}`, score: 0.9 })
})

const view = (tracks: ImportTrack[], groups: ReviewGroup[], query = '', sort: ReviewSort = 'source') =>
  filterReviewTracks(tracks, { groups: new Set(groups), query, sort })

test('status views count each source row once across the whole import', () => {
  assert.equal(view(big, ['unmatched']).length, 32)
  assert.equal(view(big, ['other']).length, 1)
  const combined = view(big, [...NEEDS_REVIEW_GROUPS])
  assert.equal(combined.length, 33)
  assert.equal(new Set(combined.map((t) => t.position)).size, 33)
  assert.equal(combined.length, big.filter(needsReview).length)
  assert.equal(combined[0].position, 650)
  assert.equal(combined.at(-1)!.position, 689)
  assert.equal(view(big, []).length, 690)
  const counts = countByGroup(big)
  assert.equal(counts.unmatched + counts.other, 33)
  assert.equal(big.filter(isUnresolved).length, 33)
})

test('search matches title and artist, falls back to raw text, and combines with status', () => {
  const tracks = [
    track(0, { title: 'Hello', artist: 'Adele', resolved_target_id: 'a', score: 0.95 }),
    track(1, { title: '', raw_text: 'adele - someone like you', decision: 'unmatched' }),
    track(2, { title: 'Rolling', artist: 'ADELE', decision: 'unmatched' }),
  ]
  assert.deepEqual(view(tracks, [], 'adele').map((t) => t.position), [0, 1, 2])
  assert.deepEqual(view(tracks, ['unmatched'], '  Adele ').map((t) => t.position), [1, 2])
  assert.deepEqual(view(tracks, [], 'someone').map((t) => t.position), [1])
  assert.deepEqual(view(big, ['unmatched'], 'lost 681').map((t) => t.position), [681])
})

test('confidence sort keeps missing scores last both ways and breaks ties by position', () => {
  const tracks = [
    track(0, { score: 0.5 }),
    track(1),
    track(2, { score: 0.9 }),
    track(3, { score: 0.5 }),
    track(4),
  ]
  assert.deepEqual(view(tracks, [], '', 'confidence-asc').map((t) => t.position), [0, 3, 2, 1, 4])
  assert.deepEqual(view(tracks, [], '', 'confidence-desc').map((t) => t.position), [2, 0, 3, 1, 4])
})

test('title and artist sorts are stable for duplicates and never mutate destination order', () => {
  const tracks = [
    track(0, { title: 'Same', artist: 'B' }),
    track(1, { title: 'Alpha', artist: 'C' }),
    track(2, { title: 'Same', artist: 'A' }),
    track(3, { title: '', artist: '' }),
  ]
  const before = tracks.map((t) => t.position)
  assert.deepEqual(view(tracks, [], '', 'title').map((t) => t.position), [1, 0, 2, 3])
  assert.deepEqual(view(tracks, [], '', 'artist').map((t) => t.position), [2, 0, 1, 3])
  assert.deepEqual(view(tracks, [], '', 'source').map((t) => t.position), before)
  assert.deepEqual(tracks.map((t) => t.position), before)
})
