import { describe, expect, it } from 'vitest'
import { squarify } from './squarify'
import type { Rect } from './squarify'

// Ticket faf9d73f : le découpage du Treemap.

const area = (r: Rect) => r.w * r.h
const inside = (r: Rect, box: Rect) =>
  r.x >= box.x - 1e-6 && r.y >= box.y - 1e-6 && r.x + r.w <= box.x + box.w + 1e-6 && r.y + r.h <= box.y + box.h + 1e-6

describe('Découpage squarified (ticket faf9d73f)', () => {
  const box = { x: 10, y: 20, w: 600, h: 400 }

  it('surfaces proportionnelles aux valeurs, dans l’ordre donné, sans sortir du cadre', () => {
    const values = [6, 6, 4, 3, 2, 2, 1]
    const rects = squarify(values, box)
    const total = values.reduce((a, b) => a + b, 0)
    rects.forEach((r, i) => {
      expect(area(r)).toBeCloseTo((values[i] / total) * box.w * box.h, 3)
      expect(inside(r, box)).toBe(true)
    })
    expect(rects.reduce((a, r) => a + area(r), 0)).toBeCloseTo(box.w * box.h, 3)
  })

  it('les blocs ne se chevauchent pas', () => {
    const rects = squarify([5, 1, 3, 8, 2, 2, 7, 1], box)
    for (let i = 0; i < rects.length; i++) {
      for (let j = i + 1; j < rects.length; j++) {
        const a = rects[i]
        const b = rects[j]
        const overlapW = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x)
        const overlapH = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y)
        expect(overlapW <= 1e-6 || overlapH <= 1e-6).toBe(true)
      }
    }
  })

  it('des blocs presque carrés pour des valeurs égales', () => {
    const rects = squarify([1, 1, 1, 1], { x: 0, y: 0, w: 400, h: 400 })
    for (const r of rects) expect(Math.max(r.w / r.h, r.h / r.w)).toBeLessThanOrEqual(1.01)
  })

  it('valeurs toutes nulles : parts égales ; une valeur nulle parmi d’autres : aucune surface', () => {
    const equal = squarify([0, 0], box)
    expect(area(equal[0])).toBeCloseTo(area(equal[1]))
    const some = squarify([3, 0, 1], box)
    expect(area(some[1])).toBe(0)
    expect(area(some[0])).toBeCloseTo(3 * area(some[2]))
  })

  it('rien à découper : aucun bloc', () => {
    expect(squarify([], box)).toEqual([])
    expect(squarify([1], { x: 0, y: 0, w: 0, h: 10 })[0].w).toBe(0)
  })
})
