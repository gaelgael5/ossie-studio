import type { TFunction } from 'i18next'
import type { DocumentationDocument } from '../apiClient'
import { ElementIcon, shapeOf } from '../themes/ElementIcon'
import { NatureIcon, ThemeLocalIcon } from './NatureIcon'

// Ce qu'est une ligne de l'arborescence, en image et en mots (ticket 5c0bd047). Un document
// porte le pictogramme de sa nature. Une ligne d'un répertoire thématique porte celui de
// l'élément qu'elle montre, le même que sur l'écran du thème : objet, relation, modèle,
// séquence, processus, décision, document local au thème — la même signalétique partout.

/**
 * Le pictogramme d'une ligne. `decorative` : à côté d'un libellé qui dit déjà ce qu'elle
 * est. Une référence cassée ou non visible garde le dessin de son type, muet : son badge
 * dit ce qu'il en est.
 */
export function EntryIcon({ document, decorative = false }: { document: DocumentationDocument; decorative?: boolean }) {
  const entry = document.theme
  if (!entry) return <NatureIcon nature={document.nature} decorative={decorative} />
  if (entry.kind === 'local') return <ThemeLocalIcon decorative={decorative} />
  return <ElementIcon element={entry.element} decorative={decorative || entry.element.exists !== true} />
}

/**
 * Ce qu'est la ligne, en mots : la nature d'un document ; pour une ligne de thème, le genre
 * de l'élément (« Objet de la cartographie », « Modèle »…), « Document local au thème », ou
 * son état quand elle ne mène nulle part (« référence cassée », « non visible »).
 */
export function entryKind(t: TFunction, document: DocumentationDocument): string {
  const entry = document.theme
  if (!entry) return t(`documentationNature.${document.nature}`)
  if (entry.kind === 'local') return t('themeLocalDocument')
  const { element } = entry
  if (element.exists === false) return t('themeBroken')
  if (element.exists === null) return t('themeHidden')
  if (element.type === 'documentation') return t(`documentationNature.${document.nature}`)
  return t(`themeElementKind.${shapeOf(element)}`)
}
