import { describe, expect, it } from 'vitest'
import { asciiLower, finalizeSlug, sanitizeSlugInput, slugify, slugLetters, SLUG_MAX_LENGTH } from './slug'
import slugCases from './slugCases.json'

describe('slugify', () => {
  it('retire accents, majuscules et caractères interdits', () => {
    expect(slugify('Clé GitHub (prod) — équipe')).toBe('cle-github-prod-equipe')
  })

  it('ne laisse aucun tiret en bord ni double tiret', () => {
    expect(slugify('  --Forge   Data!!  ')).toBe('forge-data')
  })

  it('tronque à la longueur maximale sans finir par un tiret', () => {
    const slug = slugify(`${'a'.repeat(SLUG_MAX_LENGTH - 1)} b`)
    expect(slug.length).toBeLessThanOrEqual(SLUG_MAX_LENGTH)
    expect(slug.endsWith('-')).toBe(false)
  })

  it('rend une chaîne vide pour un libellé sans caractère exploitable', () => {
    expect(slugify('!!!')).toBe('')
  })

  // Tickets 8962ed8d et e5f34151 (Gael, 05/12/2026) : œ, æ et ß écrits en toutes
  // lettres, décomposition NFKD, tout caractère non reconnu devient un tiret. La même
  // liste est vérifiée côté serveur (backend/tests/test_slugs.py) : pour ces entrées,
  // les deux fonctions rendent le même slug.
  it.each(slugCases as [string, string][])('« %s » donne « %s », comme côté serveur', (label, slug) => {
    expect(slugify(label)).toBe(slug)
  })

  it('contient les cas de la fiche e5f34151', () => {
    const cases = new Map(slugCases as [string, string][])
    expect(cases.get('Main d’œuvre')).toBe('main-d-oeuvre')
    expect(cases.get('n² total')).toBe('n2-total')
    expect(cases.get('ﬁche')).toBe('fiche')
    expect(cases.get('aдb')).toBe('a-b')
    expect(cases.get('Clé GitHub (prod)')).toBe('cle-github-prod')
    expect(cases.get('')).toBe('')
    expect(cases.get('’’')).toBe('')
  })

  it('coupe à 64 caractères, comme côté serveur', () => {
    expect(slugify(`${'a'.repeat(SLUG_MAX_LENGTH - 1)} b`)).toBe('a'.repeat(SLUG_MAX_LENGTH - 1))
    expect(slugify('a'.repeat(200))).toBe('a'.repeat(SLUG_MAX_LENGTH))
    expect(slugify(`${'a'.repeat(SLUG_MAX_LENGTH)}b`)).toBe('a'.repeat(SLUG_MAX_LENGTH))
  })

  it('sépare sur un caractère non reconnu, sans le supprimer', () => {
    expect(slugify('100€HT')).toBe('100-ht')
    expect(slugify('a — д … b')).toBe('a-b')
  })
})

describe('sanitizeSlugInput', () => {
  it('garde le tiret final pendant la frappe', () => {
    expect(sanitizeSlugInput('mon-')).toBe('mon-')
  })

  it('convertit ce qui est interdit', () => {
    expect(sanitizeSlugInput('Mon Slug_é')).toBe('mon-slug-e')
  })

  // Ticket e5f34151, critère 5 : la même règle que `slugify`, tiret final gardé.
  it('suit la règle de slugify pendant la frappe', () => {
    expect(sanitizeSlugInput('Main d’œ')).toBe('main-d-oe')
    expect(sanitizeSlugInput('n²')).toBe('n2')
    expect(sanitizeSlugInput('ﬁche ')).toBe('fiche-')
    expect(sanitizeSlugInput('Straße-')).toBe('strasse-')
    for (const [label, slug] of slugCases as [string, string][]) {
      expect(finalizeSlug(sanitizeSlugInput(label))).toBe(slug)
    }
  })
})

describe('slugLetters', () => {
  // Bug e5f34151 : la seule source du traitement des caractères, pour les formes dérivées
  // (clé proposée d'un objet ou d'un contrat, nom technique d'une propriété).
  it('applique les étapes 1 à 4, sans nettoyer les bords ni couper', () => {
    expect(slugLetters(' Main d’œuvre ')).toBe('-main-d-oeuvre-')
    expect(slugLetters('n² — ﬁche')).toBe('n2-fiche')
    expect(slugLetters('’’')).toBe('-')
    expect(slugLetters('')).toBe('')
    expect(slugLetters('a'.repeat(200))).toBe('a'.repeat(200))
  })
})

describe('asciiLower', () => {
  // Filtre de liste : comportement inchangé (ticket e5f34151, critère 5). Il ne suit pas
  // la règle des slugs : ni œ → oe, ni « ² » → « 2 ».
  it('retire les accents et les majuscules, rien d’autre', () => {
    expect(asciiLower('Équipe Qualité')).toBe('equipe qualite')
    expect(asciiLower('Cœur n²')).toBe('cœur n²')
    expect(asciiLower('Main d’œuvre')).toBe('main d’œuvre')
  })
})

describe('finalizeSlug', () => {
  it('retire les tirets de bord', () => {
    expect(finalizeSlug('mon-slug-')).toBe('mon-slug')
  })
})
