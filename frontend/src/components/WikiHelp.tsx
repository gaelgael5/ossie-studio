import { useTranslation } from 'react-i18next'
import { Icon } from './IconButton'
import { withShortcut } from './shortcuts'

// Le bouton « Aide » des éditeurs ArchiMate, BPMN et DMN (ticket 41045248, Gael : « dans
// les trois DSL, fais un bouton aide qui redirige sur la doc du wiki ») et de l'écran
// Référentiels (ticket 2557e78c), et de chaque écran de la Cartographie (ticket ba275df4). Les cours
// vivent dans le wiki GitHub du dépôt (ticket 80bfd399) : l'adresse n'est écrite qu'ici.
// Nouvel onglet : le diagramme en cours d'édition n'est pas quitté, la saisie reste.

export const WIKI_URL = 'https://github.com/gaelgael5/ossie-studio/wiki'

/** La page du wiki de chaque langage de modélisation. */
export const WIKI_PAGES = {
  archimate: 'ArchiMate-en-accéléré',
  bpmn: 'BPMN-en-accéléré',
  dmn: 'DMN-en-accéléré',
  // Écran Référentiels (ticket 2557e78c) : la liste seule, puis la fiche d'un référentiel.
  referentiels: 'Référentiels',
  referentiel: 'Fiche-référentiel',
  // Cartographie (ticket ba275df4) : une page par écran, sous-page et onglet.
  cartoTypes: 'Cartographie-Types',
  cartoTypeSummary: 'Cartographie-Type-Résumé',
  cartoTypeProperties: 'Cartographie-Type-Propriétés',
  cartoTypeRelations: 'Cartographie-Type-Relations',
  cartoTypeImports: 'Cartographie-Type-Imports',
  // Onglet « Producteurs de contenu » (epic bc81f597, ticket 28c8d16b).
  cartoTypeProducers: 'Cartographie-Type-Producteurs-de-contenu',
  cartoImportRun: 'Cartographie-Exécution-import',
  cartoObjects: 'Cartographie-Objets',
  cartoObject: 'Cartographie-Fiche-objet',
  cartoModels: 'Cartographie-Modèles',
  cartoSequences: 'Cartographie-Séquences',
  cartoProcesses: 'Cartographie-Processus',
  cartoDecisions: 'Cartographie-Décisions',
  // Écran « Personnalisation des diagrammes DMN » (ticket 78636c31).
  dmnSettings: 'Cartographie-Personnalisation-DMN',
  // Bloc Métriques de la page d'un domaine (Gael, 06/12/2026 : « A coté du bouton
  // Métrique, ajoute un bouton Aide »).
  domainMetrics: 'Domaine-Métriques',
} as const

export type WikiTopic = keyof typeof WIKI_PAGES

/** `anchor` : une section de la page, telle que GitHub la nomme (titre en minuscules,
 * espaces en tirets), par exemple « créer-un-modèle ». */
export function wikiUrl(topic: WikiTopic, anchor?: string): string {
  const page = `${WIKI_URL}/${encodeURIComponent(WIKI_PAGES[topic])}`
  return anchor ? `${page}#${encodeURIComponent(anchor)}` : page
}

/** `icon` : le bouton en icône (ticket fe227f74), son nom accessible reste « Aide » ; `shortcut`
 * s'ajoute à l'infobulle. */
export function WikiHelp({
  topic,
  anchor,
  className = 'btn',
  icon = false,
  shortcut,
}: {
  topic: WikiTopic
  anchor?: string
  className?: string
  icon?: boolean
  shortcut?: string
}) {
  const { t } = useTranslation()
  return (
    <a
      href={wikiUrl(topic, anchor)}
      target="_blank"
      rel="noopener noreferrer"
      className={icon ? 'btn btn-sm btn-icon' : className}
      aria-label={icon ? t('wikiHelp') : undefined}
      title={withShortcut(t(`wikiHelpTitle_${topic}`), shortcut)}
    >
      {icon ? <Icon name="help" /> : t('wikiHelp')}
    </a>
  )
}
