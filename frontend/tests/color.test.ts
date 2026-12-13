import assert from 'node:assert/strict'
import { test } from 'node:test'

import { contrast, ensureContrast, fromOklch, parseColor, shiftLightness, toHex, toOklch } from '../src/lib/color.ts'

const hex = (value: string) => toHex(parseColor(value)!)

test('parses hex, rgb and oklch and rejects everything else', () => {
  assert.equal(hex('#fff'), '#ffffff')
  assert.equal(hex('#CE4400'), '#ce4400')
  assert.equal(parseColor('#ce440080')!.a.toFixed(2), '0.50')
  assert.equal(hex('rgb(206 68 0)'), '#ce4400')
  assert.equal(hex('rgba(206, 68, 0, 1)'), '#ce4400')
  assert.equal(hex('rgb(100% 0% 0%)'), '#ff0000')
  assert.equal(parseColor('rgb(30 25 20 / 0.45)')!.a, 0.45)
  assert.equal(hex('oklch(1 0 0)'), '#ffffff')
  assert.equal(hex('oklch(0% 0 0)'), '#000000')
  assert.equal(hex('oklch(62.8% 0.2577 29.23)'), '#ff0000')
  for (const bad of ['red', '#12', '#gggggg', 'rgb(1 2)', 'rgb(1 2 3 4 5)', 'url(x)', 'rgb(1 2 3);--x:1', 'oklch(0.5 0.1 10%)',
    'var(--color-bg)', 'expression(alert(1))', '#fff;background:url(x)', 'rgb(1 2 3)'.padEnd(80, ' ')]) {
    assert.equal(parseColor(bad), null, bad)
  }
})

test('computes WCAG contrast ratios', () => {
  const black = parseColor('#000')!
  const white = parseColor('#fff')!
  assert.equal(contrast(black, white).toFixed(1), '21.0')
  assert.equal(contrast(white, white), 1)
  // The shipped light accent under white text sits just above AA.
  assert.ok(contrast(parseColor('#ce4400')!, white) >= 4.5)
})

test('round-trips through OKLCH and keeps hue when shifting lightness', () => {
  const tangerine = parseColor('#ce4400')!
  const { l, c, h } = toOklch(tangerine)
  assert.equal(toHex(fromOklch(l, c, h)), '#ce4400')
  const lighter = toOklch(shiftLightness(tangerine, 0.1))
  assert.ok(lighter.l > l)
  assert.ok(Math.abs(lighter.h - h) < 3)
})

test('ensureContrast leaves passing colors alone and fixes failing ones', () => {
  const bg = parseColor('#ede6d8')!
  const ok = ensureContrast(parseColor('#1b1610')!, [bg], 4.5)
  assert.equal(ok.adjusted, false)
  assert.equal(toHex(ok.color), '#1b1610')

  const pale = parseColor('#ffd166')!
  const fixed = ensureContrast(pale, [bg], 4.5)
  assert.equal(fixed.adjusted, true)
  assert.equal(fixed.ok, true)
  assert.ok(contrast(parseColor(toHex(fixed.color))!, bg) >= 4.5, 'still passes after rounding to hex')
  assert.ok(Math.abs(toOklch(fixed.color).h - toOklch(pale).h) < 8, 'keeps the hue')

  const darkBg = parseColor('#121010')!
  const dim = ensureContrast(parseColor('#5a1d00')!, [darkBg, parseColor('#1a1716')!], 4.5)
  assert.ok(toOklch(dim.color).l > toOklch(parseColor('#5a1d00')!).l, 'lightens on dark backgrounds')

  const impossible = ensureContrast(parseColor('#777')!, [parseColor('#777')!], 30)
  assert.equal(impossible.ok, false)
})
