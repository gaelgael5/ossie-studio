import { afterEach, describe, expect, it } from 'vitest'
import {
  fold,
  highlight,
  isSearchShortcut,
  matchPages,
  nameRank,
  readRecents,
  rememberRecent,
  shortcutLabel,
  type PageEntry,
} from './globalSearch'

const key = (over: Partial<KeyboardEvent>) => ({
  key: 'k',
  code: 'KeyK',
  ctrlKey: false,
  metaKey: false,
  altKey: false,
  shiftKey: false,
  ...over,
})

describe('raccourci de la recherche globale', () => {
  it('Ctrl+K et ⌘K ouvrent, sur toute plateforme', () => {
    expect(isSearchShortcut(key({ ctrlKey: true }))).toBe(true)
    expect(isSearchShortcut(key({ metaKey: true }))).toBe(true)
    expect(isSearchShortcut(key({ ctrlKey: true, key: 'K' }))).toBe(true)
  })

  it('la même touche sur un clavier non latin', () => {
    expect(isSearchShortcut(key({ ctrlKey: true, key: 'л' }))).toBe(true)
  })

  it('ni K seul, ni avec Maj ou Alt, ni une autre lettre', () => {
    expect(isSearchShortcut(key({}))).toBe(false)
    expect(isSearchShortcut(key({ ctrlKey: true, shiftKey: true }))).toBe(false)
    expect(isSearchShortcut(key({ ctrlKey: true, altKey: true }))).toBe(false)
    expect(isSearchShortcut(key({ ctrlKey: true, key: 'f', code: 'KeyF' }))).toBe(false)
  })

  it('le libellé suit la plateforme', () => {
    expect(shortcutLabel(true)).toBe('⌘ K')
    expect(shortcutLabel(false)).toBe('Ctrl K')
  })
})

describe('comparaison des noms', () => {
  it('sans casse, sans accents, espaces unifiés', () => {
    expect(fold('  Élément   Clé ')).toBe('element cle')
  })

  it('les places du serveur : exact, début, débuts de mots, mots, absent', () => {
    expect(nameRank('Commande', 'commande')).toBe(0)
    expect(nameRank('Commande client', 'comm')).toBe(1)
    expect(nameRank('Prise de commande', 'pri comm')).toBe(2)
    expect(nameRank('Recommandation', 'comm')).toBe(3)
    expect(nameRank('Commande', 'facture')).toBeNull()
    expect(nameRank('Commande', '   ')).toBeNull()
  })

  it('surligne chaque mot trouvé, accents compris', () => {
    expect(highlight('Écran de caisse', 'ecr cai')).toEqual([
      { text: 'Écr', hit: true },
      { text: 'an de ', hit: false },
      { text: 'cai', hit: true },
      { text: 'sse', hit: false },
    ])
    expect(highlight('Commande', '')).toEqual([{ text: 'Commande', hit: false }])
  })

  it('avec opérateurs : la place sur les mots cherchés, sans surligner les mots niés (ticket 8e48b01c)', () => {
    expect(nameRank('Avis des lecteurs', 'commandes | avis')).toBe(1)
    expect(nameRank('Avis des lecteurs', 'avis & !lecteurs')).toBeNull()
    expect(nameRank('Avis des lecteurs', '!commandes')).toBeNull()
    expect(highlight('Avis des lecteurs', 'avis & !lect')).toEqual([
      { text: 'Avis', hit: true },
      { text: ' des lecteurs', hit: false },
    ])
  })
})

describe('pages de l’application', () => {
  const pages: PageEntry[] = [
    { key: 'a', name: 'Objets', trail: 'Cartographie', url: '/cartographie/objets' },
    { key: 'b', name: 'Modèles', trail: 'Cartographie', url: '/cartographie/modeles' },
    { key: 'c', name: 'Contrats', trail: '', url: '/contrats' },
  ]

  it('par le nom, puis par le menu qui la contient', () => {
    expect(matchPages(pages, 'obj').map((p) => p.key)).toEqual(['a'])
    expect(matchPages(pages, 'cartographie').map((p) => p.key)).toEqual(['a', 'b'])
    expect(matchPages(pages, 'carto mod').map((p) => p.key)).toEqual(['b'])
    expect(matchPages(pages, 'objets | contrats').map((p) => p.key)).toEqual(['a', 'c'])
    // Le menu compte aussi pour la négation : « Objets » est dans Cartographie.
    expect(matchPages(pages, 'objets | contrats & !carto').map((p) => p.key)).toEqual(['a', 'c'])
    expect(matchPages(pages, '(objets | contrats) & !carto').map((p) => p.key)).toEqual(['c'])
  })
})

describe('éléments récents', () => {
  afterEach(() => localStorage.clear())

  it('le dernier ouvert en tête, sans doublon, par espace, six au plus', () => {
    for (let i = 0; i < 8; i += 1) rememberRecent('s1', { kind: 'page', name: `P${i}`, url: `/p${i}` })
    rememberRecent('s1', { kind: 'page', name: 'P3', url: '/p3' })
    const names = readRecents('s1').map((r) => r.name)
    expect(names).toEqual(['P3', 'P7', 'P6', 'P5', 'P4', 'P2'])
    expect(readRecents('s2')).toEqual([])
  })

  it('un stockage illisible ne casse rien', () => {
    localStorage.setItem('ossie.search.recent.s1', '{pas du json')
    expect(readRecents('s1')).toEqual([])
    localStorage.setItem('ossie.search.recent.s1', JSON.stringify([{ name: 1 }, { name: 'A', url: '/a' }]))
    expect(readRecents('s1').map((r) => r.name)).toEqual(['A'])
  })
})
