import type { NavItem } from './settingsNav'

/** Un bloc du menu principal : un menu déroulant qui regroupe des items. */
export interface NavGroup {
  key: string
  items: NavItem[]
}

export type NavEntry = NavItem | NavGroup

export const isGroup = (entry: NavEntry): entry is NavGroup => 'items' in entry

// Menu principal, calqué sur les maquettes.
export const MAIN_NAV: NavEntry[] = [
  // « Espaces » n'est plus au menu : on y accède par les réglages (Gael, 08/12/2026).
  // Premier du menu (Gael, epic « Référentiels »).
  { key: 'navReferentiels', to: '/referentiels', capability: 'referentiels:read', prefix: '/referentiels' },
  // Définitions d'entreprise (epic b4ec4298, ticket 2b3be079) : une entrée propre, au
  // même niveau que Référentiels, Cartographie et Contrats ; juste après « Référentiels »
  // (Gael, 03/12/2026 : « passe le menu Définitions après le menu référentiels »).
  { key: 'navDefinitions', to: '/definitions', capability: 'definitions:read', prefix: '/definitions' },
  // Après « Référentiels » (Gael, 01/12/2026 : « passe le menu cartographie après
  // le menu Référentiels »), puis « Définitions » intercalé le 03/12/2026.
  // Des écrans indépendants sous « Cartographie ▾ » (ticket 1bea81d8, Gael).
  {
    key: 'navCartographie',
    items: [
      { key: 'cartoTabTypes', to: '/cartographie/types', capability: 'cartographie:read', prefix: '/cartographie/types' },
      { key: 'cartoTabObjects', to: '/cartographie/objets', capability: 'cartographie:read', prefix: '/cartographie/objets' },
      // « Liaisons » (ticket 12fd37ad) n'est plus au menu : un bouton de la liste des types y
      // mène (Gael, 03/12/2026).
      // « Diagrammes » à l'écran, et non « Modèles » : ce mot nomme déjà les domaines de données
      // de la barre (Gael, 26/12/2026, ticket 0e6783c4). Un élément de la liste reste un modèle.
      { key: 'cartoTabModels', to: '/cartographie/modeles', capability: 'cartographie:read', prefix: '/cartographie/modeles' },
      // Les diagrammes de séquence, juste après les modèles (epic « Cartographie —
      // diagrammes de séquence »).
      { key: 'cartoTabSequences', to: '/cartographie/sequences', capability: 'cartographie:read', prefix: '/cartographie/sequences' },
      // Les processus BPMN (epic « Cartographie — processus BPMN », Gael).
      { key: 'cartoTabProcesses', to: '/cartographie/processus', capability: 'cartographie:read', prefix: '/cartographie/processus' },
      // Les décisions DMN, après les processus (epic « Cartographie — décisions DMN »).
      { key: 'cartoTabDecisions', to: '/cartographie/decisions', capability: 'cartographie:read', prefix: '/cartographie/decisions' },
      // Thèmes (epic « Thèmes », ticket eae7f3df) : des répertoires thématiques de raccourcis
      // vers la cartographie et la documentation. Sous « Cartographie », pas au menu du haut
      // (Gael, 04/12/2026 : « il fallait l'ajouter dans Cartographie »).
      { key: 'navThemes', to: '/themes', capability: 'themes:read', prefix: '/themes' },
    ],
  },
  // Bloc « Collecte » : les sources et leur curation (Gael).
  {
    key: 'navCollectGroup',
    items: [
      { key: 'navSources', to: '/sources', capability: 'sources:read', prefix: '/sources' },
      // Ticket 5f34499f (Gael, 15/12/2026) : après « Sources ».
      {
        key: 'navContractExplorer',
        to: '/exploration-contrats',
        capability: 'sources:read',
        prefix: '/exploration-contrats',
      },
      { key: 'navCuration', to: '/curation', capability: 'curation:read', prefix: '/curation' },
    ],
  },
  { key: 'navDomains', to: '/domaines', capability: 'curation:read', prefix: '/domaines' },
  // Espace Contrats (epic « Contrats », ticket 872a2cd7) : après les Modèles
  // (la Cartographie est remontée après les Référentiels le 01/12/2026).
  { key: 'navContrats', to: '/contrats', capability: 'contrats:read', prefix: '/contrats' },
  // Espace Documentation (epic 7609b4d5, ticket ecd59686. Gael, 04/12/2026 : « ajouter un
  // espace documentation dans les menus principaux ») : après les Contrats, dont il
  // montrera aussi les documents.
  { key: 'navDocumentation', to: '/documentation', capability: 'documentation:read', prefix: '/documentation' },
  { key: 'navGovernance', to: '/governance/tags', capability: 'governance:read', prefix: '/governance' },
]
