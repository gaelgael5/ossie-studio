import { describe, expect, it } from 'vitest'
import { en } from './en'
import { fr } from './fr'

// Ticket afb659c1 : deux sortes de connexions, toujours nommées pareil.

const strings = (node: unknown): string[] =>
  typeof node === 'string' ? [node] : node && typeof node === 'object' ? Object.values(node).flatMap(strings) : []

describe('mots des connexions', () => {
  it.each([
    ['fr', fr, /connexions? d’espace|jamais une connexion personnelle/i],
    ['en', en, /(?<!API )connections? of the space|never a personal connection/i],
  ])('%s : « de l’espace » ou « personnelle », ni l’ancienne règle', (_, locale, variants) => {
    expect(strings(locale).filter((s) => variants.test(s))).toEqual([])
  })
})
