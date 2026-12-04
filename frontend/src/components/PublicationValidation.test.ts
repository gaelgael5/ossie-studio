import { describe, expect, it } from 'vitest'
import i18n from '../i18n'
import { documentPath, problemMessage } from './PublicationValidation'
import type { PublicationProblem } from '../apiClient'

const t = i18n.t.bind(i18n)

const carto = (message_code: string, args: Record<string, string>): PublicationProblem =>
  ({ level: 'error', rule: 'carto', message_code, args }) as PublicationProblem

describe('problemMessage (règle carto)', () => {
  it('un problème de modèle nomme la valeur en cause, précédé de sa place (ticket 8b97e443)', () => {
    expect(problemMessage(t, carto('model_node_not_retained', { detail: 'N6', field: 'vues[0].noeuds[3].element' }))).toBe(
      'vues[0].noeuds[3].element · nœud dont l’élément n’est pas gardé dans le modèle (N6)',
    )
  })

  it('un code sans message reste lisible tel quel', () => {
    expect(problemMessage(t, carto('code_inconnu', {}))).toBe('code_inconnu')
  })
})

describe('documentPath', () => {
  it('le diagramme ou l’annexe d’une séquence mène à la page de la séquence (ticket b81d7bf6)', () => {
    expect(documentPath('sequence', { key: 'SEQ-COMMANDE' })).toBe('/cartographie/sequences/SEQ-COMMANDE')
    expect(documentPath('sequence', {})).toBeNull()
  })
})
