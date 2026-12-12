import assert from 'node:assert/strict'
import { test } from 'node:test'

import { editionBadge, formatSamplingRate, hasKnownEditions } from '../src/lib/quality.ts'

const hi = (bit_depth: number, sampling_rate: number) =>
  ({ tier: 'hires' as const, bit_depth, sampling_rate, hires: true })

test('resolution badges use kHz as-is', () => {
  assert.deepEqual(editionBadge(hi(24, 96)), { kind: 'resolution', text: '24/96' })
  assert.deepEqual(editionBadge(hi(24, 192)), { kind: 'resolution', text: '24/192' })
  assert.deepEqual(editionBadge(hi(24, 44.1)), { kind: 'resolution', text: '24/44.1' })
  assert.deepEqual(editionBadge(hi(24, 88.2)), { kind: 'resolution', text: '24/88.2' })
  assert.equal(formatSamplingRate(44.1), '44.1')
  assert.ok(!JSON.stringify(editionBadge(hi(24, 44.1))).includes('0.1'))
})

test('tiers without numbers', () => {
  assert.deepEqual(editionBadge({ tier: 'cd', bit_depth: 16, sampling_rate: 44.1 }), { kind: 'cd' })
  assert.deepEqual(editionBadge({ tier: 'hires' }), { kind: 'hires' })
  assert.equal(editionBadge({ tier: 'unknown', bit_depth: 24 }), null)
  assert.equal(editionBadge(undefined), null)
})

test('hasKnownEditions', () => {
  assert.equal(hasKnownEditions({ hires: 0, cd: 0, unknown: 200 }), false)
  assert.equal(hasKnownEditions({ hires: 1, cd: 0, unknown: 0 }), true)
  assert.equal(hasKnownEditions({ hires: 0, cd: 1, unknown: 5 }), true)
  assert.equal(hasKnownEditions(undefined), false)
})
