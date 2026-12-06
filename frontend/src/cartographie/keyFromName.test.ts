import { describe, expect, it } from 'vitest'
import { SLUG_MAX_LENGTH } from '../slug'
import { keyFromName } from './RelateDialog'

// La clé proposée d'un objet ou d'une relation suit la règle unique des slugs (bug
// e5f34151, Gael, 06/12/2026) : la création d'un objet (`CartoObjectPage`) passe par la
// même fonction que les fenêtres de relation.
describe('keyFromName (bug e5f34151)', () => {
  const none = new Set<string>()

  it('écrit œ, æ et ß en toutes lettres', () => {
    expect(keyFromName('Cœur de métier', none)).toBe('COEUR-DE-METIER')
    expect(keyFromName('Ex æquo', none)).toBe('EX-AEQUO')
    expect(keyFromName('Straße', none)).toBe('STRASSE')
  })

  it('sépare sur l’apostrophe, droite ou typographique', () => {
    expect(keyFromName("Main d'œuvre", none)).toBe('MAIN-D-OEUVRE')
    expect(keyFromName('Main d’œuvre', none)).toBe('MAIN-D-OEUVRE')
  })

  it('reste vide pour un nom vide ou sans caractère exploitable', () => {
    expect(keyFromName('', none)).toBe('')
    expect(keyFromName('   ', none)).toBe('')
    expect(keyFromName('???', none)).toBe('')
    expect(keyFromName('’’', none)).toBe('')
  })

  it('garde les cas déjà justes et le suffixe d’une clé prise', () => {
    expect(keyFromName('Été / Hiver', none)).toBe('ETE-HIVER')
    expect(keyFromName('App boutique', new Set(['APP-BOUTIQUE']))).toBe('APP-BOUTIQUE-2')
    expect(keyFromName('Cœur', new Set(['COEUR', 'COEUR-2']))).toBe('COEUR-3')
  })

  it('coupe le nom à la longueur d’un slug', () => {
    expect(keyFromName('a'.repeat(200), none)).toBe('A'.repeat(SLUG_MAX_LENGTH))
  })
})
