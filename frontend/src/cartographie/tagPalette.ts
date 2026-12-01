// La palette des étiquettes colorées selon une propriété (ticket 91a0bb9c, carte de
// capacités) : six couleurs de l'application, alternant foncées et claires pour que deux
// valeurs voisines (Gold, Silver, Bronze) diffèrent aussi par leur clarté, pas seulement
// par leur teinte ; chaque couleur porte la couleur de son texte, d'un contraste d'au
// moins 4,5:1 (vérifié par test). Au-delà de six valeurs, les suivantes partagent la
// couleur neutre, comme les étiquettes sans valeur.
//
// Propriété à valeurs ordonnées (un `enum`, ex. Gold, Silver, Bronze) : un dégradé d'une
// seule teinte, de la plus soutenue (première valeur) à la plus claire (Gael : une
// palette ordinale pour ces propriétés) ; la couleur suit alors le sens de l'ordre.

import type { CartoTagColorScale } from '../apiClient'

export interface TagColor {
  background: string
  color: string
}

export const TAG_PALETTE: readonly TagColor[] = [
  { background: '#0b6e6a', color: '#ffffff' },
  { background: '#f6d365', color: '#0d1c26' },
  { background: '#5b3a8e', color: '#ffffff' },
  { background: '#9ed6da', color: '#0d1c26' },
  { background: '#a3401c', color: '#ffffff' },
  { background: '#c9e8b2', color: '#0d1c26' },
]

/** Le dégradé des valeurs ordonnées, de la plus soutenue à la plus claire ; chaque pas
 * diffère du suivant par sa clarté, le plus clair reste distinct du neutre (tests). */
export const TAG_ORDINAL: readonly TagColor[] = [
  { background: '#042f2d', color: '#ffffff' },
  { background: '#08514d', color: '#ffffff' },
  { background: '#0d7069', color: '#ffffff' },
  { background: '#3f9a92', color: '#0d1c26' },
  { background: '#7cc1ba', color: '#0d1c26' },
  { background: '#b4dcd7', color: '#0d1c26' },
]

/** Sans valeur, ou au-delà de la palette. */
export const TAG_NEUTRAL: TagColor = { background: '#e9eef1', color: '#4f626e' }

/** Luminance relative d'une couleur `#rrggbb` (WCAG 2.1). */
export function luminance(hex: string): number {
  const channel = (i: number) => {
    const c = parseInt(hex.slice(1 + 2 * i, 3 + 2 * i), 16) / 255
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
  }
  return 0.2126 * channel(0) + 0.7152 * channel(1) + 0.0722 * channel(2)
}

/** Rapport de contraste entre deux couleurs (WCAG 2.1), de 1 à 21. */
export function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (hi + 0.05) / (lo + 0.05)
}

/** La couleur d'une valeur, selon son rang dans les valeurs ordonnées de la propriété
 * (celles de son `enum`, sinon alphabétiques) ; sans valeur ou au-delà : neutre. */
export function tagColor(values: readonly string[], value: string | null | undefined): TagColor {
  if (value === null || value === undefined || value === '') return TAG_NEUTRAL
  const rank = values.indexOf(value)
  return rank >= 0 && rank < TAG_PALETTE.length ? TAG_PALETTE[rank] : TAG_NEUTRAL
}

/** Les valeurs qui ont une couleur, dans l'ordre : les `ordinal` premières (six au plus)
 * pour une propriété ordonnée, sinon les six premières. */
export function coloredValues(scale: CartoTagColorScale): string[] {
  const count = scale.ordinal ? Math.min(scale.ordinal, TAG_ORDINAL.length) : TAG_PALETTE.length
  return scale.valeurs.slice(0, count)
}

/** La couleur d'une valeur selon les couleurs de sa propriété : un pas du dégradé, réparti
 * sur toute sa longueur, pour une propriété ordonnée ; une teinte de la palette sinon ;
 * sans valeur ou au-delà : neutre. */
export function scaleColor(scale: CartoTagColorScale, value: string | null | undefined): TagColor {
  if (!scale.ordinal) return tagColor(scale.valeurs, value)
  if (value === null || value === undefined || value === '') return TAG_NEUTRAL
  const colored = coloredValues(scale)
  const rank = colored.indexOf(value)
  if (rank < 0) return TAG_NEUTRAL
  const step = colored.length > 1 ? Math.round((rank * (TAG_ORDINAL.length - 1)) / (colored.length - 1)) : 0
  return TAG_ORDINAL[step]
}
