import { describe, expect, it } from 'vitest'
import { formatDate, formatDateTime, formatNumber, parseNumber } from './format'

// Ticket 27392178 : nombres et dates selon la culture de l'utilisateur.

// Les espaces de groupe (insécables, fines) et l'apostrophe suisse (' ou ’) varient selon
// les versions des données de culture : on les ramène à une forme simple.
const plain = (text: string) => text.replace(/[\u00a0\u202f]/g, ' ').replace(/[’]/g, "'")

describe('Formatage selon la culture (ticket 27392178)', () => {
  it('critères 1 à 3 : séparateurs de la culture, sans arrondi', () => {
    expect(plain(formatNumber(3500.5, 'fr-FR'))).toBe('3 500,5')
    expect(formatNumber(3500.5, 'en-US')).toBe('3,500.5')
    // fr-CH : l'apostrophe des données de culture anciennes, l'espace fine des récentes
    // (Chromium actuel) ; la virgule décimale dans les deux cas.
    expect(["3'500,5", '3 500,5']).toContain(plain(formatNumber(3500.5, 'fr-CH')))
    expect(plain(formatNumber(0.123456789, 'fr-FR'))).toBe('0,123456789')
  })

  it('critères 1 et 2 : date courte de la culture ; date mal formée : null', () => {
    expect(formatDate('2026-08-14', 'fr-FR')).toBe('14/08/2026')
    expect(formatDate('2026-08-14', 'en-US')).toBe('8/14/2026')
    expect(formatDate('2026-08-14', 'en-GB')).toBe('14/08/2026')
    expect(formatDate('2026-02-30', 'fr-FR')).toBeNull()
    expect(formatDate('14/08/2026', 'fr-FR')).toBeNull()
    expect(formatDateTime('2026-08-14T10:30:00', 'fr-FR')).toMatch(/^14\/08\/2026.*10:30$/)
    expect(formatDateTime('demain', 'fr-FR')).toBeNull()
  })

  it('critère 5 : saisie dans la culture', () => {
    expect(parseNumber('1 250,75', 'fr-FR')).toBe(1250.75)
    expect(parseNumber('1\u202f250,75', 'fr-FR')).toBe(1250.75)
    expect(parseNumber('1,250.75', 'en-US')).toBe(1250.75)
    expect(parseNumber("1'250,75", 'fr-CH')).toBe(1250.75)
    expect(parseNumber('1’250,75', 'fr-CH')).toBe(1250.75)
    expect(parseNumber('-12', 'fr-FR')).toBe(-12)
    expect(parseNumber('douze', 'fr-FR')).toBeNull()
  })
})
