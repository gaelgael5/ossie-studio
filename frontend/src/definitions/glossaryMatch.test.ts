import { describe, expect, it } from 'vitest'
import { type GlossaryEntry, buildGlossary, findTerms } from './glossaryMatch'
import shared from './glossaryMatch.cases.json'

// Repérage des termes du glossaire (ticket 39a9960d) : mots entiers, sans casse ni
// accents, synonymes, le plus long l'emporte.

const CLIENT_ACTIF: GlossaryEntry = { key: 'client-actif', term: 'Client actif', synonyms: ['client en activité'], excerpt: 'A commandé.' }
const CA: GlossaryEntry = { key: 'ca', term: 'CA', synonyms: ["chiffre d'affaires"], excerpt: '' }
const CLIENT: GlossaryEntry = { key: 'client', term: 'Client', synonyms: [], excerpt: '' }

function found(text: string, entries: GlossaryEntry[]): [string, string][] {
  const glossary = buildGlossary(entries)
  if (!glossary) return []
  return findTerms(text, glossary).map((m) => [text.slice(m.from, m.to), m.entry.key])
}

describe('Repérer les termes du glossaire (ticket 39a9960d)', () => {
  it('critère 1 : « Le CA des clients en activité… » — seuls les mots entiers exacts', () => {
    expect(found('Le CA des clients en activité…', [CLIENT_ACTIF, CA])).toEqual([['CA', 'ca']])
    expect(found('Un client en activité depuis un an.', [CLIENT_ACTIF, CA])).toEqual([['client en activité', 'client-actif']])
  })

  it('mots entiers : « CA » ne repère pas « CAS », « actif » ne repère pas « actifs »', () => {
    expect(found('Un CAS particulier, des CAs.', [CA])).toEqual([])
    const actif: GlossaryEntry = { key: 'actif', term: 'actif', synonyms: [], excerpt: '' }
    expect(found('Des comptes actifs, un compte actif.', [actif])).toEqual([['actif', 'actif']])
  })

  it('sans casse ni accents, apostrophe typographique comprise', () => {
    expect(found('CLIENT EN ACTIVITE et Chiffre d’affaires', [CLIENT_ACTIF, CA])).toEqual([
      ['CLIENT EN ACTIVITE', 'client-actif'],
      ['Chiffre d’affaires', 'ca'],
    ])
    // Accent écrit en caractère combinant (forme décomposée).
    expect(found('client en activité.', [CLIENT_ACTIF])).toEqual([['client en activité', 'client-actif']])
  })

  it('le plus long l’emporte : « Client actif » plutôt que « Client »', () => {
    expect(found('Le Client actif et le client.', [CLIENT, CLIENT_ACTIF])).toEqual([
      ['Client actif', 'client-actif'],
      ['client', 'client'],
    ])
    // Chevauchement décalé : le plus long des deux.
    const affaires: GlossaryEntry = { key: 'affaires-courantes', term: 'affaires courantes très suivies', synonyms: [], excerpt: '' }
    expect(found("Le chiffre d'affaires courantes très suivies", [CA, affaires])).toEqual([
      ['affaires courantes très suivies', 'affaires-courantes'],
    ])
  })

  it('un terme de plusieurs mots ne franchit pas une ponctuation', () => {
    expect(found('Le client. Actif ensuite ; client, actif.', [CLIENT_ACTIF])).toEqual([])
    expect(found('Le client-actif du mois', [CLIENT_ACTIF])).toEqual([['client-actif', 'client-actif']])
  })

  it('un terme passe avant le synonyme d’une autre définition ; glossaire vide : rien', () => {
    const other: GlossaryEntry = { key: 'autre', term: 'Autre', synonyms: ['client'], excerpt: '' }
    expect(found('un client', [other, CLIENT])).toEqual([['client', 'client']])
    expect(buildGlossary([])).toBeNull()
    expect(buildGlossary([{ key: 'x', term: ' — ', synonyms: [], excerpt: '' }])).toBeNull()
  })

  it('pluriels calculés par le serveur : repérés comme des synonymes, après eux (ticket 071aa423)', () => {
    const actif: GlossaryEntry = { ...CLIENT_ACTIF, plurals: ['Clients actifs', 'clients en activité'] }
    expect(found('Nos clients actifs et des clients en activité.', [actif])).toEqual([
      ['clients actifs', 'client-actif'],
      ['clients en activité', 'client-actif'],
    ])
    // Sans pluriels reçus, rien n'est deviné à l'écran.
    expect(found('Nos clients actifs.', [CLIENT_ACTIF])).toEqual([])
    // Au même nom, le synonyme écrit par quelqu'un garde le repérage.
    const alpha: GlossaryEntry = { key: 'a', term: 'Alpha', synonyms: [], plurals: ['Alphas'], excerpt: '' }
    const beta: GlossaryEntry = { key: 'b', term: 'Beta', synonyms: ['alphas'], excerpt: '' }
    expect(found('Des alphas.', [alpha, beta])).toEqual([['alphas', 'b']])
    expect(found('Des alphas.', [alpha])).toEqual([['alphas', 'a']])
  })

  it('termes des cultures reçus du serveur : repérés après les pluriels (ticket 85b7abe2)', () => {
    const actif: GlossaryEntry = { ...CLIENT_ACTIF, cultureNames: ['Active customer', 'Active customers'] }
    expect(found('Two active customers.', [actif])).toEqual([['active customers', 'client-actif']])
    // Le terme d'une culture ne compte pas dans l'unicité : le synonyme d'une autre définition l'emporte.
    const other: GlossaryEntry = { key: 'o', term: 'Client fidèle', synonyms: ['active customer'], excerpt: '' }
    expect(found('An active customer.', [actif, other])).toEqual([['active customer', 'o']])
  })

  // Le même jeu de cas que le serveur (backend/tests/test_glossary_matching.py, ticket c56a976a) ;
  // les pluriels et les noms des cultures y sont écrits tels que le serveur les rend
  // (tickets 071aa423 et 85b7abe2).
  const entries: Record<string, { term: string; synonyms: string[]; plurals?: string[]; culture_names?: string[] }> =
    shared.entries
  it.each(shared.cases)('jeu de cas commun : $title', ({ glossary, text, found: expected }) => {
    const chosen = glossary.map((key) => {
      const { term, synonyms, plurals, culture_names } = entries[key]
      return { key, term, synonyms, plurals, cultureNames: culture_names, excerpt: '' }
    })
    expect(found(text, chosen)).toEqual(expected)
  })

  it('performance : 20 000 caractères et 1 000 termes sans ralentissement perceptible', () => {
    const words = ['client', 'commande', 'stock', 'facture', 'livraison', 'actif', 'retour', 'remise', 'canal', 'marge']
    const entries: GlossaryEntry[] = []
    for (let i = 0; i < 1000; i++) {
      const term = `${words[i % 10]} ${words[(i * 7 + 3) % 10]} n${i}`
      entries.push({ key: `t${i}`, term, synonyms: [`syn${i}`], excerpt: '' })
    }
    entries.push(CLIENT_ACTIF)
    let text = ''
    for (let i = 0; text.length < 20000; i++) text += `Le ${words[i % 10]} actif ${words[(i * 3) % 10]} n${i % 1000}, client actif. `
    const started = performance.now()
    const glossary = buildGlossary(entries)!
    const matches = findTerms(text, glossary)
    const elapsed = performance.now() - started
    expect(matches.length).toBeGreaterThan(100)
    expect(elapsed).toBeLessThan(250)
  })
})
