import { describe, expect, it } from 'vitest'
import type { ContratFilesColumn } from '../apiClient'
import { readSchemaColumns, type SchemaReading } from './schemaColumns'

// Importer des colonnes depuis un schéma (Gael, 14/12/2026). Exemple inventé : le livre
// d'une librairie en ligne, écrit comme un schéma de la collecte (YAML, clés triées).

const TYPES = ['texte', 'entier', 'decimal', 'date', 'date-heure', 'booleen']

function column(name: string, extra: Partial<ContratFilesColumn> = {}): ContratFilesColumn {
  return { name, type: 'texte', length: null, format: '', example: '', description: '', obligation: 'facultative', list_key: '', multiple: null, ...extra }
}

function reading(text: string, existing: string[] = []): SchemaReading {
  const read = readSchemaColumns(text, { existing, columnTypes: TYPES })
  if (!read.ok) throw new Error(`lecture refusée : ${read.error} ${read.detail}`)
  return read.reading
}

const LIVRE = `$id: librairie.livre.schema.yaml
properties:
  auteur:
    $ref: librairie.auteur.schema.yaml
  chapitres:
    items:
      type: string
    type: array
  disponible:
    type: boolean
  editeur:
    properties:
      nom:
        type: string
    type: object
  etat:
    enum:
    - neuf
    - occasion
    type: string
  id:
    format: uuid
    type: string
  isbn:
    description: |
      Numéro ISBN-13.
    examples:
    - '9780000000002'
    maxLength: 13
    pattern: ^[0-9]{13}$
    type: string
  pages:
    format: int32
    type: integer
  parution:
    format: date
    type: string
  prix:
    format: double
    type: number
  reliure:
    x-unresolved-type: ReliureExterne
  stock_mis_a_jour:
    format: date-time
    type: string
required:
- id
- isbn
- prix
title: Livre
type: object
x-visibility: public
`

describe('readSchemaColumns', () => {
  it('un schéma de la collecte : une colonne par propriété simple, le reste dit pourquoi', () => {
    const r = reading(LIVRE)
    expect(r.columns).toEqual([
      column('disponible', { type: 'booleen' }),
      column('etat'),
      column('id', { format: 'uuid', obligation: 'obligatoire' }),
      column('isbn', { length: 13, format: '^[0-9]{13}$', example: '9780000000002', description: 'Numéro ISBN-13.', obligation: 'obligatoire' }),
      column('pages', { type: 'entier' }),
      column('parution', { type: 'date' }),
      column('prix', { type: 'decimal', obligation: 'obligatoire' }),
      column('stock_mis_a_jour', { type: 'date-heure' }),
    ])
    expect(r.skipped).toEqual([
      { name: 'auteur', reason: 'reference', detail: 'librairie.auteur.schema.yaml' },
      { name: 'chapitres', reason: 'list', detail: '' },
      { name: 'editeur', reason: 'object', detail: '' },
      { name: 'reliure', reason: 'reference', detail: 'ReliureExterne' },
    ])
    // Les valeurs permises ne sont pas perdues en silence.
    expect(r.enums).toEqual([{ name: 'etat', values: ['neuf', 'occasion'] }])
    expect(r.inherited).toEqual([])
  })

  it('JSON aussi, dans l’ordre du document ; les variantes nulles sont retirées', () => {
    const r = reading(
      JSON.stringify({
        type: 'object',
        required: ['code'],
        properties: {
          code: { type: 'string', example: 'A1' },
          remise: { type: ['number', 'null'] },
          note: { anyOf: [{ type: 'integer' }, { type: 'null' }], description: 'Sur 5.' },
          libelle: { allOf: [{ type: 'string', maxLength: 80 }], description: 'Le libellé.' },
          valeur: { oneOf: [{ type: 'string' }, { type: 'integer' }] },
          mixte: { type: ['string', 'integer'] },
          libre: {},
        },
      }),
    )
    expect(r.columns).toEqual([
      column('code', { example: 'A1', obligation: 'obligatoire' }),
      column('remise', { type: 'decimal' }),
      column('note', { type: 'entier', description: 'Sur 5.' }),
      column('libelle', { length: 80, description: 'Le libellé.' }),
    ])
    expect(r.skipped).toEqual([
      { name: 'valeur', reason: 'ambiguous', detail: 'string, integer' },
      { name: 'mixte', reason: 'ambiguous', detail: 'string, integer' },
      { name: 'libre', reason: 'untyped', detail: '' },
    ])
  })

  it('héritage : les propriétés en ligne sont lues, le parent est signalé', () => {
    const r = reading(`allOf:
- $ref: librairie.article.schema.yaml
- properties:
    format_poche:
      type: boolean
  required: [format_poche]
properties:
  collection:
    type: string
`)
    expect(r.columns.map((c) => [c.name, c.obligation])).toEqual([
      ['format_poche', 'obligatoire'],
      ['collection', 'facultative'],
    ])
    expect(r.inherited).toEqual(['librairie.article.schema.yaml'])
  })

  it('une liste d’objets : les colonnes de ses éléments', () => {
    const r = reading('type: array\nitems:\n  properties:\n    ligne: {type: integer}\n  required: [ligne]\n')
    expect(r.columns).toEqual([column('ligne', { type: 'entier', obligation: 'obligatoire' })])
  })

  it('une énumération sans type prend celui de ses valeurs', () => {
    const r = reading('properties:\n  sens: {enum: [entree, sortie]}\n  niveau: {enum: [1, 2, 3]}\n  melange: {enum: [1, a]}\n')
    expect(r.columns.map((c) => [c.name, c.type])).toEqual([
      ['sens', 'texte'],
      ['niveau', 'entier'],
    ])
    expect(r.skipped).toEqual([{ name: 'melange', reason: 'untyped', detail: '' }])
    expect(r.enums).toEqual([
      { name: 'sens', values: ['entree', 'sortie'] },
      { name: 'niveau', values: ['1', '2', '3'] },
    ])
  })

  it('une colonne déjà dans le fichier n’est pas importée une deuxième fois', () => {
    const r = reading('properties:\n  isbn: {type: string}\n  titre: {type: string}\n', ['isbn'])
    expect(r.columns.map((c) => c.name)).toEqual(['titre'])
    expect(r.skipped).toEqual([{ name: 'isbn', reason: 'name_taken', detail: '' }])
  })

  it('texte illisible, pas un objet, pas de propriété : refusé avec la raison', () => {
    const options = { existing: [], columnTypes: TYPES }
    const broken = readSchemaColumns('properties:\n  a: {type: string\n', options)
    expect(broken.ok).toBe(false)
    expect(!broken.ok && broken.error).toBe('unreadable')
    expect(!broken.ok && broken.detail).not.toBe('')
    expect(readSchemaColumns('- a\n- b\n', options)).toEqual({ ok: false, error: 'not_object', detail: '' })
    expect(readSchemaColumns('title: Vide\ntype: object\n', options)).toEqual({ ok: false, error: 'no_properties', detail: '' })
  })
})
