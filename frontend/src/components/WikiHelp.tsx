import { useTranslation } from 'react-i18next'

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
  cartoImportRun: 'Cartographie-Exécution-import',
  cartoObjects: 'Cartographie-Objets',
  cartoObject: 'Cartographie-Fiche-objet',
  cartoModels: 'Cartographie-Modèles',
  cartoProcesses: 'Cartographie-Processus',
  cartoDecisions: 'Cartographie-Décisions',
} as const

export type WikiTopic = keyof typeof WIKI_PAGES

export function wikiUrl(topic: WikiTopic): string {
  return `${WIKI_URL}/${encodeURIComponent(WIKI_PAGES[topic])}`
}

export function WikiHelp({ topic, className = 'btn' }: { topic: WikiTopic; className?: string }) {
  const { t } = useTranslation()
  return (
    <a
      href={wikiUrl(topic)}
      target="_blank"
      rel="noopener noreferrer"
      className={className}
      title={t(`wikiHelpTitle_${topic}`)}
    >
      {t('wikiHelp')}
    </a>
  )
}
