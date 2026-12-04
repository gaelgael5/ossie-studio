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

  it('un fichier d’un document de l’espace Documentation mène à l’écran ouvert sur ce document (ticket e00feca5)', () => {
    expect(documentPath('documentation', { path: 'architecture/guide' })).toBe('/documentation?doc=architecture%2Fguide')
    expect(documentPath('documentation', {})).toBeNull()
  })
})

describe('problemMessage (règle documentation, ticket e00feca5)', () => {
  const doc = (message_code: string, args: Record<string, string>, level = 'error'): PublicationProblem =>
    ({ level, rule: 'documentation', message_code, args }) as PublicationProblem

  it('un lien sans adresse valable est dit en clair', () => {
    expect(problemMessage(t, doc('documentation_link_url_invalid', { id: 'architecture/portail', url: 'x' }))).toBe(
      'lien « architecture/portail » : adresse non valable, elle doit commencer par http:// ou https://',
    )
  })

  it('l’original disparu d’une copie nomme la source et le document d’origine', () => {
    const gone = doc('documentation_original_missing', { id: 'lisez-moi', source: 'crm', path: 'README.md' }, 'warning')
    expect(problemMessage(t, gone)).toBe(
      'copie « lisez-moi » : le document d’origine (README.md, source « crm ») n’existe plus ; la copie reste lisible',
    )
  })

  it('chaque constat de la règle a son libellé', () => {
    const codes = [
      'documentation_link_unreadable',
      'documentation_link_title_missing',
      'documentation_link_url_invalid',
      'documentation_unreadable',
      'documentation_annex_invalid',
      'documentation_annex_orphan',
      'documentation_slug_duplicate',
      'documentation_file_unknown',
      'documentation_name_invalid',
      'documentation_directory_name_invalid',
      'documentation_directory_too_deep',
      'documentation_directory_unreadable',
      'documentation_original_missing',
    ]
    for (const code of codes) {
      expect(problemMessage(t, doc(code, { id: 'a/b', name: 'x', url: 'u', source: 's', path: 'p' })), code).not.toBe(code)
    }
  })
})
