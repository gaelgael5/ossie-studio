import { describe, expect, it } from 'vitest'
import { TAG_NEUTRAL, TAG_PALETTE, contrast, luminance, tagColor } from './tagPalette'

// Ticket 91a0bb9c, critère 5 : le contraste du texte de chaque couleur de la palette.

describe('Palette des étiquettes colorées (ticket 91a0bb9c)', () => {
  it('au moins 6 couleurs, toutes distinctes', () => {
    expect(TAG_PALETTE.length).toBeGreaterThanOrEqual(6)
    expect(new Set(TAG_PALETTE.map((c) => c.background)).size).toBe(TAG_PALETTE.length)
  })

  it('le texte de chaque étiquette garde un contraste d’au moins 4,5:1 (neutre compris)', () => {
    for (const c of [...TAG_PALETTE, TAG_NEUTRAL]) expect(contrast(c.color, c.background)).toBeGreaterThanOrEqual(4.5)
  })

  it('deux couleurs voisines diffèrent aussi par leur clarté', () => {
    for (let i = 1; i < TAG_PALETTE.length; i++) {
      expect(contrast(TAG_PALETTE[i - 1].background, TAG_PALETTE[i].background)).toBeGreaterThanOrEqual(2)
    }
  })

  it('le rang de la valeur choisit la couleur ; sans valeur ou au-delà : neutre', () => {
    const values = ['Gold', 'Silver', 'Bronze', 'a', 'b', 'c', 'd']
    expect(tagColor(values, 'Gold')).toBe(TAG_PALETTE[0])
    expect(tagColor(values, 'Bronze')).toBe(TAG_PALETTE[2])
    expect(tagColor(values, 'd')).toBe(TAG_NEUTRAL)
    expect(tagColor(values, null)).toBe(TAG_NEUTRAL)
    expect(tagColor(values, 'inconnue')).toBe(TAG_NEUTRAL)
  })

  it('luminance : noir 0, blanc 1', () => {
    expect(luminance('#000000')).toBe(0)
    expect(luminance('#ffffff')).toBeCloseTo(1)
  })
})
