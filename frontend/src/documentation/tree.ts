import type { DocumentationDirectory, DocumentationDocument, DocumentationNature } from '../apiClient'
import { asciiLower } from '../slug'
import { natureOf } from './virtual'

// L'arborescence de l'espace Documentation (ticket ecd59686), calculée à l'écran d'après
// la réponse du serveur : répertoires imbriqués, documents rangés dedans, filtres par
// nature et par texte. Fonctions pures : l'écran ne fait que les afficher.

/** Les natures d'un document, dans l'ordre des filtres. Un document local à un thème
 *  (ticket 5c0bd047) est un document local : son pictogramme seul le distingue. */
export const NATURES: DocumentationNature[] = ['local', 'raw_copy', 'link']

export interface DocFilters {
  /** Vide : toutes les natures. */
  natures: DocumentationNature[]
  text: string
}

export const NO_FILTER: DocFilters = { natures: [], text: '' }

export function hasFilter(filters: DocFilters): boolean {
  return filters.natures.length > 0 || filters.text.trim() !== ''
}

/** Ce qui se cherche d'une ligne : son titre, son identité, pour un lien son URL, pour un
 *  document de contrat le nom du contrat. D'une ligne de thème (ticket 5c0bd047) : son
 *  titre, l'identité de l'élément, le nom du type d'un objet, le label du thème. */
function searched(document: DocumentationDocument): string[] {
  const entry = document.theme
  if (!entry) return [document.title, document.id, document.url ?? '', document.contract?.name ?? '']
  const own = entry.kind === 'local' ? [entry.document.slug] : [entry.element.id, entry.element.object_type_title ?? '']
  return [document.title, document.url ?? '', entry.label, ...own]
}

/**
 * Un filtre de nature ne retient que les documents de cette nature : une ligne de thème qui
 * n'est pas un document (objet, modèle, séquence, processus, décision, référence cassée ou
 * non visible) n'en a pas, et s'efface dès qu'un filtre de nature est posé. Le texte cherché
 * s'applique à toutes les lignes, sans casse ni accents.
 */
export function matchesFilters(document: DocumentationDocument, filters: DocFilters): boolean {
  if (filters.natures.length > 0) {
    const nature = natureOf(document)
    if (nature === null || !filters.natures.includes(nature)) return false
  }
  const text = asciiLower(filters.text.trim())
  if (!text) return true
  return searched(document).some((value) => asciiLower(value).includes(text))
}

export interface DirectoryNode {
  kind: 'directory'
  id: string
  title: string
  /** Absent : un répertoire que la liste du serveur ne nomme pas (déduit d'un document). */
  directory: DocumentationDirectory | null
  children: TreeNode[]
  /** Documents retenus par les filtres, dans le répertoire et sous lui. */
  count: number
}

export interface DocumentNode {
  kind: 'document'
  id: string
  title: string
  document: DocumentationDocument
}

export type TreeNode = DirectoryNode | DocumentNode

export function directoryTitle(directory: Pick<DocumentationDirectory, 'title' | 'slug'>): string {
  return directory.title || directory.slug
}

/** Le répertoire parent d'une identité (`a/b/c` → `a/b`) ; vide à la racine. */
export function parentOf(id: string): string {
  const cut = id.lastIndexOf('/')
  return cut < 0 ? '' : id.slice(0, cut)
}

/** Les répertoires au-dessus d'une identité, du plus haut au plus proche. */
export function ancestorsOf(id: string): string[] {
  const out: string[] = []
  let current = parentOf(id)
  while (current) {
    out.unshift(current)
    current = parentOf(current)
  }
  return out
}

function byTitle(a: { title: string; id: string }, b: { title: string; id: string }): number {
  return a.title.localeCompare(b.title, undefined, { sensitivity: 'base', numeric: true }) || a.id.localeCompare(b.id)
}

/** L'ordre dans un répertoire : les vrais répertoires, les répertoires virtuels, les documents. */
function rank(node: TreeNode): number {
  return node.kind === 'document' ? 2 : node.directory?.virtual ? 1 : 0
}

/** La place qu'un répertoire se donne parmi ses voisins (les répertoires par type d'un
 *  thème : l'ordre de l'écran du thème) ; sans elle, l'ordre des noms. */
function place(node: TreeNode): number {
  return node.kind === 'directory' ? (node.directory?.order ?? 0) : 0
}

/**
 * Les nœuds de la racine. Dans chaque répertoire : les sous-répertoires d'abord (les
 * virtuels après les vrais), puis les documents, chacun trié par nom affiché. Avec un
 * filtre, un répertoire sans document retenu disparaît ; sans filtre, les répertoires
 * vides restent (on peut y créer).
 */
export function buildTree(
  directories: DocumentationDirectory[],
  documents: DocumentationDocument[],
  filters: DocFilters = NO_FILTER,
): TreeNode[] {
  const filtered = hasFilter(filters)
  const nodes = new Map<string, DirectoryNode>()
  const node = (id: string): DirectoryNode => {
    let found = nodes.get(id)
    if (!found) {
      found = { kind: 'directory', id, title: id.slice(id.lastIndexOf('/') + 1), directory: null, children: [], count: 0 }
      nodes.set(id, found)
    }
    return found
  }
  for (const directory of directories) {
    const entry = node(directory.id)
    entry.directory = directory
    entry.title = directoryTitle(directory)
  }
  const root: TreeNode[] = []
  const childrenOf = (id: string): TreeNode[] => (id ? node(id).children : root)
  for (const document of documents) {
    if (!matchesFilters(document, filters)) continue
    childrenOf(document.directory).push({ kind: 'document', id: document.id, title: document.title, document })
    // Son répertoire et ceux du dessus : pas d'après son identité, qui peut porter des `/`
    // de plus (une ligne de thème se termine par l'identité de l'élément).
    const above = document.directory ? [...ancestorsOf(document.directory), document.directory] : []
    for (const ancestor of above) node(ancestor).count += 1
  }
  // Les répertoires se rattachent à leur parent une fois tous connus (un répertoire
  // déduit d'un document peut créer ses parents en chemin).
  for (const id of [...nodes.keys()]) for (const ancestor of ancestorsOf(id)) node(ancestor)
  for (const entry of nodes.values()) {
    if (filtered && entry.count === 0) continue
    childrenOf(parentOf(entry.id)).push(entry)
  }
  const sort = (list: TreeNode[]) => {
    list.sort((a, b) => rank(a) - rank(b) || place(a) - place(b) || byTitle(a, b))
    for (const item of list) if (item.kind === 'directory') sort(item.children)
  }
  sort(root)
  return root
}

/** Les nœuds visibles, dans l'ordre de l'écran (déplacement au clavier). */
export function visibleNodes(nodes: TreeNode[], closed: ReadonlySet<string>): TreeNode[] {
  const out: TreeNode[] = []
  const walk = (list: TreeNode[]) => {
    for (const item of list) {
      out.push(item)
      if (item.kind === 'directory' && !closed.has(item.id)) walk(item.children)
    }
  }
  walk(nodes)
  return out
}

export interface DirectoryChoice {
  id: string
  /** Le chemin lisible : « Architecture › Guides ». */
  label: string
  depth: number
}

/** Les répertoires où ranger un document, la racine en tête (libellé vide : l'écran le nomme). */
export function directoryChoices(directories: DocumentationDirectory[]): DirectoryChoice[] {
  const titles = new Map(directories.map((d) => [d.id, directoryTitle(d)]))
  const label = (id: string) =>
    [...ancestorsOf(id), id].map((part) => titles.get(part) ?? part.slice(part.lastIndexOf('/') + 1)).join(' › ')
  const choices = directories.map((d) => ({ id: d.id, label: label(d.id), depth: d.id.split('/').length }))
  choices.sort((a, b) => a.label.localeCompare(b.label, undefined, { sensitivity: 'base', numeric: true }))
  return [{ id: '', label: '', depth: 0 }, ...choices]
}

/** Ce qu'un répertoire contient directement et sous lui (confirmation de suppression). */
export function directoryContent(
  id: string,
  directories: DocumentationDirectory[],
  documents: DocumentationDocument[],
): { documents: number; directories: number } {
  const inside = (candidate: string) => candidate === id || candidate.startsWith(`${id}/`)
  return {
    documents: documents.filter((d) => inside(d.directory)).length,
    directories: directories.filter((d) => d.id !== id && inside(d.id)).length,
  }
}

/** Le nœud d'un répertoire dans l'arborescence calculée, ou null (filtré, ou absent). */
export function findDirectoryNode(nodes: TreeNode[], id: string): DirectoryNode | null {
  for (const node of nodes) {
    if (node.kind !== 'directory') continue
    if (node.id === id) return node
    if (id.startsWith(`${node.id}/`)) return findDirectoryNode(node.children, id)
  }
  return null
}

/** Le répertoire lui-même s'il existe, sinon son plus proche parent existant ; vide : la racine. */
export function nearestDirectory(id: string, directories: DocumentationDirectory[]): string {
  const known = new Set(directories.map((d) => d.id))
  let current = id
  while (current && !known.has(current)) current = parentOf(current)
  return current
}
