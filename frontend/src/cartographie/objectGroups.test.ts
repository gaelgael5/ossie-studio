import { describe, expect, it } from 'vitest'
import type { CartoObjectSummary } from '../apiClient'
import { groupByObject } from './objectGroups'

function object(ref: string, name: string): CartoObjectSummary {
  const [type, key] = ref.split('/')
  return {
    key,
    type,
    ref,
    type_title: type,
    archimate: '',
    name,
    excerpt: '',
    properties: [],
    relations: 0,
    is_relation: false,
    source: null,
    target: null,
    path: '',
    dates: null,
    state: null,
  }
}

function relation(source: string, target: string): CartoObjectSummary {
  const key = `R-${source}-${target}`.replace(/\//g, '-')
  return { ...object(`relation/${key}`, ''), is_relation: true, source, target }
}

type Doc = { key: string; on: string | null }
const docs = (...xs: [string, string | null][]): Doc[] => xs.map(([key, on]) => ({ key, on }))
const byKey = (a: Doc, b: Doc) => a.key.localeCompare(b.key)
const shape = (groups: ReturnType<typeof groupByObject<Doc>>['groups']): unknown =>
  groups.map((g) => ({ label: g.label, items: g.items.map((d) => d.key), count: g.count, children: shape(g.children) }))

describe('Regrouper par objet rattaché', () => {
  const objects = [
    object('application/BOUTIQUE', 'Boutique en ligne'),
    object('interaction/PANIER', 'Gérer le panier'),
    object('interaction/PAIEMENT', 'Payer'),
    object('interaction/AVIS', 'Donner un avis'),
    relation('application/BOUTIQUE', 'interaction/PANIER'),
    relation('application/BOUTIQUE', 'interaction/PAIEMENT'),
  ]

  it('l’objet cible d’une relation se range sous sa source ; libellés ; non rattachées à part', () => {
    const items = docs(['SEQ-B', 'interaction/PANIER'], ['SEQ-A', 'interaction/PAIEMENT'], ['SEQ-C', 'interaction/AVIS'], ['SEQ-D', null])
    const { groups, loose } = groupByObject(items, (d) => d.on, objects, byKey)
    expect(shape(groups)).toEqual([
      {
        label: 'Boutique en ligne',
        items: [],
        count: 2,
        children: [
          { label: 'Gérer le panier', items: ['SEQ-B'], count: 1, children: [] },
          { label: 'Payer', items: ['SEQ-A'], count: 1, children: [] },
        ],
      },
      { label: 'Donner un avis', items: ['SEQ-C'], count: 1, children: [] },
    ])
    expect(loose.map((d) => d.key)).toEqual(['SEQ-D'])
  })

  it('de proche en proche ; une cible de deux sources paraît sous chacune ; une boucle s’arrête', () => {
    const more = [
      ...objects,
      object('application/CATALOGUE', 'Catalogue'),
      object('domaine/VENTE', 'Vente'),
      relation('domaine/VENTE', 'application/BOUTIQUE'),
      relation('application/CATALOGUE', 'interaction/PANIER'),
      relation('interaction/PANIER', 'domaine/VENTE'),
    ]
    const { groups } = groupByObject(docs(['SEQ-B', 'interaction/PANIER']), (d) => d.on, more, byKey)
    // PANIER → VENTE → BOUTIQUE → PANIER est une boucle ; CATALOGUE n'a pas de source : racine.
    expect(groups.map((g) => g.label)).toEqual(['Catalogue'])
    expect(shape(groups)).toEqual([
      {
        label: 'Catalogue',
        items: [],
        count: 1,
        children: [
          {
            label: 'Gérer le panier',
            items: ['SEQ-B'],
            count: 1,
            children: [],
          },
        ],
      },
    ])
  })

  it('deux sources : le même objet sous chacune', () => {
    const two = [...objects, object('application/MAGASIN', 'Magasin'), relation('application/MAGASIN', 'interaction/PANIER')]
    const { groups } = groupByObject(docs(['SEQ-B', 'interaction/PANIER']), (d) => d.on, two, byKey)
    expect(groups.map((g) => [g.label, g.children.map((c) => c.label)])).toEqual([
      ['Boutique en ligne', ['Gérer le panier']],
      ['Magasin', ['Gérer le panier']],
    ])
  })

  it('un objet inconnu se montre par sa clé', () => {
    const { groups } = groupByObject(docs(['SEQ-X', 'interaction/DISPARU']), (d) => d.on, objects, byKey)
    expect(groups.map((g) => g.label)).toEqual(['DISPARU'])
  })
})
