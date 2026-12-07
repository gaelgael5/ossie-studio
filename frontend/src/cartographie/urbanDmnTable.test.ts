import { describe, expect, it } from 'vitest'
import { tableTarget } from './urbanDmn'
import type { DmnDecisionEntry, DmnSelectedElement } from './urbanDmn'

// Ce que fait « Table » selon la sélection et les décisions du modèle (tickets a82fa90f et
// f797b23c).
const entry = (elementId: string, nom: string, aTable = true): DmnDecisionEntry => ({ elementId, nom, aTable })
const selected = (elementId: string, nom: string, nature = 'decision'): DmnSelectedElement => ({ elementId, nature, nom })
const TARIF = entry('D_T', 'Tarif')
const ELIGIBILITE = entry('D_E', 'Éligibilité', false)
const REMISE = entry('D_R', 'Remise')

describe('tableTarget', () => {
  it('une décision sélectionnée : sa table', () => {
    expect(tableTarget([selected('D_T', 'Tarif')], [TARIF, REMISE])).toEqual({ kind: 'open', decisionId: 'D_T' })
  })

  it('plusieurs décisions sélectionnées : la question ne porte que sur elles, avec leur repère de table', () => {
    expect(tableTarget([selected('D_E', 'Éligibilité'), selected('I', 'Client', 'inputData'), selected('D_T', 'Tarif')], [TARIF, ELIGIBILITE, REMISE])).toEqual({
      kind: 'choose',
      among: 'selection',
      decisions: [ELIGIBILITE, TARIF],
    })
  })

  it('aucune décision sélectionnée parmi plusieurs : toutes celles du modèle, dans son ordre', () => {
    expect(tableTarget([selected('I', 'Client', 'inputData')], [TARIF, ELIGIBILITE, REMISE])).toEqual({
      kind: 'choose',
      among: 'model',
      decisions: [TARIF, ELIGIBILITE, REMISE],
    })
  })

  it('une seule décision dans le modèle : sa table, sans question', () => {
    expect(tableTarget([], [REMISE])).toEqual({ kind: 'open', decisionId: 'D_R' })
  })

  it('aucune décision : rien', () => {
    expect(tableTarget([], [])).toEqual({ kind: 'none' })
  })

  it('décisions illisibles : ouverture sans id (repli)', () => {
    expect(tableTarget([], null)).toEqual({ kind: 'open' })
  })
})
