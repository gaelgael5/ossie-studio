import { describe, expect, it } from 'vitest'
import {
  fromVisual,
  keyViolation,
  labelViolation,
  modelInternal,
  modelKey,
  modelLabel,
  modelViolation,
  withLabel,
  modelTags,
  modelText,
  parseModel,
  simpleProperties,
  tagProblem,
  withInternal,
  withKey,
  withTags,
  type RefModel,
} from './modelRules'

const MODEL: RefModel = {
  title: 'Dégressifs',
  type: 'object',
  'x-key': ['pays', 'canal'],
  required: ['pays', 'canal'],
  properties: {
    pays: { type: 'string' },
    canal: { type: 'string', enum: ['web', 'magasin'] },
    reduction: { type: 'integer' },
    contact: { type: 'object', properties: { email: { type: 'string' } } },
    paliers: { type: 'array', items: { type: 'object', properties: { montant_min: { type: 'number' } } } },
  },
}

describe('règles du modèle d’un référentiel (ticket 829a86a7)', () => {
  it('YAML et modèle : aller-retour, et YAML illisible signalé', () => {
    const read = parseModel(modelText(MODEL))
    expect(read).toEqual({ ok: true, model: MODEL })
    const broken = parseModel('type: object\nproperties: [\n')
    expect(broken.ok).toBe(false)
    expect(parseModel('- a\n- b\n')).toEqual({ ok: false, message: 'object expected' })
  })

  it('seules les propriétés simples peuvent entrer dans la clé', () => {
    expect(simpleProperties(MODEL)).toEqual(['pays', 'canal', 'reduction'])
  })

  it('poser la clé la rend obligatoire, dans l’ordre donné', () => {
    const next = withKey(MODEL, ['reduction', 'pays'])
    expect(modelKey(next)).toEqual(['reduction', 'pays'])
    expect(next.required).toEqual(['pays', 'canal', 'reduction'])
  })

  it('une propriété de la clé ne peut être ni retirée, ni facultative, ni non simple', () => {
    const key = modelKey(MODEL)
    expect(keyViolation(MODEL, key)).toBeNull()
    const removed = { ...MODEL, properties: { ...MODEL.properties } }
    delete removed.properties!.canal
    expect(keyViolation(removed, key)).toEqual({ kind: 'removed', property: 'canal' })
    expect(keyViolation({ ...MODEL, required: ['pays'] }, key)).toEqual({
      kind: 'optional',
      property: 'canal',
    })
    const asObject = { ...MODEL, properties: { ...MODEL.properties, pays: { type: 'object' } } }
    expect(keyViolation(asObject, key)).toEqual({ kind: 'not_simple', property: 'pays' })
  })

  it('renommer une propriété de la clé : la clé et required suivent (bug 38bc8dc0)', () => {
    const model = {
      type: 'object',
      'x-key': ['code'],
      required: ['code'],
      properties: { code: { type: 'string', title: 'Code' } },
    }
    const visual = { type: 'object', required: ['_id'], properties: { _id: { type: 'string', title: 'Code' } } }
    const next = fromVisual(model, visual)
    expect(next['x-key']).toEqual(['_id'])
    expect(next.required).toEqual(['_id'])
    expect(keyViolation(next, modelKey(next))).toBeNull()
    // L'éditeur ne rend pas `required` : il suit quand même.
    expect(fromVisual(model, { type: 'object', properties: visual.properties }).required).toEqual(['_id'])
  })

  it('supprimer une propriété de la clé reste refusé ; renommer hors clé ne touche pas la clé', () => {
    const model = {
      type: 'object',
      'x-key': ['code'],
      required: ['code'],
      properties: { code: { type: 'string' }, nom: { type: 'string' } },
    }
    const removed = fromVisual(model, { type: 'object', required: [], properties: { nom: { type: 'string' } } })
    expect(keyViolation(removed, modelKey(removed))).toEqual({ kind: 'removed', property: 'code' })
    const other = fromVisual(model, {
      type: 'object',
      required: ['code'],
      properties: { code: { type: 'string' }, libelle: { type: 'string' } },
    })
    expect(other['x-key']).toEqual(['code'])
  })

  it('l’éditeur visuel ne perd ni la clé ni le titre', () => {
    const visual = { type: 'object', properties: MODEL.properties, required: MODEL.required }
    const next = fromVisual(MODEL, visual)
    expect(next['x-key']).toEqual(['pays', 'canal'])
    expect(next.title).toBe('Dégressifs')
  })
})

describe('tags du modèle (ticket 43478978)', () => {
  it('l’éditeur visuel garde les tags ; ajout vérifié', () => {
    const current = { type: 'object', 'x-key': ['code'], 'x-tags': ['entreprise'], properties: { code: { type: 'string' } } }
    expect(fromVisual(current, { type: 'object', properties: { code: { type: 'string' } } })['x-tags']).toEqual(['entreprise'])
    expect(withTags(current, [])['x-tags']).toBeUndefined()
    expect(modelTags(withTags(current, ['a', 'b']))).toEqual(['a', 'b'])
    expect(tagProblem(['Entreprise'], 'entreprise')).toBe('duplicate')
    expect(tagProblem([], 'x'.repeat(41))).toBe('too_long')
    expect(tagProblem([], 'contrainte')).toBeNull()
  })
})

// Ticket 46a4c5cb : l'usage interne, réglé dans son bandeau, survit à l'éditeur visuel.
describe('usage interne', () => {
  it('se pose, se retire du fichier, et survit à l’éditeur visuel', () => {
    const internal = withInternal(MODEL, true)
    expect(modelInternal(internal)).toBe(true)
    expect(internal['x-interne']).toBe(true)
    expect('x-interne' in withInternal(internal, false)).toBe(false)
    const visual = { type: 'object', required: MODEL.required, properties: MODEL.properties }
    expect(modelInternal(fromVisual(internal, visual))).toBe(true)
    expect(modelInternal(MODEL)).toBe(false)
  })
})

describe('label du référentiel (`x-label`, ticket 16802124)', () => {
  const LABELLED: RefModel = withLabel(MODEL, 'reduction')

  it('poser puis retirer le label ; « Aucun » le retire du fichier', () => {
    expect(modelLabel(LABELLED)).toBe('reduction')
    expect(modelLabel(MODEL)).toBeNull()
    expect('x-label' in withLabel(LABELLED, null)).toBe(false)
  })

  it('garde : la propriété du label ne se supprime pas et reste simple ; facultative, permis', () => {
    expect(labelViolation(LABELLED)).toBeNull()
    const removed = { ...LABELLED, properties: { ...LABELLED.properties } }
    delete removed.properties!.reduction
    expect(labelViolation(removed)).toEqual({ kind: 'label_removed', property: 'reduction' })
    const objet = { ...LABELLED, properties: { ...LABELLED.properties, reduction: { type: 'object', properties: {} } } }
    expect(labelViolation(objet)).toEqual({ kind: 'label_not_simple', property: 'reduction' })
    // `reduction` n'est pas dans `required` : un label facultatif est permis (label vide → clé).
    expect(LABELLED.required).not.toContain('reduction')
    // La clé passe d'abord.
    expect(modelViolation({ ...removed, required: ['pays'] }, modelKey(MODEL))).toEqual({ kind: 'optional', property: 'canal' })
    expect(modelViolation(removed, modelKey(MODEL))).toEqual({ kind: 'label_removed', property: 'reduction' })
  })

  it('l’éditeur visuel garde le label et le fait suivre un renommage', () => {
    const visual = { type: 'object', required: MODEL.required, properties: MODEL.properties }
    expect(modelLabel(fromVisual(LABELLED, visual))).toBe('reduction')
    const { reduction, ...others } = MODEL.properties!
    const renamed = { type: 'object', required: MODEL.required, properties: { ...others, duree: reduction } }
    expect(modelLabel(fromVisual(LABELLED, renamed))).toBe('duree')
  })
})
