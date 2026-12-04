import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import type { DocumentationNature } from '../apiClient'
import { NatureIcon } from '../documentation/NatureIcon'
import { isThemeElementType } from './paths'

// Pictogrammes des éléments d'un thème (ticket eae7f3df). Un document reprend la
// signalétique de l'espace Documentation (`NatureIcon` : local, copie, lien ; le document
// local au thème y a sa propre entrée, `ThemeLocalIcon`). Les éléments de la cartographie
// ont chacun le leur, dessiné de la même main : trait, couleur du texte, même taille.

type Shape = 'carto_objet' | 'relation' | 'carto_modele' | 'sequence' | 'processus' | 'decision' | 'unknown'

const SHAPES: Record<Shape, ReactNode> = {
  // Un cube : un objet de la cartographie.
  carto_objet: (
    <>
      <path d="M9.5 2.5l6 3v8l-6 3-6-3v-8z" />
      <path d="M3.5 5.5l6 3 6-3M9.5 8.5v8" />
    </>
  ),
  // Deux boîtes reliées : une relation entre deux objets.
  relation: (
    <>
      <rect x="2.5" y="6.5" width="4.5" height="6" rx="1" />
      <rect x="12" y="6.5" width="4.5" height="6" rx="1" />
      <path d="M7 9.5h5" />
    </>
  ),
  // Trois boîtes et leurs liens : un modèle.
  carto_modele: (
    <>
      <rect x="6.5" y="2.5" width="6" height="4" rx="1" />
      <rect x="2.5" y="12.5" width="5.5" height="4" rx="1" />
      <rect x="11" y="12.5" width="5.5" height="4" rx="1" />
      <path d="M9.5 6.5v3M5.25 12.5v-3h8.5v3" />
    </>
  ),
  // Deux lignes de vie et leurs messages : une séquence.
  sequence: (
    <>
      <path d="M5 2.5v14M14 2.5v14" />
      <path d="M5 7h9M11.5 5l2.5 2-2.5 2" />
      <path d="M14 12.5H5M7.5 10.5L5 12.5l2.5 2" />
    </>
  ),
  // Un début, une tâche, une fin : un processus.
  processus: (
    <>
      <circle cx="3.5" cy="9.5" r="1.5" />
      <rect x="7" y="6.5" width="5.5" height="6" rx="1.2" />
      <circle cx="16" cy="9.5" r="1.5" />
      <path d="M5 9.5h2M12.5 9.5h2" />
    </>
  ),
  // Une table : une décision.
  decision: (
    <>
      <rect x="2.5" y="3.5" width="14" height="12" rx="1" />
      <path d="M2.5 7.5h14M8 3.5v12" />
    </>
  ),
  // Un point d'interrogation : une référence dont le type n'est pas connu.
  unknown: (
    <>
      <circle cx="9.5" cy="9.5" r="7" />
      <path d="M7.5 7.8a2 2 0 1 1 2.9 1.8c-.6.3-.9.7-.9 1.4M9.5 13.4v.2" />
    </>
  ),
}

/** Ce qu'il faut d'un élément pour le dessiner. */
export interface Drawable {
  type: string
  relation?: boolean
  nature?: DocumentationNature
}

/** Le genre d'un élément qui n'est pas un document : celui de son pictogramme et de son
 *  nom (`themeElementKind.<genre>`). */
export function shapeOf(element: Drawable): Shape {
  if (!isThemeElementType(element.type) || element.type === 'documentation') return 'unknown'
  return element.type === 'carto_objet' && element.relation ? 'relation' : element.type
}

/**
 * Le pictogramme d'un élément, nommé pour un lecteur d'écran et au survol. `decorative` :
 * à côté d'un libellé qui dit déjà ce qu'il est.
 */
export function ElementIcon({ element, decorative = false }: { element: Drawable; decorative?: boolean }) {
  const { t } = useTranslation()
  if (element.type === 'documentation') {
    // Sans nature connue (référence cassée, ou qu'on ne peut pas lire) : une page, muette.
    return <NatureIcon nature={element.nature ?? 'local'} decorative={decorative || !element.nature} />
  }
  const shape = shapeOf(element)
  const label = decorative ? null : t(`themeElementKind.${shape}`)
  return (
    <svg
      className={`icon doc-nature theme-icon theme-icon-${shape}`}
      viewBox="0 0 19 19"
      width="16"
      height="16"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
      focusable="false"
      {...(label === null ? { 'aria-hidden': true } : { role: 'img', 'aria-label': label })}
    >
      {label === null ? null : <title>{label}</title>}
      {SHAPES[shape]}
    </svg>
  )
}
