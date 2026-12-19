// Le chemin d'un import par API sous l'adresse de base de sa connexion (ticket 06e4a2f2,
// epic « Connexions d'espace »). La déclaration cite une connexion d'API de l'espace et un
// chemin ; l'adresse appelée est toujours l'adresse de base suivie du chemin. Reprend la
// vérification du serveur (`backend/src/ossie_studio/imports/api_target.py`) pour dire
// l'erreur sous le champ avant tout envoi ; le serveur reste juge, et refuse de nouveau à
// chaque appel.

/** Le chemin sortirait de l'adresse de base (`//hôte`, adresse complète, `..`, même encodés). */
export const PATH_OUTSIDE = 'import_api_path_outside'
/** Le chemin est mal écrit (sans `/` en tête, paramètres, espace ou caractère de contrôle). */
export const PATH_INVALID = 'import_api_path_invalid'
export type PathProblem = typeof PATH_OUTSIDE | typeof PATH_INVALID

const MAX_PATH = 2000
// Au-delà, un chemin encore encodé est refusé plutôt que décodé sans fin.
const MAX_DECODE = 5

/** Le texte décodé jusqu'à ce qu'il ne change plus ; null s'il change encore, ou s'il
 * est mal encodé. */
function decoded(text: string): string | null {
  let current = text
  for (let pass = 0; pass < MAX_DECODE; pass++) {
    let clear: string
    try {
      clear = decodeURIComponent(current)
    } catch {
      return null
    }
    if (clear === current) return current
    current = clear
  }
  return null
}

function segmentsEscape(path: string): boolean {
  return path.includes('\\') || path.split('/').some((part) => part === '.' || part === '..')
}

/** Un caractère de contrôle, ou (`spaces`) un espace écrit en clair. */
function hasControl(text: string, spaces = true): boolean {
  return [...text].some((c) => {
    const code = c.codePointAt(0) ?? 0
    return code < 32 || code === 127 || (code >= 0x80 && code < 0xa0) || (spaces && /\s/.test(c))
  })
}

/** Ce qui ne va pas dans le chemin, comme le serveur ; null s'il convient. Vide :
 * l'adresse de base même. */
export function checkPath(path: string): PathProblem | null {
  if (path === '') return null
  if (path.length > MAX_PATH) return PATH_INVALID
  const head = path.split('/', 1)[0]
  if (head.includes(':') || path.startsWith('//') || path.includes('\\')) return PATH_OUTSIDE
  if (!path.startsWith('/') || path.includes('?') || path.includes('#') || hasControl(path)) return PATH_INVALID
  const clear = decoded(path)
  if (clear === null || clear.startsWith('//') || segmentsEscape(clear)) return PATH_OUTSIDE
  if (hasControl(clear, false)) return PATH_INVALID
  return null
}

/** L'adresse appelée : l'adresse de base de la connexion suivie du chemin. */
export function joinBase(base: string, path: string): string {
  return base.replace(/\/+$/, '') + path
}

/** Le chemin qui, joint à `base`, redonne `url` (même schéma, hôte et port, sous le chemin
 * de base, sans paramètres) ; null sinon. Sert au préremplissage depuis un contrat :
 * l'adresse que décrit le contrat, rapportée à la connexion choisie. */
export function pathUnder(url: string, base: string): string | null {
  let target: URL
  let origin: URL
  try {
    target = new URL(url)
    origin = new URL(base)
  } catch {
    return null
  }
  if (target.protocol !== origin.protocol || target.host.toLowerCase() !== origin.host.toLowerCase()) return null
  if (target.search || target.hash || target.username || target.password) return null
  const prefix = origin.pathname.replace(/\/+$/, '')
  const path = target.pathname
  let rest: string
  if (!prefix) rest = path === '/' ? '' : path
  else if (path === prefix) rest = ''
  else if (path.startsWith(`${prefix}/`)) rest = path.slice(prefix.length)
  else return null
  return checkPath(rest) === null ? rest : null
}

/** Le chemin d'une adresse complète (l'ancien format), pour proposer sa conversion :
 * le chemin seul, ses paramètres à part. */
export function splitLegacyUrl(url: string): { path: string; query: [string, string][] } | null {
  try {
    const parsed = new URL(url)
    return { path: parsed.pathname === '/' ? '' : parsed.pathname, query: [...parsed.searchParams.entries()] }
  } catch {
    return null
  }
}

/** Le chemin proposé pour une ancienne adresse complète `url` sous l'adresse de base `base`
 * de la connexion choisie : son chemin sous la base quand l'adresse y est, sinon son chemin
 * complet (à vérifier) ; null si l'adresse est illisible. */
export function legacyPathFor(url: string, base: string): string | null {
  const split = splitLegacyUrl(url)
  if (!split) return null
  if (!base) return split.path
  return pathUnder(url.split(/[?#]/, 1)[0], base) ?? split.path
}
