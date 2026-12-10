import { describe, expect, it } from 'vitest'
import { normalizeTrigram, trigramHolder, trigramProblem } from './trigram'

const objects = [
  { ref: 'application/APP-MDM', key: 'APP-MDM', name: 'Référentiel MDM', type_title: 'Application', trigram: 'MDM' },
  { ref: 'processus/PRC-VENTE', key: 'PRC-VENTE', name: 'Vente', type_title: 'Processus', trigram: '' },
]

describe('normalizeTrigram', () => {
  it('met en majuscules et retire les blancs autour', () => {
    expect(normalizeTrigram('  mdm ')).toBe('MDM')
  })

  it('ne transforme pas en trigramme valide une lettre hors A-Z', () => {
    // « ß ».toUpperCase() donne « SS » : « mß » deviendrait « MSS ».
    expect(normalizeTrigram('mß')).toBe('mß')
  })
})

describe('trigramProblem', () => {
  it('accepte un champ vide (facultatif dans ce lot)', () => {
    expect(trigramProblem('', objects, null)).toBeNull()
  })

  it.each(['MD', 'MDMX', 'M1M', 'MDÉ', 'mß'])('refuse « %s » par la forme', (given) => {
    expect(trigramProblem(given, objects, null)).toEqual({ kind: 'format' })
  })

  it('refuse un trigramme porté par un autre objet en le nommant', () => {
    expect(trigramProblem('mdm', objects, 'processus/PRC-VENTE')).toEqual({ kind: 'taken', holder: objects[0] })
  })

  it('accepte de remettre son propre trigramme', () => {
    expect(trigramProblem('MDM', objects, 'application/APP-MDM')).toBeNull()
  })
})

describe('trigramHolder', () => {
  it('ne trouve rien pour un trigramme libre', () => {
    expect(trigramHolder('CRM', objects, null)).toBeUndefined()
  })
})
