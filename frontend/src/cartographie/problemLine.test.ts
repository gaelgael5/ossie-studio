import { beforeAll, describe, expect, it } from 'vitest'
import i18n from '../i18n'
import { fileProblemLine, objectProblemLine } from './problemLine'

beforeAll(async () => {
  await i18n.changeLanguage('fr')
})

describe('lignes de problème de la cartographie', () => {
  it('un flux qui cite une opération disparue : propriété et cause en clair, sans code brut', () => {
    const line = objectProblemLine(i18n.t, {
      code: 'flow_operation_unknown',
      field: 'contrats',
      detail: 'CTR-PUSH-ORD · POST /orders',
    })
    expect(line).toBe(
      'Propriété « contrats » : l’opération « CTR-PUSH-ORD · POST /orders » n’existe dans aucune version du contrat : choisissez-en une autre ou retirez la référence',
    )
    expect(line).not.toMatch(/flow_operation_unknown|Fichier du type/)
  })

  it('un code sans libellé : repli sur le code brut, attribué au fichier de l’objet', () => {
    expect(objectProblemLine(i18n.t, { code: 'code_inconnu', field: 'x' })).toBe('Fichier de l’objet : code_inconnu x')
  })

  it('le fichier d’un type garde son repli « Fichier du type »', () => {
    expect(fileProblemLine(i18n.t, { code: 'code_inconnu', field: 'x' })).toBe('Fichier du type : code_inconnu x')
  })
})
