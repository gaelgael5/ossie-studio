// La culture de l'utilisateur (ticket 27392178, Gael : « La culture de l'utilisateur est
// à accrocher à la place de la langue. On ne choisit plus une langue mais une culture. »).
// Une culture BCP 47 (`fr-CH`) donne la langue de l'interface (`fr` → traductions
// françaises, une langue non traduite retombe sur l'anglais) et les formats des nombres et
// des dates (API `Intl`, voir `format.ts`). Elle est i18next `language` lui-même : i18next
// garde la culture et charge la traduction de sa langue.

export const CULTURES = ['fr-FR', 'fr-BE', 'fr-CH', 'fr-CA', 'en-GB', 'en-US'] as const
export type Culture = (typeof CULTURES)[number]
export const DEFAULT_CULTURE: Culture = 'fr-FR'

/** Le nom d'une culture, dans sa propre langue (l'usage des sélecteurs de langue). */
export const CULTURE_NAMES: Record<Culture, string> = {
  'fr-FR': 'Français — France',
  'fr-BE': 'Français — Belgique',
  'fr-CH': 'Français — Suisse',
  'fr-CA': 'Français — Canada',
  'en-GB': 'English — United Kingdom',
  'en-US': 'English — United States',
}

/** La clé de mémorisation dans le navigateur, et celle de l'ancienne langue. */
export const CULTURE_KEY = 'ossie.culture'
const LEGACY_KEY = 'ossie.lang'
/** Une ancienne préférence de langue se relit comme sa culture. */
const LEGACY: Record<string, Culture> = { fr: 'fr-FR', en: 'en-GB' }

/** La culture de la liste qui correspond à une valeur : exacte (sans tenir compte de la
 *  casse), sinon une ancienne langue (`fr`) ; null : aucune. */
export function cultureOf(value: string | null | undefined): Culture | null {
  if (!value) return null
  const exact = CULTURES.find((c) => c.toLowerCase() === value.toLowerCase())
  return exact ?? LEGACY[value.toLowerCase()] ?? null
}

/** La culture d'une langue de navigateur : exacte si elle est dans la liste, sinon la
 *  première de même langue ; null : aucune. */
function browserCulture(value: string): Culture | null {
  const exact = cultureOf(value)
  if (exact && value.includes('-')) return exact
  const language = value.split('-')[0].toLowerCase()
  return CULTURES.find((c) => c.startsWith(`${language}-`)) ?? null
}

function stored(key: string): string | null {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage.getItem(key)
  } catch {
    return null
  }
}

/** La culture au démarrage : celle mémorisée, sinon l'ancienne langue mémorisée, sinon
 *  celle du navigateur (exacte, puis de même langue), sinon `fr-FR`. */
export function detectCulture(languages: readonly string[] = typeof navigator === 'undefined' ? [] : navigator.languages ?? [navigator.language]): Culture {
  const remembered = cultureOf(stored(CULTURE_KEY)) ?? cultureOf(stored(LEGACY_KEY))
  if (remembered) return remembered
  for (const language of languages) {
    const culture = language ? browserCulture(language) : null
    if (culture) return culture
  }
  return DEFAULT_CULTURE
}

/** Mémorise la culture dans le navigateur. */
export function rememberCulture(culture: Culture): void {
  try {
    localStorage.setItem(CULTURE_KEY, culture)
  } catch {
    // Stockage indisponible (navigation privée…) : la culture vaut pour la session.
  }
}
