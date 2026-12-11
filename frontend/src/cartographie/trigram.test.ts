import { describe, expect, it } from 'vitest'
import { normalizeTrigram, settledTypeTrigram, typeTrigramProblem } from './trigram'

describe('normalizeTrigram', () => {
  it('met en majuscules et retire les blancs autour', () => {
    expect(normalizeTrigram('  mdm ')).toBe('MDM')
  })

  it('ne transforme pas en trigramme valide une lettre hors A-Z', () => {
    // « ß ».toUpperCase() donne « SS » : « mß » deviendrait « MSS ».
    expect(normalizeTrigram('mß')).toBe('mß')
  })
})

// Phase 2 du trigramme des types (ticket 590b2342) : un trigramme enregistré ne change plus.
describe('trigramme d’un type figé une fois enregistré', () => {
  const types = [
    { slug: 'application', title: 'Application', trigram: 'APP' },
    { slug: 'acteur', title: 'Acteur', trigram: 'ACT' },
    { slug: 'applicatif', title: 'Applicatif', trigram: 'ACT' },
  ]
  it('figé : présent, bien formé, porté par ce seul type ; jamais à la création', () => {
    expect(settledTypeTrigram('APP', types, 'application')).toBe(true)
    expect(settledTypeTrigram('', types, 'application')).toBe(false)
    expect(settledTypeTrigram('AP1', types, 'application')).toBe(false)
    expect(settledTypeTrigram('ACT', types, 'acteur')).toBe(false) // doublon : se corrige encore
    expect(settledTypeTrigram('APP', types, null)).toBe(false)
  })
  it('un autre trigramme est refusé, le même (casse comprise) passe', () => {
    const opts = { required: true, saved: 'APP' }
    expect(typeTrigramProblem('APL', types, 'application', opts)).toEqual({ kind: 'frozen', saved: 'APP' })
    expect(typeTrigramProblem('AP1', types, 'application', opts)).toEqual({ kind: 'frozen', saved: 'APP' })
    expect(typeTrigramProblem('app', types, 'application', opts)).toBeNull()
    expect(typeTrigramProblem('', types, 'application', opts)).toEqual({ kind: 'required' })
  })
  it('un trigramme enregistré en doublon se change pour un trigramme libre', () => {
    expect(typeTrigramProblem('SVC', types, 'applicatif', { required: true, saved: 'ACT' })).toBeNull()
  })
})

// Phase 2 du trigramme des types (ticket 590b2342) : un trigramme enregistré ne change plus.
describe('trigramme d’un type figé une fois enregistré', () => {
  const types = [
    { slug: 'application', title: 'Application', trigram: 'APP' },
    { slug: 'acteur', title: 'Acteur', trigram: 'ACT' },
    { slug: 'applicatif', title: 'Applicatif', trigram: 'ACT' },
  ]
  it('figé : présent, bien formé, porté par ce seul type ; jamais à la création', () => {
    expect(settledTypeTrigram('APP', types, 'application')).toBe(true)
    expect(settledTypeTrigram('', types, 'application')).toBe(false)
    expect(settledTypeTrigram('AP1', types, 'application')).toBe(false)
    expect(settledTypeTrigram('ACT', types, 'acteur')).toBe(false) // doublon : se corrige encore
    expect(settledTypeTrigram('APP', types, null)).toBe(false)
  })
  it('un autre trigramme est refusé, le même (casse comprise) passe', () => {
    const opts = { required: true, saved: 'APP' }
    expect(typeTrigramProblem('APL', types, 'application', opts)).toEqual({ kind: 'frozen', saved: 'APP' })
    expect(typeTrigramProblem('AP1', types, 'application', opts)).toEqual({ kind: 'frozen', saved: 'APP' })
    expect(typeTrigramProblem('app', types, 'application', opts)).toBeNull()
    expect(typeTrigramProblem('', types, 'application', opts)).toEqual({ kind: 'required' })
  })
  it('un trigramme enregistré en doublon se change pour un trigramme libre', () => {
    expect(typeTrigramProblem('SVC', types, 'applicatif', { required: true, saved: 'ACT' })).toBeNull()
  })
})
