import { describe, expect, it } from 'vitest'
import type { RawContractObject, RawContractOperation } from '../apiClient'
import {
  CONTRACT_GLYPHS,
  FULL_CONTRACT_NAMES,
  buildBodyGraph,
  buildModelGraph,
  buildOperationGraph,
  enumChoices,
  fullContractName,
  isContractSelection,
  needsModel,
  operationObjects,
} from './RawContractPage'

describe('copies intégrales Avro (ticket a4aa2865)', () => {
  it('reconnaît les copies d’un schéma .avsc et d’un protocole .avpr', () => {
    expect(fullContractName('schemas/commande.contrat.full.avro.avsc')).toBe('contrat.full.avro.avsc')
    expect(fullContractName('protocole/contrat.full.avro.avpr')).toBe('contrat.full.avro.avpr')
    expect(isContractSelection('protocole/contrat.full.avro.avpr')).toBe(true)
    expect(isContractSelection('schemas/commande.avsc')).toBe(false)
    const avro = FULL_CONTRACT_NAMES.filter((n) => n.format === 'avro').map((n) => n.name)
    expect(avro).toEqual(['contrat.full.avro.avsc', 'contrat.full.avro.avpr'])
    expect(CONTRACT_GLYPHS.avro).toBe('AVRO')
  })
})

const labels = {
  body: 'envoyé',
  response: (c: string) => `code ${c}`,
  fields: (n: number) => `${n} champ(s)`,
  title: (name: string) => (name.startsWith('~body') ? 'Le paquet envoyé' : name),
}

const obj = (name: string, refs: string[]): RawContractObject => ({
  name,
  file: '',
  description: '',
  shape: { kind: 'object', fields: refs },
  extends: [],
  properties: refs.map((r) => ({
    name: `vers${r}`,
    required: false,
    description: '',
    schema: { kind: 'ref', name: r, file: '' },
  })),
})

const op = (body: boolean): RawContractOperation => ({
  method: 'GET',
  path: '/a',
  summary: '',
  description: '',
  operation_id: '',
  tags: [],
  deprecated: false,
  parameters: [],
  body: body
    ? { required: true, description: '', schema: { kind: 'list', of: { kind: 'ref', name: 'B', file: '' } } }
    : null,
  responses: [{ code: '200', description: '', schema: { kind: 'ref', name: 'A', file: '' } }],
})

describe('buildOperationGraph (ticket 82686dc0)', () => {
  it('référence circulaire : chaque objet une seule fois, même en profondeur 3', () => {
    const g = buildOperationGraph(op(false), { A: obj('A', ['B']), B: obj('B', ['A']) }, 3, labels)
    const ids = g.nodes.map((n) => n.id)
    expect(ids).toEqual(['op', 'resp:200', 'obj:A', 'obj:B'])
    expect(new Set(ids).size).toBe(ids.length)
    expect(g.edges).toContainEqual({ from: 'obj:A', to: 'obj:B', label: 'versB · 1' })
  })

  it('sans corps : rien à gauche ; avec un corps en liste : l’objet à gauche, cardinalité n', () => {
    const without = buildOperationGraph(op(false), {}, 1, labels)
    expect(without.nodes.some((n) => n.level < 0)).toBe(false)
    const withBody = buildOperationGraph(op(true), { B: obj('B', []) }, 1, labels)
    expect(withBody.nodes.find((n) => n.id === 'obj:B')?.level).toBe(-1)
    expect(withBody.edges).toContainEqual({ from: 'obj:B', to: 'op', label: 'envoyé · n' })
  })

  it('profondeur 0 : seulement les objets donnés et reçus directement', () => {
    const g = buildOperationGraph(op(false), { A: obj('A', ['B']), B: obj('B', []) }, 0, labels)
    expect(g.nodes.map((n) => n.id)).not.toContain('obj:B')
  })
})

describe('corps décrit en ligne (ticket c62f94e9)', () => {
  // Contrat réel : le corps est un objet en ligne { transactions: [Transaction] }.
  const inlineOp: RawContractOperation = {
    ...op(false),
    method: 'POST',
    body: {
      required: true,
      description: '',
      schema: { kind: 'object', fields: ['transactions'] },
      inline: { key: '~body:0', card: '1' },
    },
  }
  const schemas: Record<string, RawContractObject> = {
    '~body:0': {
      ...obj('~body:0', []),
      inline: 'body',
      properties: [
        {
          name: 'transactions',
          required: true,
          description: '',
          schema: { kind: 'list', of: { kind: 'ref', name: 'T', file: '' } },
        },
      ],
    },
    T: obj('T', ['A']),
    A: obj('A', ['T']),
  }

  it('le graphe de l’action montre le paquet envoyé à gauche', () => {
    const g = buildOperationGraph(inlineOp, schemas, 0, labels)
    const body = g.nodes.find((n) => n.id === 'obj:~body:0')
    expect(body?.level).toBe(-1)
    expect(body?.title).toBe('Le paquet envoyé')
  })

  it('graphe du corps : seuls les objets dépliés montrent leurs items de droite', () => {
    const replié = buildBodyGraph(inlineOp, schemas, new Set(['~body:0']), labels)
    expect(replié.nodes.map((n) => [n.id, n.level, n.mark])).toEqual([
      ['obj:~body:0', 0, '▾'],
      ['obj:T', 1, '▸'],
    ])
    expect(replié.edges).toContainEqual({ from: 'obj:~body:0', to: 'obj:T', label: 'transactions · n' })
    // T déplié : A apparaît ; A cite T (circulaire) : T n'est pas dupliqué.
    const déplié = buildBodyGraph(inlineOp, schemas, new Set(['~body:0', 'T', 'A']), labels)
    expect(déplié.nodes.map((n) => n.id)).toEqual(['obj:~body:0', 'obj:T', 'obj:A'])
    // Le paquet replié masque tout ce qui n'était visible que par lui.
    expect(buildBodyGraph(inlineOp, schemas, new Set(['T', 'A']), labels).nodes.map((n) => n.id)).toEqual([
      'obj:~body:0',
    ])
  })

  it('sans corps : graphe du corps vide', () => {
    expect(buildBodyGraph(op(false), schemas, new Set(), labels).nodes).toEqual([])
  })
})

describe('modèle porté par un objet cliqué (ticket c62f94e9)', () => {
  it('Transaction porte son modèle : racine T, ses objets dépliés', () => {
    const schemas = { T: obj('T', ['A', 'B']), A: obj('A', []), B: obj('B', []) }
    const g = buildModelGraph([{ name: 'T', card: '1' }], schemas, new Set(['T']), labels)
    expect(g.nodes.map((n) => [n.id, n.level])).toEqual([
      ['obj:T', 0],
      ['obj:A', 1],
      ['obj:B', 1],
    ])
  })
})

describe('liste décrite sur place et son item (ticket 21566af3)', () => {
  const ref = (name: string) => ({ kind: 'ref' as const, name, file: '' })
  const schemas: Record<string, RawContractObject> = {
    R: {
      ...obj('R', []),
      properties: [{ name: 'orders', required: false, description: '', schema: ref('~R/orders') }],
    },
    '~R/orders': {
      ...obj('~R/orders', []),
      inline: 'list',
      title: 'orders',
      properties: [
        {
          name: 'item',
          required: true,
          description: '',
          schema: { kind: 'list', of: ref('~R/orders/item') },
        },
      ],
    },
    '~R/orders/item': { ...obj('~R/orders/item', []), inline: 'object', title: 'item' },
  }
  const withTitles = { ...labels, title: (n: string) => schemas[n]?.title ?? n, list: 'liste' }

  it('R → orders (liste) → item, en dépliant', () => {
    const g = buildModelGraph([{ name: 'R', card: '1' }], schemas, new Set(['R', '~R/orders']), withTitles)
    expect(g.nodes.map((n) => [n.title, n.level, n.sub, n.tone])).toEqual([
      ['R', 0, '1 champ(s)', ''],
      ['orders', 1, 'liste', 'list'],
      ['item', 2, '0 champ(s)', ''],
    ])
    expect(g.edges).toContainEqual({ from: 'obj:~R/orders', to: 'obj:~R/orders/item', label: 'item · n' })
  })
})

describe('chemin des informations, énumérations, type simple (ticket 407d6b87)', () => {
  // Livre (envoyé) cite Auteur et Format ; Format est une énumération ; Auteur cite Pays.
  const format: RawContractObject = {
    ...obj('Format', []),
    shape: { kind: 'type', type: 'string', enum: ['Poche', 'Broche'] },
  }
  const schemas: Record<string, RawContractObject> = {
    Livre: obj('Livre', ['Auteur', 'Format']),
    Auteur: obj('Auteur', ['Pays']),
    Pays: { ...obj('Pays', []), properties: [{ name: 'nom', required: false, description: '', schema: { kind: 'type', type: 'string' } }] },
    Format: format,
    Recu: obj('Recu', ['Format']),
  }
  const send: RawContractOperation = {
    ...op(false),
    method: 'POST',
    body: { required: true, description: '', schema: { kind: 'ref', name: 'Livre', file: '' } },
    responses: [{ code: '201', description: '', schema: { kind: 'ref', name: 'Recu', file: '' } }],
  }

  it('le corps n’est pas déplié vers la gauche, quelle que soit la profondeur ; les réponses le sont', () => {
    const g = buildOperationGraph(send, schemas, 3, labels)
    const ids = g.nodes.map((n) => n.id)
    expect(ids).toContain('obj:Livre')
    expect(ids).not.toContain('obj:Auteur')
    expect(ids).not.toContain('obj:Pays')
    expect(g.nodes.filter((n) => n.level < 0).map((n) => n.id)).toEqual(['obj:Livre'])
    // À droite, Recu cite Format : déplié.
    expect(g.nodes.find((n) => n.id === 'obj:Format')?.level).toBe(3)
  })

  it('les objets de l’action comptent ce que cite le corps, de proche en proche', () => {
    expect([...operationObjects(send, schemas, 0, labels)].sort()).toEqual(['Auteur', 'Format', 'Livre', 'Pays', 'Recu'])
  })

  it('une énumération : ses choix (du serveur, sinon de la forme) et son dessin', () => {
    expect(enumChoices(format)).toEqual([{ name: 'Poche' }, { name: 'Broche' }])
    const all = { ...format, choices: [{ name: 'Poche', value: 1 }, { name: 'Broche' }, { name: 'Relie' }] }
    expect(enumChoices(all).map((c) => c.name)).toEqual(['Poche', 'Broche', 'Relie'])
    expect(enumChoices(schemas.Livre)).toEqual([])
    expect(enumChoices(undefined)).toEqual([])
    const g = buildModelGraph([{ name: 'Livre', card: '1' }], { ...schemas, Format: all }, new Set(['Livre']), {
      ...labels,
      choices: (n: number) => `${n} choix`,
    })
    const node = g.nodes.find((n) => n.id === 'obj:Format')
    expect(node?.tone).toBe('enum')
    expect(node?.sub).toBe('3 choix')
    expect(g.nodes.find((n) => n.id === 'obj:Auteur')?.tone).toBe('')
  })

  it('un modèle n’est utile que s’il montre une structure', () => {
    // Recu ne cite qu'une énumération : pas de modèle.
    expect(needsModel([{ name: 'Recu', card: '1' }], schemas)).toBe(false)
    // Livre cite Auteur, qui a une propriété : modèle.
    expect(needsModel([{ name: 'Livre', card: '1' }], schemas)).toBe(true)
    // Pays : propriétés simples seulement.
    expect(needsModel([{ name: 'Pays', card: '1' }], schemas)).toBe(false)
    // Plusieurs racines (un choix entre objets) : modèle.
    expect(needsModel([{ name: 'Pays', card: '1' }, { name: 'Recu', card: '1' }], schemas)).toBe(true)
    expect(needsModel([], schemas)).toBe(false)
  })
})
