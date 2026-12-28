import { useEffect, useLayoutEffect, useMemo, useState } from 'react'
import type { ColorStyle, GitSpace } from './apiClient'
import { contrast } from './cartographie/tagPalette'

// Styles de couleur (Gael, 28/12/2026) : « je veux pouvoir associer un style à un workspace ;
// quand je sélectionne le workspace, le style s'applique ». Un style a trois couleurs (la
// barre du haut, son repère, les boutons et les liens) ; les autres nuances sont calculées
// ici, toujours lisibles, et posées sur la page en variables CSS.
//
// Ce qui ne suit pas le style (diagrammes, éléments valides, erreurs, fonds) : voir les
// jetons de `styles.css`.

export type StyleColors = Pick<ColorStyle, 'bar' | 'accent' | 'button'>
export type StyleInput = StyleColors & { name: string }

/** Les défauts d'un style, chacun sous son champ (`colorStyleProblem.*`). Le serveur en
 * ajoute un que l'écran ne peut pas connaître : `name_taken`. */
export type StyleProblem =
  | 'name_required'
  | 'name_too_long'
  | 'name_taken'
  | 'bar_invalid'
  | 'accent_invalid'
  | 'accent_unreadable'
  | 'button_invalid'
  | 'button_unreadable'

export const STYLE_NAME_MAX = 60

/** Les couleurs d'Ossie, écrites dans `styles.css` : pour les montrer à côté des styles et
 * pour partir d'elles dans un nouveau style. Un espace sans style ne passe pas par ici. */
export const OSSIE_COLORS: StyleColors = { bar: '#0b1a24', accent: '#2dd4bf', button: '#0b6e6a' }

const WHITE = '#ffffff'
const BLACK = '#000000'
/** Le texte d'Ossie (`--text`), foncé sans être noir. */
const INK = '#0d1c26'
/** Le fond des pages (`--bg`) : un lien s'y lit. */
const PAGE = '#f1f5f7'
const TEXT_CONTRAST = 4.5
const MARK_CONTRAST = 3

const COLOR = /^#[0-9a-f]{6}$/

/** Une couleur saisie, mise au propre : « 003DA6 » ou « #003da6 » donnent « #003da6 ».
 * Une saisie qui n'est pas une couleur est rendue telle quelle. */
export function tidyColor(value: string): string {
  const text = value.trim().toLowerCase()
  return /^[0-9a-f]{6}$/.test(text) ? `#${text}` : text
}

export function isColor(value: string): boolean {
  return COLOR.test(value)
}

/** Ce qui empêche d'enregistrer ce style. Même règle que le serveur
 * (`app_settings/color_styles.py`), sur les mêmes cas (`colorStyleCases.json`). */
export function styleProblems(style: StyleInput): StyleProblem[] {
  const problems: StyleProblem[] = []
  const name = style.name.trim().replace(/\s+/g, ' ')
  if (!name) problems.push('name_required')
  // Longueur en caractères, comme le serveur : un emoji n'en fait pas deux.
  else if ([...name].length > STYLE_NAME_MAX) problems.push('name_too_long')
  if (!isColor(style.bar)) problems.push('bar_invalid')
  if (!isColor(style.accent)) problems.push('accent_invalid')
  else if (isColor(style.bar) && contrast(style.accent, style.bar) < MARK_CONTRAST) problems.push('accent_unreadable')
  if (!isColor(style.button)) problems.push('button_invalid')
  else if (contrast(style.button, PAGE) < TEXT_CONTRAST) problems.push('button_unreadable')
  return problems
}

/** `from`, avancée vers `to` de `share` (0 : `from`, 1 : `to`). */
function mix(from: string, to: string, share: number): string {
  const channel = (i: number) => {
    const [a, b] = [from, to].map((hex) => parseInt(hex.slice(1 + 2 * i, 3 + 2 * i), 16))
    return Math.round(a + (b - a) * share)
      .toString(16)
      .padStart(2, '0')
  }
  return `#${channel(0)}${channel(1)}${channel(2)}`
}

/** Le texte d'une surface de cette couleur : blanc, sinon l'encre d'Ossie, sinon noir. L'un
 * des trois atteint toujours 4,5 : le pire fond laisse 4,58 au blanc comme au noir. */
function textOn(background: string): string {
  return [WHITE, INK].find((text) => contrast(text, background) >= TEXT_CONTRAST) ?? BLACK
}

/** La plus grande part, de `most` à 0, pour laquelle la couleur obtenue reste lisible. */
function strongest(most: number, make: (share: number) => string, readable: (color: string) => boolean): string {
  for (let step = Math.round(most * 100); step > 0; step -= 1) {
    const color = make(step / 100)
    if (readable(color)) return color
  }
  return make(0)
}

/** Les variables CSS d'un style : ses trois couleurs et les nuances qui en découlent. */
export function styleTokens({ bar, accent, button }: StyleColors): Record<string, string> {
  const text = textOn(bar)
  // Cartouches de la barre (espace, vue) : un cran vers le texte, qui doit y rester lisible.
  const chip = strongest(
    0.1,
    (share) => mix(bar, text, share),
    (color) => contrast(text, color) >= TEXT_CONTRAST,
  )
  // Jugé sur le cartouche, plus proche du texte que la barre : lisible ici, lisible là.
  const softer = (most: number) =>
    strongest(
      most,
      (share) => mix(text, bar, share),
      (color) => contrast(color, chip) >= TEXT_CONTRAST,
    )
  // Pastilles des pages : un voile de la couleur des boutons, et cette couleur foncée dessus.
  const veil = mix(WHITE, button, 0.14)
  let onVeil = mix(button, BLACK, 0.15)
  for (let step = 16; contrast(onVeil, veil) < TEXT_CONTRAST && step <= 100; step += 1) {
    onVeil = mix(button, BLACK, step / 100)
  }
  return {
    '--nav-bg': bar,
    '--nav-fg-active': text,
    '--nav-fg': softer(0.35),
    '--nav-accent': accent,
    '--nav-mark': accent,
    '--nav-line': mix(bar, text, 0.18),
    '--nav-chip-bg': chip,
    '--nav-chip-fg': softer(0.12),
    '--nav-chip-border': mix(bar, text, 0.28),
    '--primary': button,
    '--primary-hover': mix(button, BLACK, 0.2),
    // En clair, pas en `var(--primary)` : un aperçu pose ces variables sur un bloc de la
    // page, où l'alias déclaré sur `:root` garde la valeur de `:root`.
    '--link': button,
    '--chip-bg': veil,
    '--chip-fg': onVeil,
  }
}

// --- Application à la page --------------------------------------------------------------

const TOKEN_NAMES = Object.keys(styleTokens(OSSIE_COLORS))

/** Pose les couleurs d'un style sur toute la page ; sans style, rend celles d'Ossie. */
function applyColorStyle(style: StyleColors | null): void {
  const root = document.documentElement.style
  for (const name of TOKEN_NAMES) root.removeProperty(name)
  if (style) for (const [name, value] of Object.entries(styleTokens(style))) root.setProperty(name, value)
}

const CACHE_KEY = 'ossie.color-styles'

/** Les couleurs des espaces à la dernière lecture : la page rechargée s'ouvre avec, avant
 * que la liste des espaces n'arrive. Un reste illisible est ignoré. */
function readCache(): Record<string, StyleColors> {
  try {
    const stored: unknown = JSON.parse(localStorage.getItem(CACHE_KEY) ?? '{}')
    if (typeof stored !== 'object' || stored === null) return {}
    return Object.fromEntries(
      Object.entries(stored as Record<string, Partial<StyleColors> | null>).filter(([, style]) =>
        [style?.bar, style?.accent, style?.button].every((color) => typeof color === 'string' && isColor(color)),
      ),
    ) as Record<string, StyleColors>
  } catch {
    return {}
  }
}

function writeCache(styles: Record<string, StyleColors>): void {
  try {
    if (Object.keys(styles).length > 0) localStorage.setItem(CACHE_KEY, JSON.stringify(styles))
    else localStorage.removeItem(CACHE_KEY)
  } catch {
    // Stockage indisponible : la page rechargée passera par les couleurs d'Ossie.
  }
}

/** Met la page aux couleurs de l'espace choisi.
 *
 * `authenticated` : undefined tant que la session n'est pas lue. Faux (page de connexion,
 * pages publiques, après une déconnexion) : les couleurs d'Ossie, et rien n'est gardé.
 * `spaces` : undefined tant que la liste n'est pas lue ; les couleurs gardées servent alors.
 * L'espace est celui de cet onglet : deux onglets sur deux espaces ont chacun leur style. */
export function useSpaceColorStyle(
  authenticated: boolean | undefined,
  spaces: GitSpace[] | undefined,
  spaceId: string | null,
): void {
  const [kept] = useState(readCache)
  let style: StyleColors | null = null
  if (authenticated !== false && spaceId) {
    style = spaces ? (spaces.find((s) => s.id === spaceId)?.color_style ?? null) : (kept[spaceId] ?? null)
  }
  const { bar, accent, button } = style ?? {}
  const colors = useMemo(() => (bar && accent && button ? { bar, accent, button } : null), [bar, accent, button])

  // Avant l'affichage, pas après : sinon la page passe un instant par l'ancien style.
  useLayoutEffect(() => {
    applyColorStyle(colors)
    return () => applyColorStyle(null)
  }, [colors])

  useEffect(() => {
    if (authenticated === false) writeCache({})
    else if (spaces) {
      writeCache(
        Object.fromEntries(
          spaces.flatMap(({ id, color_style: s }) => (s ? [[id, { bar: s.bar, accent: s.accent, button: s.button }]] : [])),
        ),
      )
    }
  }, [authenticated, spaces])
}
