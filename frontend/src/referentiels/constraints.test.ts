import { describe, expect, it } from 'vitest'
import type { RefModel } from './modelRules'
import { constraintAtField, fieldPath, ownChoices, withChoices, withConstraint } from './constraints'

// Ticket f3363062 : les règles d'écran d'un champ contraint par un référentiel.

const EQUIPES: RefModel = {
  title: 'Équipes',
  type: 'object',
  'x-key': ['code'],
  'x-label': 'nom',
  required: ['code'],
  properties: { code: { type: 'string' }, nom: { type: 'string' }, parent: { type: 'string', 'x-referentiel': 'equipes' } },
}
const absent = (value: string, referentiel: string) => `${value} hors de ${referentiel}`

describe('contrainte d’un champ (ticket f3363062)', () => {
  it('un référentiel qui se vise lui-même : ses valeurs, celles en attente comprises (critère 9)', () => {
    const own = ownChoices(EQUIPES, [{ code: 'DSI', nom: 'Direction SI' }, { code: 'ETUDES' }])
    expect(own.items).toEqual([
      { key: 'DSI', label: 'Direction SI' },
      { key: 'ETUDES', label: null },
    ])
    const entry = withChoices(EQUIPES, { equipes: own }, [], absent)
    expect(entry.properties?.parent).toMatchObject({ enum: ['DSI', 'ETUDES'], 'x-labels': { DSI: 'Direction SI', ETUDES: 'ETUDES' } })
    // Le modèle d'origine n'est pas touché : c'est lui qui est enregistré.
    expect(EQUIPES.properties?.parent).toEqual({ type: 'string', 'x-referentiel': 'equipes' })
  })

  it('deux labels identiques se distinguent par la clé ; une valeur gardée absente est marquée', () => {
    const choices = {
      equipes: {
        title: 'Équipes',
        labelled: true,
        error: null,
        items: [
          { key: 'A', label: 'Études' },
          { key: 'B', label: 'Études' },
        ],
      },
    }
    const entry = withChoices(EQUIPES, choices, [{ code: 'X', parent: 'Z' }], absent)
    expect(entry.properties?.parent).toMatchObject({
      enum: ['A', 'B', 'Z'],
      'x-labels': { A: 'Études (A)', B: 'Études (B)', Z: 'Z hors de Équipes' },
    })
  })

  it('un référentiel visé illisible : saisie libre (le serveur ne vérifie rien contre lui)', () => {
    const entry = withChoices(EQUIPES, { equipes: { title: 'x', labelled: false, error: 'constraint_target_unknown', items: [] } }, [], absent)
    expect(entry.properties?.parent).toEqual({ type: 'string', 'x-referentiel': 'equipes' })
  })

  it('chemins : la carte d’un tableau mène à ses éléments ; poser et retirer la contrainte', () => {
    const model: RefModel = {
      type: 'object',
      properties: { Subscriptions: { type: 'array', items: { type: 'object', properties: { Plan: { type: 'string' } } } } },
    }
    expect(fieldPath(model, ['Subscriptions', 'Plan'])).toEqual(['Subscriptions', '[]', 'Plan'])
    expect(fieldPath(model, ['Subscriptions', 'Fantome'])).toBeNull()
    const set = withConstraint(model, ['Subscriptions', '[]', 'Plan'], 'prestations')
    expect(constraintAtField(set, 'Subscriptions[3] › Plan')).toBe('prestations')
    expect(constraintAtField(withConstraint(set, ['Subscriptions', '[]', 'Plan'], null), 'Subscriptions[3] › Plan')).toBeNull()
  })
})
