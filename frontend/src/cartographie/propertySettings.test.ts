import { describe, expect, it } from 'vitest'
import { applySettings, propertySchemaOf, settingsOf, technicalNames } from './propertySettings'

// Réglages d'une propriété dans l'Inspecteur d'un type (ticket 053d7451).
const CATS = { categories: [{ slug: 'planning', label: 'Planning' }], properties: { debut: 'planning' } }

describe('réglages d’une propriété', () => {
  it('se lisent dans le schéma : définition, contraintes, contrôle déduit, réglages non gérés', () => {
    expect(settingsOf('debut', { type: 'string', format: 'date', examples: ['2026-01-01'] }, true, 'planning')).toEqual({
      name: 'debut',
      type: 'string',
      required: true,
      format: 'date',
      display: 'text',
      category: 'planning',
      control: 'date',
      'extra:examples': ['2026-01-01'],
    })
    expect(settingsOf('liste', { type: 'array', items: { type: 'string', enum: ['a', 'b'] } }, false, undefined)).toMatchObject({
      itemType: 'string',
      itemEnum: ['a', 'b'],
      control: 'chips',
    })
    expect(settingsOf('adresse', { type: 'object', properties: { ville: { type: 'string' } } }, false, undefined).properties).toBe(1)
  })

  it('un changement de type retire les contraintes sans objet, garde les réglages non gérés', () => {
    const current = { type: 'string', maxLength: 10, enum: ['a'], default: 'a', description: 'D', 'x-note': 1 }
    expect(propertySchemaOf(current, { type: 'integer', description: 'D' })).toEqual({ type: 'integer', description: 'D', 'x-note': 1 })
    expect(propertySchemaOf({ type: 'integer', minimum: 1, default: 2 }, { type: 'number', minimum: 1, default: 2 })).toEqual({
      type: 'number',
      minimum: 1,
      default: 2,
    })
    expect(propertySchemaOf({ type: 'string' }, { type: 'array', itemType: 'string', itemEnum: ['x'] })).toEqual({
      type: 'array',
      items: { type: 'string', enum: ['x'] },
    })
  })

  it('un réglage vidé est retiré ; les autres gardent leur place', () => {
    expect(Object.keys(propertySchemaOf({ type: 'integer', minimum: 1, maximum: 5 }, { type: 'integer', maximum: 9 }))).toEqual(['type', 'maximum'])
  })

  it('renommer garde la place, le caractère requis et la catégorie ; la catégorie ne touche pas au schéma', () => {
    const model = {
      type: 'object',
      required: ['niveau', 'debut'],
      properties: { niveau: { type: 'integer' }, debut: { type: 'string' }, fin: { type: 'string' } },
    }
    const out = applySettings(model, CATS, 'debut', { name: 'debut_x', type: 'string', required: true, category: 'planning' })
    expect(out.name).toBe('debut_x')
    expect(Object.keys(out.model.properties!)).toEqual(['niveau', 'debut_x', 'fin'])
    expect(out.model.required).toEqual(['niveau', 'debut_x'])
    expect(out.cats.properties).toEqual({ debut_x: 'planning' })
    const moved = applySettings(model, CATS, 'fin', { name: 'fin', type: 'string', required: false, category: 'planning' })
    expect(moved.model).toEqual(model)
    expect(moved.cats.properties).toEqual({ debut: 'planning', fin: 'planning' })
  })

  it('ne plus être requise retire la liste vide', () => {
    const model = { type: 'object', required: ['debut'], properties: { debut: { type: 'string' } } }
    expect(applySettings(model, CATS, 'debut', { name: 'debut', type: 'string', required: false }).model.required).toBeUndefined()
  })
})

describe('technicalNames (bug 95ff4e41)', () => {
  it('« Process » devient `process`, le nom saisi passe en libellé, `required` suit', () => {
    const model = {
      type: 'object',
      properties: { nom: { type: 'string' }, Process: { type: 'string' }, 'Date de début': { type: 'string', title: 'Début' } },
      required: ['Process'],
    }
    const next = technicalNames(model)
    expect(Object.keys(next.properties as object)).toEqual(['nom', 'process', 'date_de_debut'])
    expect((next.properties as Record<string, Record<string, unknown>>).process).toEqual({ type: 'string', title: 'Process' })
    expect((next.properties as Record<string, Record<string, unknown>>).date_de_debut.title).toBe('Début')
    expect((next.properties as Record<string, Record<string, unknown>>).nom).toEqual({ type: 'string' })
    expect(next.required).toEqual(['process'])
  })

  it('laisse le nom tel quel si la forme technique est vide ou déjà prise', () => {
    const model = { properties: { process: { type: 'string' }, Process: { type: 'string' }, '9 9': { type: 'string' } } }
    expect(Object.keys(technicalNames(model).properties as object)).toEqual(['process', 'Process', '9 9'])
  })

  it('un modèle déjà conforme est rendu tel quel', () => {
    const model = { properties: { nom: { type: 'string' } } }
    expect(technicalNames(model)).toBe(model)
  })
})
