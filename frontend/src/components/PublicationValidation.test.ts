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

// Ticket G2 (epic 0dcc66bc) : ces codes s'affichaient bruts et bloquaient la publication.
describe('problemMessage : codes de la cartographie et de la validation qui avaient perdu leur texte', () => {
  it('la clé d’objet qui ne correspond pas au fichier est citée', () => {
    const text = problemMessage(t, carto('object_key_mismatch', { detail: 'APP-STOCK' }))
    expect(text).toContain('APP-STOCK')
    expect(text).not.toContain('object_key_mismatch')
  })

  it.each([
    ['object_misplaced', {}],
    ['object_wrong_folder', { detail: 'application' }],
    ['object_key_duplicate', { detail: 'APP-STOCK' }],
    ['relation_self', { detail: 'APP-STOCK' }],
    ['relation_endpoint_missing', {}],
    ['type_slug_invalid', { detail: 'Mauvais Slug' }],
    ['type_archimate_unknown', { detail: 'Inconnu' }],
  ])('%s a sa phrase, avec la valeur en cause', (code, args: Record<string, string>) => {
    const text = problemMessage(t, carto(code, args))
    expect(text).not.toBe(code)
    if (args.detail) expect(text).toContain(args.detail)
  })

  it.each([
    ['values_not_list', {}],
    ['import_rest_operation_invalid', { import: 'catalogue' }],
  ])('%s (hors cartographie) a sa phrase', (code, args: Record<string, string>) => {
    const text = problemMessage(t, { ...carto(code, args), rule: 'referentiel' })
    expect(text).not.toBe(code)
    if (args.import) expect(text).toContain(args.import)
  })
})

describe('problemMessage (règle qui a levé, enabler 95c13cb5)', () => {
  it('nomme la règle et l’exception, carto comprise', () => {
    const crashed = carto('rule_crashed', { rule: 'carto', detail: 'ValueError: x' })
    expect(problemMessage(t, crashed)).toBe(
      'la règle « carto » n’a pas pu lire ce fichier (ValueError: x) : corrigez sa forme dans le dépôt',
    )
    const unlocated = { ...crashed, rule: 'governance', message_code: 'rule_crashed_unlocated', args: { rule: 'governance', detail: 'TypeError: y' } }
    expect(problemMessage(t, unlocated)).toContain('« governance »')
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

  it('le manifeste d’un thème mène à son écran, un document local au thème à l’écran ouvert sur lui (ticket 12843b76)', () => {
    expect(documentPath('theme', { slug: 'parcours-client' })).toBe('/themes/parcours-client')
    expect(documentPath('theme_document', { theme: 'parcours-client', document: 'notes' })).toBe('/themes/parcours-client?doc=notes')
    expect(documentPath('theme', {})).toBeNull()
    expect(documentPath('theme_document', { theme: 'parcours-client' })).toBeNull()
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

describe('problemMessage (règle themes, ticket 12843b76)', () => {
  const theme = (message_code: string, args: Record<string, string>, level = 'warning'): PublicationProblem =>
    ({ level, rule: 'themes', message_code, args }) as PublicationProblem

  it('une référence cassée nomme le thème, le genre de l’élément et son identité', () => {
    const broken = theme('theme_reference_broken', { slug: 'atelier-facturation', type: 'carto_objet', id: 'application/APP-FACTURATION' })
    expect(problemMessage(t, broken)).toBe(
      'thème « atelier-facturation » : la référence vers l’objet de la cartographie « application/APP-FACTURATION » est cassée, cet élément n’existe plus (supprimé, déplacé ou renommé) ; retirez-la du thème',
    )
    const moved = theme('theme_reference_broken', { slug: 'atelier', type: 'documentation', id: 'architecture/guide' })
    expect(problemMessage(t, moved)).toContain('la référence vers le document « architecture/guide » est cassée')
  })

  it('chaque genre d’élément référencé a son nom', () => {
    for (const type of ['carto_objet', 'carto_modele', 'sequence', 'processus', 'decision', 'documentation']) {
      const message = problemMessage(t, theme('theme_reference_broken', { slug: 's', type, id: 'x' }))
      expect(message, type).not.toContain('validation_theme_kind_')
      expect(message, type).toMatch(/la référence vers (l’|le |la )[^«$]+ « x » est cassée/)
    }
  })

  it('un manifeste sans libellé est dit en clair', () => {
    expect(problemMessage(t, theme('theme_label_missing', { slug: 'atelier' }, 'error'))).toBe(
      'thème « atelier » : libellé manquant ; renommez le thème',
    )
  })

  it('chaque constat de la règle a son libellé', () => {
    const codes = [
      'theme_reference_broken',
      'theme_reference_type_unknown',
      'theme_reference_id_invalid',
      'theme_reference_duplicate',
      'theme_unreadable',
      'theme_label_missing',
      'theme_references_invalid',
      'theme_manifest_missing',
      'theme_slug_invalid',
      'theme_file_unknown',
      'theme_directory_unsupported',
      'theme_document_unsupported',
      'theme_document_name_invalid',
      'theme_document_unreadable',
    ]
    for (const code of codes) {
      const args = { slug: 'atelier', type: 'sequence', id: 'SEQ-1', name: 'x', document: 'd', nature: 'link' }
      expect(problemMessage(t, theme(code, args)), code).not.toBe(code)
    }
  })
})

describe('problemMessage (règle referentiel, ticket 6ee89aff)', () => {
  const ref = (message_code: string, args: Record<string, string>): PublicationProblem =>
    ({ level: 'error', rule: 'referentiel', message_code, args }) as PublicationProblem

  it('une valeur absente du référentiel visé nomme la valeur, le chemin et le référentiel visé', () => {
    const absent = ref('value_referentiel_absent', { where: 'Clients › C01 › Subscriptions[1] › Plan', value: 'Flex', target: 'Prestations' })
    expect(problemMessage(t, absent)).toBe(
      'Clients › C01 › Subscriptions[1] › Plan : la valeur « Flex » est absente du référentiel Prestations ; choisissez une valeur de Prestations ou rajoutez-la à Prestations',
    )
  })

  it('un modèle qui vise un référentiel absent nomme le référentiel, le champ et la cible', () => {
    const unknown = ref('constraint_target_unknown', { referentiel: 'Clients', where: 'Subscriptions[] › Plan', target: 'fantome' })
    expect(problemMessage(t, unknown)).toBe(
      'référentiel Clients, champ Subscriptions[] › Plan : le référentiel visé « fantome » n’existe pas ou est illisible ; corrigez la contrainte du champ',
    )
  })

  it('chaque problème de contrainte a son libellé', () => {
    for (const code of ['constraint_target_composite', 'constraint_type_mismatch']) {
      expect(problemMessage(t, ref(code, { referentiel: 'R', where: 'w', target: 't', kind: 'integer' })), code).not.toBe(code)
    }
  })
})
