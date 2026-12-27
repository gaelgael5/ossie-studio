import { describe, expect, it } from 'vitest'

import i18n from '../i18n'
import { isGroup, MAIN_NAV, type NavEntry } from './mainNav'

const names = (lng: string, entries: NavEntry[]): string[] =>
  entries.flatMap((entry) => (isGroup(entry) ? names(lng, entry.items) : [i18n.t(entry.key, { lng })]))

// Deux entrées de même nom ouvrent deux écrans que rien ne distingue : « Modèles » nommait à
// la fois les diagrammes ArchiMate et les domaines de données (ticket 0e6783c4).
describe('menu principal', () => {
  it.each(['fr', 'en'])('en « %s », chaque entrée a son propre nom', (lng) => {
    const all = names(lng, MAIN_NAV)
    expect(all.filter((name, i) => all.indexOf(name) !== i)).toEqual([])
  })

  it.each([
    ['fr', ['Types', 'Objets', 'Diagrammes', 'Séquences', 'Processus', 'Décisions', 'Thèmes']],
    ['en', ['Types', 'Objects', 'Diagrams', 'Sequences', 'Processes', 'Decisions', 'Themes']],
  ])('en « %s », les entrées de « Cartographie » dans l’ordre', (lng, expected) => {
    const carto = MAIN_NAV.filter((entry) => entry.key === 'navCartographie')
    expect(names(lng, carto)).toEqual(expected)
  })
})
