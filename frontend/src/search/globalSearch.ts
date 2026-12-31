// Recherche globale (maquettes « Recherche globale », décisions de Gael du 16/12/2026) :
// une fenêtre au milieu de l'écran, ouverte de n'importe quelle page par Ctrl+K (⌘K sur
// Mac) ou par la loupe du bandeau. Ici, ce qui ne dépend pas de React : le raccourci, la
// comparaison sans casse ni accents, les pages de l'application et les derniers éléments
// ouverts.
import { fold, matchesBooleanQuery, parseBooleanQuery, positiveWords } from './booleanQuery'

/** Les sections que le serveur cherche, dans l'ordre des puces. */
export const SERVER_SECTIONS = [
  'cartographie',
  'contrats',
  'referentiels',
  'definitions',
  'documentation',
  'collecte',
  'gouvernance',
] as const
export type ServerSection = (typeof SERVER_SECTIONS)[number]

/** Les pages de l'application : cherchées par l'écran, ce ne sont pas des documents. */
export const PAGES = 'pages'
export const ALL = 'all'
export type Scope = typeof ALL | ServerSection | typeof PAGES

/** Le libellé d'une section : celui de son menu, pour parler comme le bandeau. */
export const SECTION_LABEL_KEYS: Record<ServerSection | typeof PAGES, string> = {
  cartographie: 'navCartographie',
  contrats: 'navContrats',
  referentiels: 'navReferentiels',
  definitions: 'navDefinitions',
  documentation: 'navDocumentation',
  collecte: 'navCollectGroup',
  gouvernance: 'navGovernance',
  pages: 'gsPages',
}

export function isServerSection(scope: string): scope is ServerSection {
  return (SERVER_SECTIONS as readonly string[]).includes(scope)
}

// --- Le raccourci ------------------------------------------------------------------------

/** Ctrl+K ou ⌘K, sans autre touche de modification. Les deux touches sur toute plateforme :
 * le navigateur ne doit jamais recevoir le geste (Firefox y met le champ de recherche web).
 * `code` en plus de `key` : sur un clavier qui ne tape pas un « k » latin, la touche reste
 * celle de la même place. */
export function isSearchShortcut(event: Pick<KeyboardEvent, 'key' | 'code' | 'ctrlKey' | 'metaKey' | 'altKey' | 'shiftKey'>): boolean {
  if (!(event.ctrlKey || event.metaKey) || event.altKey || event.shiftKey) return false
  return event.key.toLowerCase() === 'k' || event.code === 'KeyK'
}

/** Le raccourci tel que la loupe l'affiche. */
export function shortcutLabel(mac: boolean): string {
  return mac ? '⌘ K' : 'Ctrl K'
}

/** Le geste « nouvel onglet » tel que le pied de la fenêtre l'affiche. */
export function newTabLabel(mac: boolean): string {
  return mac ? '⌘ ↵' : 'Ctrl ↵'
}

// --- Comparaison --------------------------------------------------------------------------

// `fold` vit dans le module des opérateurs, qui en a besoin sans dépendre de la fenêtre.
export { fold }

/** La place d'un nom pour une recherche, par les règles du serveur (plus petit : mieux) :
 * nom exact, nom qui commence par la recherche, mots qui commencent un mot du nom, mots
 * lus dans le nom ; null si le nom ne correspond pas. Avec des opérateurs (« a | b »,
 * « !c »), la correspondance suit l'expression et la place se calcule sur les mots
 * cherchés présents dans le nom (ticket 8e48b01c) ; sans opérateur, rien ne change. */
export function nameRank(name: string, query: string): number | null {
  const parsed = parseBooleanQuery(query)
  const words = positiveWords(parsed)
  // Rien à trouver (vide, ou « !a » seul) : un nom ne « correspond » pas à une absence.
  if (!parsed || words.length === 0 || !matchesBooleanQuery(parsed, [name])) return null
  const folded = fold(name)
  // Avec « | », seule une partie des mots est dans le nom : c'est elle qui le place.
  const present = words.filter((w) => folded.includes(w))
  // Trouvé seulement par une négation (« !a | b » sur un nom sans a ni b) : dernière place.
  if (present.length === 0) return 3
  const wanted = present.join(' ')
  if (folded === wanted) return 0
  if (folded.startsWith(wanted)) return 1
  const nameWords = folded.split(' ')
  if (present.every((w) => nameWords.some((n) => n.startsWith(w)))) return 2
  return 3
}

/** Les morceaux d'un nom, chacun marqué s'il correspond à un mot cherché (surlignage). */
export function highlight(name: string, query: string): { text: string; hit: boolean }[] {
  // Les mots niés ne se surlignent pas : le nom ne les contient justement pas.
  const words = positiveWords(parseBooleanQuery(query))
  if (words.length === 0) return [{ text: name, hit: false }]
  // La forme pliée garde la longueur caractère par caractère (lettres latines) : sinon,
  // aucun surlignage plutôt qu'un surlignage décalé.
  const folded = Array.from(name, (c) => {
    const f = fold(c)
    return f.length === 1 ? f : c.toLowerCase()
  }).join('')
  if (folded.length !== name.length) return [{ text: name, hit: false }]
  const marks = new Array<boolean>(name.length).fill(false)
  for (const word of words) {
    let at = folded.indexOf(word)
    while (at !== -1) {
      for (let i = at; i < at + word.length; i += 1) marks[i] = true
      at = folded.indexOf(word, at + word.length)
    }
  }
  const parts: { text: string; hit: boolean }[] = []
  for (let i = 0; i < name.length; i += 1) {
    const last = parts[parts.length - 1]
    if (last && last.hit === marks[i]) last.text += name[i]
    else parts.push({ text: name[i], hit: marks[i] })
  }
  return parts
}

// --- Les pages de l'application ----------------------------------------------------------

export interface PageEntry {
  key: string
  name: string
  /** Le menu qui la contient (« Cartographie », « Réglages »…), vide au premier niveau. */
  trail: string
  url: string
}

/** Les pages dont le nom (ou le menu) contient chaque mot cherché, les mieux placées d'abord. */
export function matchPages(pages: PageEntry[], query: string): PageEntry[] {
  const parsed = parseBooleanQuery(query)
  const ranked: { page: PageEntry; rank: number }[] = []
  for (const page of pages) {
    // Le menu compte dans la correspondance : « !réglages » écarte aussi les pages du menu
    // Réglages, même si leur nom ne le dit pas.
    if (!parsed || !matchesBooleanQuery(parsed, [page.trail, page.name])) continue
    const byName = nameRank(page.name, query)
    const rank = byName ?? (nameRank(`${page.trail} ${page.name}`, query) === null ? null : 4)
    if (rank !== null) ranked.push({ page, rank })
  }
  return ranked
    .sort((a, b) => a.rank - b.rank || a.page.name.length - b.page.name.length || a.page.name.localeCompare(b.page.name))
    .map((r) => r.page)
}

// --- Les derniers éléments ouverts --------------------------------------------------------

export interface RecentItem {
  kind: 'document' | 'page'
  name: string
  url: string
  documentType?: string
  context?: string
}

const RECENT_MAX = 6
const RECENT_PREFIX = 'ossie.search.recent.'

/** Les récents sont rangés sous l'adresse de la personne (ticket bad0eedf), comme ses
 * autres préférences : une autre personne qui se connecte sur ce navigateur ne les lit pas. */
function recentKey(person: string, spaceId: string | null): string {
  return `${RECENT_PREFIX}${person}.${spaceId ?? '-'}`
}

/** Retire les récents de l'ancien format (`ossie.search.recent.<espace>`, sans la personne) :
 * personne ne doit plus les lire. Une clé de l'ancien format ne porte jamais d'adresse. */
function forgetUnownedRecents(): void {
  const stale: string[] = []
  for (let i = 0; i < window.localStorage.length; i += 1) {
    const key = window.localStorage.key(i)
    if (key?.startsWith(RECENT_PREFIX) && !key.includes('@')) stale.push(key)
  }
  for (const key of stale) window.localStorage.removeItem(key)
}

/** Une autre fenêtre du navigateur prévient par `storage` ; celle-ci, par cet événement. */
const RECENT_EVENT = 'ossie:recents'

/** Prévient à chaque changement des récents, de cette fenêtre ou d'une autre. */
export function subscribeRecents(listener: () => void): () => void {
  window.addEventListener('storage', listener)
  window.addEventListener(RECENT_EVENT, listener)
  return () => {
    window.removeEventListener('storage', listener)
    window.removeEventListener(RECENT_EVENT, listener)
  }
}

/** Le stockage du navigateur garde-t-il ce qu'on y écrit ? Refusé (navigation privée) ou
 * plein : une liste de récents resterait vide pour toujours, autant ne pas la montrer. */
export function recentsAvailable(): boolean {
  const probe = `${RECENT_PREFIX}@essai`
  try {
    window.localStorage.setItem(probe, '1')
    window.localStorage.removeItem(probe)
    return true
  } catch {
    return false
  }
}

/** Les récents tels que rangés ; null : aucun, stockage refusé, ou personne pas connue. */
export function rawRecents(person: string | null | undefined, spaceId: string | null): string | null {
  if (!person) return null
  try {
    return window.localStorage.getItem(recentKey(person, spaceId))
  } catch {
    return null
  }
}

export function parseRecents(raw: string | null): RecentItem[] {
  try {
    const parsed: unknown = raw ? JSON.parse(raw) : []
    return Array.isArray(parsed)
      ? parsed.filter((r): r is RecentItem => typeof r?.name === 'string' && typeof r?.url === 'string').slice(0, RECENT_MAX)
      : []
  } catch {
    return []
  }
}

/** Les derniers éléments ouverts par cette personne dans cet espace, le plus récent d'abord :
 * la même liste pour la recherche et l'accueil. Une commodité de ce navigateur : rien si le
 * stockage est refusé, ni tant que la personne n'est pas connue. */
export function readRecents(person: string | null | undefined, spaceId: string | null): RecentItem[] {
  try {
    forgetUnownedRecents()
  } catch {
    return []
  }
  return parseRecents(rawRecents(person, spaceId))
}

export function rememberRecent(person: string | null | undefined, spaceId: string | null, item: RecentItem): void {
  if (!person) return
  try {
    const kept = readRecents(person, spaceId).filter((r) => r.url !== item.url)
    window.localStorage.setItem(recentKey(person, spaceId), JSON.stringify([item, ...kept].slice(0, RECENT_MAX)))
    window.dispatchEvent(new Event(RECENT_EVENT))
  } catch {
    // Stockage refusé (navigation privée) : la recherche marche sans récents.
  }
}

/** Une fiche vient de s'ouvrir, par n'importe quel chemin. `address` : l'adresse affichée.
 *
 * La recherche a pu retenir juste avant un élément plus précis, que la même fiche montre (un
 * dataset ouvre son domaine, un document son contrat) : il reste en tête, c'est lui que la
 * personne a ouvert. */
export function rememberOpened(person: string | null | undefined, spaceId: string | null, item: RecentItem, address: string): void {
  const head = readRecents(person, spaceId)[0]
  const sameScreen = head?.kind === 'document' && (head.url === item.url || (head.url === address && address.startsWith(`${item.url}?`)))
  if (sameScreen && head.documentType !== item.documentType) return
  rememberRecent(person, spaceId, item)
}
