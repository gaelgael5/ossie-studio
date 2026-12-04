import type { ThemeElementType, ThemeReference } from '../apiClient'
import { cartoDecisionPath } from '../cartographie/DecisionsTab'
import { cartoModelPath } from '../cartographie/ModelsTab'
import { cartoObjectPath } from '../cartographie/ObjectsTab'
import { cartoProcessPath } from '../cartographie/ProcessesTab'
import { cartoSequencePath } from '../cartographie/SequencesTab'
import { documentationDocPath } from '../documentation/paths'

// Adresses du menu « Thèmes » (epic « Thèmes », ticket eae7f3df) : la liste, l'écran d'un
// thème, et — en un seul endroit — l'écran propre de chaque élément qu'un thème référence.

export const THEMES_PATH = '/themes'

/** La clé des lectures des thèmes (react-query) : l'invalider les relit toutes. */
export const THEMES_QUERY = 'themes'

/** L'écran d'un thème, d'après son slug. */
export function themePath(slug: string): string {
  return `${THEMES_PATH}/${encodeURIComponent(slug)}`
}

/** L'écran d'un thème, ouvert sur un de ses documents locaux (`doc` : voir `view.ts`). */
export function themeDocumentPath(slug: string, document: string): string {
  return `${themePath(slug)}?doc=${encodeURIComponent(document)}`
}

/** Le paramètre d'URL qui dit, à l'écran de création d'un objet, à quel thème l'ajouter
 *  une fois créé (ticket 628de858). */
export const THEME_PARAM = 'theme'

/** Les types d'éléments d'un thème, dans l'ordre de ses répertoires. */
export const THEME_ELEMENT_TYPES: ThemeElementType[] = [
  'carto_objet',
  'carto_modele',
  'sequence',
  'processus',
  'decision',
  'documentation',
]

export function isThemeElementType(type: string): type is ThemeElementType {
  return (THEME_ELEMENT_TYPES as string[]).includes(type)
}

// L'écran propre de chaque type, d'après l'identité que la référence porte.
const SCREENS: Record<ThemeElementType, (id: string) => string> = {
  carto_objet: cartoObjectPath,
  carto_modele: cartoModelPath,
  sequence: cartoSequencePath,
  processus: cartoProcessPath,
  decision: cartoDecisionPath,
  documentation: documentationDocPath,
}

/**
 * L'écran propre de l'élément qu'une référence désigne ; null pour un type inconnu (une
 * référence mal écrite à la main ne mène nulle part).
 *
 * **Tous** les liens d'un thème vers un élément passent par cette fonction (ils sont posés
 * par `ElementLink`, qui y ajoute le « retour arrière » vers le thème).
 */
export function themeElementPath(reference: ThemeReference): string | null {
  return isThemeElementType(reference.type) ? SCREENS[reference.type](reference.id) : null
}

const THEME_FILE = /^themes\/([a-z0-9]+(?:-[a-z0-9]+)*)(?:\/|$)/

/** Le slug du thème auquel appartient un chemin du dépôt (`themes/<slug>/…`), ou null. */
export function themeSlugOfPath(path: string): string | null {
  const match = THEME_FILE.exec(path)
  return match ? match[1] : null
}

/** L'écran du thème auquel appartient un fichier du dépôt, ou null (page de publication). */
export function themeFilePage(path: string): string | null {
  const slug = themeSlugOfPath(path)
  return slug ? themePath(slug) : null
}
