import { describe, expect, it } from 'vitest'
import { TAG_NEUTRAL, TAG_ORDINAL, TAG_PALETTE, coloredValues, contrast, luminance, scaleColor, tagColor } from './tagPalette'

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

// Gael : une palette ordinale (dégradé) pour les propriétés à valeurs ordonnées.

describe('Dégradé des valeurs ordonnées', () => {
  it('6 pas, texte contrasté (≥ 4,5:1), du plus soutenu au plus clair, chaque pas distinct du suivant et du neutre', () => {
    expect(TAG_ORDINAL.length).toBe(6)
    for (const c of TAG_ORDINAL) expect(contrast(c.color, c.background)).toBeGreaterThanOrEqual(4.5)
    for (let i = 1; i < TAG_ORDINAL.length; i++) {
      expect(luminance(TAG_ORDINAL[i].background)).toBeGreaterThan(luminance(TAG_ORDINAL[i - 1].background))
      expect(contrast(TAG_ORDINAL[i - 1].background, TAG_ORDINAL[i].background)).toBeGreaterThanOrEqual(1.3)
    }
    expect(contrast(TAG_ORDINAL.at(-1)!.background, TAG_NEUTRAL.background)).toBeGreaterThanOrEqual(1.2)
  })

  it('Gold, Silver, Bronze : du plus soutenu au plus clair, répartis sur tout le dégradé ; hors enum ou sans valeur : neutre', () => {
    const scale = { propriete: 'criticite', titre: 'Criticité', valeurs: ['Gold', 'Silver', 'Bronze', 'Platine'], ordinal: 3 }
    expect(scaleColor(scale, 'Gold')).toBe(TAG_ORDINAL[0])
    expect(scaleColor(scale, 'Silver')).toBe(TAG_ORDINAL[3])
    expect(scaleColor(scale, 'Bronze')).toBe(TAG_ORDINAL[5])
    expect(scaleColor(scale, 'Platine')).toBe(TAG_NEUTRAL)
    expect(scaleColor(scale, null)).toBe(TAG_NEUTRAL)
    expect(coloredValues(scale)).toEqual(['Gold', 'Silver', 'Bronze'])
  })

  it('plus de 6 valeurs ordonnées : les 6 premières en dégradé, les suivantes neutres ; sans ordre : la palette de teintes', () => {
    const long = { propriete: 'p', titre: 'P', valeurs: ['a', 'b', 'c', 'd', 'e', 'f', 'g'], ordinal: 7 }
    expect(scaleColor(long, 'a')).toBe(TAG_ORDINAL[0])
    expect(scaleColor(long, 'f')).toBe(TAG_ORDINAL[5])
    expect(scaleColor(long, 'g')).toBe(TAG_NEUTRAL)
    const plain = { propriete: 'p', titre: 'P', valeurs: ['x', 'y'] }
    expect(scaleColor(plain, 'y')).toBe(TAG_PALETTE[1])
  })
})
