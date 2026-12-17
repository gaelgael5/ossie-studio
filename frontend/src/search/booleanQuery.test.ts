import { describe, expect, it } from 'vitest'
import { matchesBooleanQuery, parseBooleanQuery, positiveWords } from './booleanQuery'

// Des lignes de catalogue d'une librairie en ligne : chaque ligne a plusieurs champs.
const ROWS: Record<string, string[]> = {
  commandes: ['Librairie', 'API Commandes', '/v1/commandes'],
  commandesV2: ['Librairie', 'API Commandes', '/v2/commandes'],
  avis: ['Librairie', 'Avis des lecteurs', '/v1/avis'],
  stock: ['Entrepôt', 'Stock des livres', '/v1/stock'],
  dispersed: ['Librairie', 'Commandes', 'API publique'],
}

function found(query: string): string[] {
  const parsed = parseBooleanQuery(query)
  return Object.keys(ROWS).filter((k) => parsed === null || matchesBooleanQuery(parsed, ROWS[k]))
}

describe('recherche avec opérateurs (ticket 8e48b01c)', () => {
  it('« & » : les deux termes, chacun dans n’importe quel champ', () => {
    expect(found('librairie & commandes')).toEqual(['commandes', 'commandesV2', 'dispersed'])
  })

  it('« | » : l’un ou l’autre', () => {
    expect(found('commandes | avis')).toEqual(['commandes', 'commandesV2', 'avis', 'dispersed'])
  })

  it('« ! » : aucun champ ne contient le terme', () => {
    expect(found('librairie & !avis')).toEqual(['commandes', 'commandesV2', 'dispersed'])
    expect(found('!librairie')).toEqual(['stock'])
  })

  it('parenthèses, et priorité ! > & > |', () => {
    expect(found('(commandes | avis) & !v2')).toEqual(['commandes', 'avis', 'dispersed'])
    // Sans parenthèses, « & » lie d'abord : avis | (stock & livres).
    expect(found('avis | stock & livres')).toEqual(['avis', 'stock'])
    expect(found('avis | stock & !livres')).toEqual(['avis'])
  })

  it('guillemets : la phrase d’un seul tenant, jamais à cheval sur deux champs', () => {
    expect(found('"api commandes"')).toEqual(['commandes', 'commandesV2'])
    expect(found('"commandes api"')).toEqual([])
  })

  it('sans opérateur : chaque mot, sans casse ni accents, dans n’importe quel ordre', () => {
    expect(found('COMMANDES api')).toEqual(['commandes', 'commandesV2', 'dispersed'])
    expect(found('entrepot')).toEqual(['stock'])
    // Un terme de plusieurs mots entre opérateurs garde la même règle.
    expect(found('!avis lecteurs & librairie')).toEqual(['commandes', 'commandesV2', 'dispersed'])
  })

  it('deux termes côte à côte sans opérateur sont liés par « et »', () => {
    expect(found('librairie "api commandes" !v2')).toEqual(['commandes'])
    expect(found('(avis)(lecteurs)')).toEqual(['avis'])
  })

  it('saisie mal formée : jamais d’erreur, lecture tolérante', () => {
    expect(found('avis &')).toEqual(['avis'])
    expect(found('| avis')).toEqual(['avis'])
    expect(found('avis | | stock')).toEqual(['avis', 'stock'])
    expect(found('(avis')).toEqual(['avis'])
    expect(found('avis)')).toEqual(['avis'])
    expect(found('"avis des')).toEqual(['avis'])
    expect(found('avis & !')).toEqual(['avis'])
    expect(found('!!avis')).toEqual(['avis'])
    for (const nothing of ['', '   ', '!', '&', '|', '()', '""', '( & | ! )']) {
      expect(parseBooleanQuery(nothing)).toBeNull()
    }
  })

  it('les mots à trouver sont ceux hors négation', () => {
    expect(positiveWords(parseBooleanQuery('(commandes | avis) & !v2 "api publique"'))).toEqual([
      'commandes',
      'avis',
      'api',
      'publique',
    ])
    expect(positiveWords(parseBooleanQuery('!avis'))).toEqual([])
    expect(positiveWords(parseBooleanQuery('!(a | !b)'))).toEqual(['b'])
    expect(positiveWords(null)).toEqual([])
  })
})
