// Modèle de la lecture facile d'un JSON Schema (ticket 91d29a37, refaite le 10/12/2026 à la
// demande de Gael : « sur la gauche les propriétés que l'on clique et à droite les infos sur
// ce que l'on a cliqué ; sur la gauche il faut gérer l'arborescence de l'objet »).
//
// L'arbre suit les `$ref` internes au fichier (`#/$defs/…`, `#/definitions/…`) : sans cela,
// un objet décrit dans `$defs` n'aurait aucune propriété sous lui et l'arborescence
// s'arrêterait au premier renvoi. Un `$ref` vers un autre fichier ou une adresse n'est PAS
// suivi : la version déposée est un fichier seul, et aller chercher une adresse ferait
// une requête depuis le navigateur du lecteur. Il est montré tel quel, « non résolu ».

import { fold, matchesBooleanQuery, parseBooleanQuery } from '../search/booleanQuery'

export type Schema = Record<string, unknown>

/** Au-delà, l'arbre s'arrête (schéma très profond) : le texte brut reste lisible. */
export const MAX_DEPTH = 12

export interface SchemaNode {
  /** Chemin unique dans l'arbre (`''` pour la racine), sert de clé et de sélection. Les noms
   * y sont encodés (`encodeURIComponent`) : une propriété nommée `a/b` ne crée pas de niveau. */
  id: string
  /** Nom de la propriété ; vide pour la racine et les variantes (libellé fait à l'affichage). */
  name: string
  /** Noms des ancêtres puis du nœud, pour le fil d'Ariane. */
  trail: string[]
  /** Le schéma du nœud, `$ref` interne suivi (ses mots-clés voisins gardés par-dessus). */
  schema: Schema
  /** Le `$ref` du nœud (celui des éléments pour un tableau), ou null. */
  ref: string | null
  /** `$ref` hors du fichier, ou introuvable dans le fichier. */
  refUnresolved: boolean
  /** Le `$ref` renvoie à un schéma déjà ouvert plus haut : l'arbre s'arrête ici. */
  cycle: boolean
  /** Profondeur maximale atteinte : les enfants ne sont pas montrés. */
  truncated: boolean
  required: boolean
  /** Une branche de `oneOf` / `anyOf`. */
  variant: { kind: 'oneOf' | 'anyOf'; index: number } | null
  children: SchemaNode[]
}

export function asSchema(value: unknown): Schema | null {
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as Schema) : null
}

/** Cible d'un pointeur JSON interne (`#/a/b`), ou null s'il sort du fichier ou n'existe pas. */
export function resolvePointer(root: Schema, ref: string): Schema | null {
  if (ref === '#') return root
  if (!ref.startsWith('#/')) return null
  let current: unknown = root
  for (const raw of ref.slice(2).split('/')) {
    let part: string
    try {
      part = decodeURIComponent(raw)
    } catch {
      return null
    }
    part = part.replace(/~1/g, '/').replace(/~0/g, '~')
    if (Array.isArray(current)) current = current[Number(part)]
    else if (current && typeof current === 'object') current = (current as Schema)[part]
    else return null
  }
  return asSchema(current)
}

interface Resolved {
  schema: Schema
  ref: string | null
  unresolved: boolean
  cycle: boolean
  /** Les `$ref` suivis pour arriver là, ajoutés à la chaîne des ancêtres. */
  chain: string[]
}

/** Suit les `$ref` internes d'un schéma. `chain` : les `$ref` déjà ouverts au-dessus, pour
 * arrêter un schéma récursif (une personne dont le `parent` est une personne). */
function follow(root: Schema, schema: Schema, chain: string[]): Resolved {
  let current = schema
  let firstRef: string | null = null
  const seen = [...chain]
  for (let hop = 0; hop < 20; hop += 1) {
    const ref = typeof current.$ref === 'string' ? current.$ref : null
    if (!ref) break
    firstRef ??= ref
    if (seen.includes(ref)) return { schema: current, ref: firstRef, unresolved: false, cycle: true, chain: seen }
    const target = resolvePointer(root, ref)
    if (!target) return { schema: current, ref: firstRef, unresolved: true, cycle: false, chain: seen }
    seen.push(ref)
    // Les mots-clés posés à côté du `$ref` (description, titre…) priment sur la cible.
    const { $ref: _dropped, ...siblings } = current
    void _dropped
    current = { ...target, ...siblings }
  }
  return { schema: current, ref: firstRef, unresolved: false, cycle: false, chain: seen }
}

/** Les éléments d'un tableau, `$ref` suivi. */
function itemsOf(root: Schema, schema: Schema, chain: string[]): Resolved | null {
  const items = asSchema(schema.items)
  return items ? follow(root, items, chain) : null
}

/** Ce qui porte les propriétés : le schéma lui-même, ou ses éléments pour un tableau. */
function holder(root: Schema, resolved: Resolved): Resolved {
  const items = itemsOf(root, resolved.schema, resolved.chain)
  const own = asSchema(resolved.schema.properties) || Array.isArray(resolved.schema.allOf)
  return !own && items ? items : resolved
}

/** Propriétés et obligatoires, `allOf` fusionné (chaque membre `$ref` suivi). */
function propertiesOf(root: Schema, resolved: Resolved): { properties: [string, Schema][]; required: Set<string> } {
  const properties = new Map<string, Schema>()
  const required = new Set<string>()
  const add = (schema: Schema) => {
    for (const [name, value] of Object.entries(asSchema(schema.properties) ?? {})) properties.set(name, asSchema(value) ?? {})
    if (Array.isArray(schema.required)) for (const name of schema.required) required.add(String(name))
  }
  add(resolved.schema)
  if (Array.isArray(resolved.schema.allOf)) {
    for (const member of resolved.schema.allOf) {
      const part = asSchema(member)
      if (!part) continue
      const followed = follow(root, part, resolved.chain)
      if (!followed.cycle) add(followed.schema)
    }
  }
  return { properties: [...properties.entries()], required }
}

function build(
  root: Schema,
  raw: Schema,
  meta: { id: string; name: string; trail: string[]; required: boolean; variant: SchemaNode['variant'] },
  chain: string[],
  depth: number,
): SchemaNode {
  let resolved = follow(root, raw, chain)
  let ref = resolved.ref
  let { unresolved, cycle } = resolved
  // Un tableau d'objets décrits ailleurs : le renvoi intéressant est celui des éléments.
  const items = itemsOf(root, resolved.schema, resolved.chain)
  if (!ref && items?.ref) ({ ref, unresolved, cycle } = { ref: items.ref, unresolved: items.unresolved, cycle: items.cycle })
  const node: SchemaNode = {
    ...meta,
    schema: resolved.schema,
    ref,
    refUnresolved: unresolved,
    cycle,
    truncated: false,
    children: [],
  }
  if (cycle || unresolved) return node
  if (depth >= MAX_DEPTH) {
    node.truncated = true
    return node
  }
  resolved = holder(root, resolved)
  const { properties, required } = propertiesOf(root, resolved)
  for (const [name, child] of properties) {
    node.children.push(
      build(root, child, { id: `${meta.id}/${encodeURIComponent(name)}`, name, trail: [...meta.trail, name], required: required.has(name), variant: null }, resolved.chain, depth + 1),
    )
  }
  for (const kind of ['oneOf', 'anyOf'] as const) {
    const branches = resolved.schema[kind]
    if (!Array.isArray(branches)) continue
    branches.forEach((branch, index) => {
      const part = asSchema(branch)
      if (!part) return
      node.children.push(
        build(root, part, { id: `${meta.id}/${kind}:${index}`, name: '', trail: [...meta.trail, `${kind} ${index + 1}`], required: false, variant: { kind, index } }, resolved.chain, depth + 1),
      )
    })
  }
  return node
}

/** L'arbre d'un JSON Schema, ou null si le document n'est pas un objet. */
export function buildSchemaTree(document: unknown, rootName: string): SchemaNode | null {
  const root = asSchema(document)
  if (!root) return null
  const name = typeof root.title === 'string' && root.title.trim() ? root.title : rootName
  return build(root, root, { id: '', name, trail: [name], required: false, variant: null }, [], 0)
}

/** Dernier segment d'un `$ref` : `#/$defs/Adresse` → `Adresse`. */
export function refName(ref: string): string {
  const last = ref.split('/').pop() || ref
  try {
    return decodeURIComponent(last).replace(/~1/g, '/').replace(/~0/g, '~')
  } catch {
    return last
  }
}

/** Le type tel qu'on le lit : `string`, `Adresse`, `Ligne[]`, `string | null`, `oneOf`… */
export function typeLabel(node: Pick<SchemaNode, 'schema' | 'ref'>): string {
  const schema = node.schema
  const type = schema.type
  const items = asSchema(schema.items)
  if (type === 'array' || (items && type === undefined)) {
    if (node.ref) return `${refName(node.ref)}[]`
    const inner = items ? typeLabel({ schema: items, ref: typeof items.$ref === 'string' ? items.$ref : null }) : ''
    return inner ? `${inner}[]` : 'array'
  }
  if (node.ref) return refName(node.ref)
  if (Array.isArray(type)) return type.join(' | ')
  if (typeof type === 'string') return type
  for (const key of ['oneOf', 'anyOf', 'allOf']) if (Array.isArray(schema[key])) return key
  if (Array.isArray(schema.enum)) return 'enum'
  if ('const' in schema) return 'const'
  if (asSchema(schema.properties)) return 'object'
  return ''
}

/** Tous les nœuds, dans l'ordre de l'arbre. */
export function walk(node: SchemaNode, out: SchemaNode[] = []): SchemaNode[] {
  out.push(node)
  for (const child of node.children) walk(child, out)
  return out
}

/** Les identifiants des ancêtres d'un nœud (`/a/b` → `''`, `/a`). */
export function ancestorIds(id: string): string[] {
  const parts = id.split('/').slice(1)
  return parts.map((_, i) => (i === 0 ? '' : `/${parts.slice(0, i).join('/')}`))
}

export interface SchemaFilter {
  /** Les nœuds dont le nom, le titre, la description ou le type correspond. */
  matches: Set<string>
  /** Les correspondances et leurs ancêtres : ce qu'il faut garder pour les atteindre. */
  keep: Set<string>
}

/** Cherche dans l'arbre avec la même grammaire que la liste des contrats (et / ou / non,
 * sans casse ni accents). Null quand la saisie ne demande rien : l'arbre reste entier.
 * La racine n'est jamais une correspondance : son nom est celui du schéma entier, la
 * compter ferait « trouver » tout l'arbre dès qu'on tape le nom du contrat. */
export function filterSchemaTree(tree: SchemaNode, text: string): SchemaFilter | null {
  const query = parseBooleanQuery(text)
  if (!query) return null
  const matches = new Set<string>()
  const keep = new Set<string>([''])
  for (const node of walk(tree)) {
    if (node.id === '') continue
    const title = typeof node.schema.title === 'string' ? node.schema.title : ''
    const description = typeof node.schema.description === 'string' ? node.schema.description : ''
    if (!matchesBooleanQuery(query, [node.name, title, description, typeLabel(node)])) continue
    matches.add(node.id)
    keep.add(node.id)
    for (const id of ancestorIds(node.id)) keep.add(id)
  }
  return { matches, keep }
}

/** Découpe un texte en morceaux, ceux qui contiennent un des mots (sans casse ni accents)
 * étant marqués. Le repli se fait caractère par caractère pour garder la correspondance
 * avec le texte d'origine : replier le texte entier changerait ses indices. */
export function highlightParts(text: string, words: string[]): { text: string; hit: boolean }[] {
  const needles = words.map(fold).filter(Boolean)
  if (needles.length === 0 || !text) return [{ text, hit: false }]
  let folded = ''
  const origin: number[] = []
  Array.from(text).reduce((index, char) => {
    for (const c of fold(char)) {
      folded += c
      origin.push(index)
    }
    return index + char.length
  }, 0)
  const marked = new Array<boolean>(text.length).fill(false)
  for (const needle of needles) {
    for (let at = folded.indexOf(needle); at !== -1; at = folded.indexOf(needle, at + 1)) {
      const from = origin[at]
      const last = origin[at + needle.length - 1]
      const end = last + (text.codePointAt(last)! > 0xffff ? 2 : 1)
      for (let i = from; i < end; i += 1) marked[i] = true
    }
  }
  const parts: { text: string; hit: boolean }[] = []
  for (let i = 0; i < text.length; i += 1) {
    const last = parts[parts.length - 1]
    if (last && last.hit === marked[i]) last.text += text[i]
    else parts.push({ text: text[i], hit: marked[i] })
  }
  return parts
}
