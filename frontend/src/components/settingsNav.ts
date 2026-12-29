import { ADMIN_ONLY } from '../apiClient'
import { IMPORT_CONTRACTS_PATH, IMPORT_CONTRACTS_READ } from '../imports/importContractPaths'

/** Un item du menu principal. `to` absent = module pas encore construit. Plusieurs
 * capacités : une seule suffit. `branch` : page d'une branche (le brouillon s'y écrit),
 * même rangée sous « Réglages ». */
export interface NavItem {
  key: string
  to?: string
  capability?: string | string[]
  prefix: string
  branch?: boolean
}

/** La rubrique d'un réglage sur la page « Réglages ». */
export type SettingsGroup = 'application' | 'access' | 'integrations'

export interface SettingsItem extends NavItem {
  to: string
  group: SettingsGroup
  /** Réglage ouvert en place, sous sa tuile (`/reglages?section=<section>`) ; absent :
   * la tuile mène à une autre page (repérée par une icône, retour vers les réglages). */
  section?: string
}

/**
 * La page qui rassemble tous les réglages (Gael, 04/12/2026 : « Enlève le menu
 * Réglages. Le lien est désormais présent dans le menu de l'utilisateur. Ça amène sur
 * une page de paramétrage qui contiendra tous les items de paramétrage »).
 */
export const SETTINGS_PATH = '/reglages'

export const SETTINGS_GROUPS: SettingsGroup[] = ['application', 'access', 'integrations']

/** L'adresse d'un réglage ouvert en place (Gael, 04/12/2026 : « quand je clique sur
 * Paramètres je voudrais que les paramètres s'affichent en dessous »). */
export function settingsSectionPath(section: string): string {
  return `${SETTINGS_PATH}?section=${encodeURIComponent(section)}`
}

/**
 * Bloc « À propos » du menu de l'utilisateur : ce ne sont pas des réglages (Gael,
 * 04/12/2026 : « Historique et Licences, ce n'est pas des réglages ; dans le menu
 * utilisateur ajoute un bloc À propos et tu mets les deux éléments dedans »).
 */
export const ABOUT_NAV: NavItem[] = [
  // Origine de l'image et lien GitHub (Gael, 07/12/2026) : ouverte à tous.
  { key: 'navAboutApp', to: '/a-propos', prefix: '/a-propos' },
  { key: 'navHistory', to: '/historique', capability: 'audit:read', prefix: '/historique' },
  // Licences des composants embarqués (ticket d66ecb98) : ouverte à tous.
  { key: 'navLicences', to: '/licences', prefix: '/licences' },
]

// Tous les réglages, dans l'ordre de la page « Réglages » ; chacun n'y paraît que pour
// qui a le droit de le lire.
export const SETTINGS_NAV: SettingsItem[] = [
  // Les espaces (dépôts Git) : sortis du menu principal (Gael, 08/12/2026 : « je voudrais
  // que ce menu disparaisse de la barre et que l'accès se fasse par les réglages »).
  // `branch` : ses pages (publier, historique) restent des pages de branche, bandeau compris.
  { key: 'navSpaces', to: '/spaces', capability: 'spaces:read', prefix: '/spaces', branch: true, group: 'application' },
  { key: 'navParameters', to: '/parametres', capability: 'settings:read', prefix: '/parametres', group: 'application', section: 'parametres' },
  // Serveur de mail Listmonk (epic Inscription, ticket 97b00ec2).
  { key: 'navMailServer', to: '/serveur-mail', capability: 'settings:read', prefix: '/serveur-mail', group: 'application', section: 'serveur-mail' },
  // Paramétrage des inscriptions (epic Inscription, ticket 1061cd69).
  { key: 'navSignup', to: '/inscriptions', capability: 'settings:read', prefix: '/inscriptions', group: 'application', section: 'inscriptions' },
  // Styles de couleur (Gael, 28/12/2026) : un espace en choisit un dans sa fiche.
  { key: 'navColorStyles', to: '/reglages?section=styles-couleur', capability: 'settings:read', prefix: '/reglages', group: 'application', section: 'styles-couleur' },
  // Couleurs des exports Mermaid (Gael, 08/12/2026) : ouvertes en place, sous leur tuile.
  { key: 'navExportTheme', to: '/reglages?section=couleurs-exports', capability: 'settings:read', prefix: '/reglages', group: 'application', section: 'couleurs-exports' },
  // Le modèle des définitions (ticket 9e8b6b9c, Gael, 15/12/2026 : « Dans réglage on va
  // ajouter une section pour configurer les définitions ») : ouvert en place, pour qui lit
  // le glossaire ; le modifier demande `cartographie:write`, vérifié dans la section.
  { key: 'navDefinitionsModel', to: '/reglages?section=definitions', capability: 'definitions:read', prefix: '/reglages', group: 'application', section: 'definitions' },
  // Les cultures gérées (Gael, 15/12/2026 : « Dans les réglages ajoute une section pour
  // selectionner les cultures que l'on veut gérer dans l'application ») : les listes de
  // cultures du glossaire ne proposent qu'elles. Mêmes droits que le modèle des définitions.
  { key: 'navManagedCultures', to: '/reglages?section=cultures', capability: 'definitions:read', prefix: '/reglages', group: 'application', section: 'cultures' },
  // Les vues des contrats (ticket 9cfc2116, Gael, 15/12/2026 : « dans Réglages, la
  // possibilité d'ajouter une vue ») : administrateurs seulement, comme le serveur.
  { key: 'navContractViews', to: '/reglages?section=vues-contrats', capability: ADMIN_ONLY, prefix: '/reglages', group: 'application', section: 'vues-contrats' },
  // Sauvegarde de l'instance (ticket 4bd30611) : ouverte en place, pour qui tient la capacité.
  // Les remarques d'un espace, orphelines comprises (epic « Remarques », ticket 5 ; Gael,
  // 22/12/2026 : « à mettre dans l'espace Réglages ») : pour qui administre un espace.
  { key: 'navSpaceRemarks', to: '/reglages?section=remarques', capability: 'spaces:admin', prefix: '/reglages', group: 'application', section: 'remarques' },
  { key: 'navBackup', to: '/reglages?section=sauvegarde', capability: 'backup:admin', prefix: '/reglages', group: 'application', section: 'sauvegarde' },
  { key: 'navUsers', to: '/users', capability: 'users:read', prefix: '/users', group: 'access' },
  { key: 'navTeams', to: '/teams', capability: 'users:read', prefix: '/teams', group: 'access' },
  { key: 'navProfiles', to: '/profiles', capability: 'profiles:read', prefix: '/profiles', group: 'access' },
  { key: 'navConnectors', to: '/oidc/connectors', capability: 'oidc:read', prefix: '/oidc', group: 'access', section: 'oidc' },
  { key: 'navAgentProfiles', to: '/agent-profiles', capability: 'agent_profiles:read', prefix: '/agent-profiles', group: 'access' },
  { key: 'navApiKeys', to: '/api-keys', capability: 'api_keys:read', prefix: '/api-keys', group: 'access', section: 'api-keys' },
  // Compagnons acceptés sur l'application (epic « Compagnons », ticket b4ebfb45).
  { key: 'navCompanions', to: '/compagnons', capability: 'companions:read', prefix: '/compagnons', group: 'access' },
  // Journal des échanges avec le compagnon (Gael, 08/12/2026) : administrateurs seulement.
  { key: 'navCompanionJournal', to: '/reglages?section=journal-compagnon', capability: ADMIN_ONLY, prefix: '/reglages', group: 'access', section: 'journal-compagnon' },
  { key: 'navSecrets', to: '/secrets', capability: 'secrets:read', prefix: '/secrets', group: 'integrations' },
  { key: 'navForges', to: '/forges', capability: 'connections:read', prefix: '/forges', group: 'integrations' },
  { key: 'navParsingPlugins', to: '/parsing', capability: 'parsing:read', prefix: '/parsing', group: 'integrations' },
  // Profils de parsing (Gael, 08/12/2026) : ouverts en place, sous leur tuile. Pas de page
  // propre : `to` ne sert qu'à l'adresse de la tuile.
  { key: 'navParsingProfiles', to: '/reglages?section=profils-parsing', capability: 'parsing:read', prefix: '/reglages', group: 'integrations', section: 'profils-parsing' },
  // Contrats d'import (ticket 7b164d3f, epic « Imports par API ») : rangés dans la
  // branche, ils suivent les droits des imports (référentiels ou cartographie).
  {
    key: 'navImportConnectors',
    to: IMPORT_CONTRACTS_PATH,
    capability: IMPORT_CONTRACTS_READ,
    prefix: IMPORT_CONTRACTS_PATH,
    branch: true,
    group: 'integrations',
  },
]
