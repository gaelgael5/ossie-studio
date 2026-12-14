import { YAMLParseError, parse } from 'yaml'
import type { ContratFilesColumn, ContratFilesValueList } from '../apiClient'

// Importer des colonnes depuis un schéma (Gael, 14/12/2026) : à côté de « Coller depuis un
// tableur », la personne colle ou charge un JSON Schema, en JSON ou en YAML — par exemple
// celui copié depuis la fiche d'un objet de la collecte (« Copier le schéma ») — pour en
// faire les colonnes d'un fichier de contrat au lieu de les saisir une à une.
//
// Une propriété de la racine du schéma devient une colonne : son nom, son type, sa longueur
// maximale, son motif, son exemple et sa description ; elle est obligatoire quand le schéma
// la met dans `required`. Rien n'est deviné en silence : une propriété qui ne tient pas dans
// une colonne (objet, liste, renvoi à un autre objet, type absent ou multiple) n'est pas
// importée et l'écran dit pourquoi.
//
// Les valeurs permises (`enum`) d'une colonne deviennent une liste de valeurs nouvelle,
// rattachée à la colonne (Gael, 14/12/2026 : « oui crée la liste de valeurs ») : sa clé vient
// du nom de la colonne, sans reprendre celle d'une liste existante. Des valeurs que le contrat
// refuserait (vide, sur plusieurs lignes, blanc au bord, en double) ne font pas de liste :
// l'écran les montre, à reprendre à la main.

/** Au-delà, c'est une erreur de fichier (une spécification tient en quelques dizaines). */
export const SCHEMA_MAX_COLUMNS = 500

/** Un schéma tient en bien moins ; au-delà, ce n'est pas le bon fichier. */
export const SCHEMA_MAX_BYTES = 2 * 1024 * 1024

/** Pourquoi une propriété n'est pas importée. */
export type SchemaSkipReason = 'object' | 'list' | 'reference' | 'untyped' | 'ambiguous' | 'name_taken'

export interface SchemaSkipped {
  name: string
  reason: SchemaSkipReason
  /** Ce qui l'explique : la cible d'un renvoi, les types possibles. */
  detail: string
}

export interface SchemaReading {
  /** Une colonne à valeurs permises cite sa liste nouvelle (`list_key`). */
  columns: ContratFilesColumn[]
  /** Les listes de valeurs nouvelles, une par colonne à valeurs permises. */
  lists: ContratFilesValueList[]
  skipped: SchemaSkipped[]
  /** Les parents (`allOf` + `$ref`) : leurs champs ne sont pas dans ce schéma. */
  inherited: string[]
  /** Les valeurs permises d'une colonne que le contrat refuserait en liste. */
  unlisted: { name: string; values: string[] }[]
}

export type SchemaReadError = 'unreadable' | 'not_object' | 'no_properties'

export type SchemaRead = { ok: true; reading: SchemaReading } | { ok: false; error: SchemaReadError; detail: string }

type Json = Record<string, unknown>

function isObject(value: unknown): value is Json {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** Un exemple, une valeur permise : une valeur simple, en texte. */
function scalar(value: unknown): string | null {
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  return null
}

/** Le texte, lu en JSON ou en YAML (JSON en est un cas particulier). */
function parseDocument(text: string): { ok: true; value: unknown } | { ok: false; detail: string } {
  try {
    return { ok: true, value: parse(text) as unknown }
  } catch (error) {
    if (error instanceof YAMLParseError) return { ok: false, detail: error.message.split('\n')[0] }
    return { ok: false, detail: error instanceof Error ? error.message : String(error) }
  }
}

/** Les propriétés de la racine : celles du schéma, de ses `allOf` en ligne, ou des éléments
 * d'une liste (`type: array` + `items`). */
function rootOf(document: Json): { properties: [string, unknown][]; required: Set<string>; inherited: string[] } {
  const root = document.type === 'array' && isObject(document.items) ? document.items : document
  const properties: [string, unknown][] = []
  const required = new Set<string>()
  const inherited: string[] = []
  const take = (part: Json) => {
    if (isObject(part.properties)) properties.push(...Object.entries(part.properties))
    if (Array.isArray(part.required)) for (const name of part.required) if (typeof name === 'string') required.add(name)
  }
  for (const member of Array.isArray(root.allOf) ? root.allOf : []) {
    if (!isObject(member)) continue
    if (typeof member.$ref === 'string') inherited.push(member.$ref)
    else take(member)
  }
  take(root)
  return { properties, required, inherited }
}

/** La propriété sans une de ses clés : ce qui l'accompagne (description…) l'emporte sur la
 * branche retenue. */
function without(property: Json, key: string): Json {
  return Object.fromEntries(Object.entries(property).filter(([k]) => k !== key))
}

/** Le schéma d'une propriété sans ses variantes `null` : `anyOf` / `oneOf` à une seule
 * branche non nulle, `allOf` d'un seul membre, `type: [string, "null"]`. */
function unwrapped(property: Json): Json | { ambiguous: string } {
  for (const key of ['anyOf', 'oneOf'] as const) {
    const branches = property[key]
    if (!Array.isArray(branches)) continue
    const kept = branches.filter((b) => !(isObject(b) && b.type === 'null'))
    if (kept.length !== 1 || !isObject(kept[0])) return { ambiguous: kept.map(describe).join(', ') }
    return unwrapped({ ...kept[0], ...without(property, key) })
  }
  if (Array.isArray(property.allOf) && property.allOf.length === 1 && isObject(property.allOf[0]) && property.type === undefined) {
    return unwrapped({ ...(property.allOf[0] as Json), ...without(property, 'allOf') })
  }
  if (Array.isArray(property.type)) {
    const types = property.type.filter((t) => t !== 'null')
    if (types.length !== 1) return { ambiguous: types.map(String).join(', ') }
    return { ...property, type: types[0] }
  }
  return property
}

/** Une branche, pour dire quels types étaient possibles. */
function describe(branch: unknown): string {
  if (!isObject(branch)) return '?'
  if (typeof branch.$ref === 'string') return branch.$ref
  if (typeof branch.type === 'string') return branch.type
  return '?'
}

/** Le type de colonne d'une propriété, ou pourquoi elle ne tient pas dans une colonne. */
function columnType(property: Json): { type: string } | { reason: SchemaSkipReason; detail: string } {
  if (typeof property.$ref === 'string') return { reason: 'reference', detail: property.$ref }
  if (typeof property['x-unresolved-type'] === 'string' && property.type === undefined) {
    return { reason: 'reference', detail: property['x-unresolved-type'] }
  }
  let type = property.type
  if (type === undefined && Array.isArray(property.enum) && property.enum.length > 0) {
    // Une énumération sans type : celui de toutes ses valeurs, quand elles l'ont en commun.
    if (property.enum.every((v) => typeof v === 'string')) type = 'string'
    else if (property.enum.every((v) => Number.isInteger(v))) type = 'integer'
  }
  if (type === undefined && isObject(property.properties)) type = 'object'
  if (type === undefined && property.items !== undefined) type = 'array'
  switch (type) {
    case 'string':
      if (property.format === 'date') return { type: 'date' }
      if (property.format === 'date-time') return { type: 'date-heure' }
      return { type: 'texte' }
    case 'integer':
      return { type: 'entier' }
    case 'number':
      return { type: 'decimal' }
    case 'boolean':
      return { type: 'booleen' }
    case 'object':
      return { reason: 'object', detail: '' }
    case 'array':
      return { reason: 'list', detail: '' }
    default:
      return { reason: 'untyped', detail: '' }
  }
}

/** Une propriété importable, en colonne. */
function column(name: string, property: Json, type: string, required: boolean): ContratFilesColumn {
  const maxLength = property.maxLength
  const length = type === 'texte' && Number.isInteger(maxLength) && (maxLength as number) > 0 ? (maxLength as number) : null
  // Le motif, sinon le format nommé d'un texte (uuid, email…) ; date et date-heure le
  // portent déjà dans leur type.
  const pattern = typeof property.pattern === 'string' ? property.pattern : ''
  const named = type === 'texte' && typeof property.format === 'string' ? property.format : ''
  const examples = Array.isArray(property.examples) ? property.examples : []
  const example = scalar(examples[0]) ?? scalar(property.example) ?? ''
  return {
    name,
    type,
    length,
    format: pattern || named,
    example,
    description: typeof property.description === 'string' ? property.description.trim() : '',
    obligation: required ? 'obligatoire' : 'facultative',
    list_key: '',
    multiple: null,
  }
}

/** Une valeur de liste comme le contrat l'accepte : une ligne, sans blanc au bord. */
const LIST_VALUE = /^\S(?:[^\n\r]*\S)?$/

function listable(values: string[]): boolean {
  return values.length > 0 && values.every((v) => LIST_VALUE.test(v)) && new Set(values).size === values.length
}

/** La clé d'une liste tirée du nom d'une colonne : minuscules, chiffres et tirets simples
 * (`EtatCommande` → `etat-commande`) ; suffixée (`-2`, `-3`…) quand elle est prise. */
export function listKey(name: string, taken: ReadonlySet<string>): string {
  const base =
    name
      .replace(/([a-z0-9])([A-Z])/g, '$1-$2')
      .normalize('NFD')
      .replace(/[\u0300-\u036f]/g, '')
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '') || 'liste'
  let key = base
  for (let rank = 2; taken.has(key); rank += 1) key = `${base}-${rank}`
  return key
}

/** Les colonnes que donne un schéma, et ce qui n'en devient pas une. `existing` : les noms
 * des colonnes déjà dans le fichier ; `existingLists` : les clés des listes du contrat ;
 * `columnTypes` : les types qu'accepte le contrat. */
export function readSchemaColumns(
  text: string,
  options: { existing: string[]; existingLists?: string[]; columnTypes: string[] },
): SchemaRead {
  const parsed = parseDocument(text)
  if (!parsed.ok) return { ok: false, error: 'unreadable', detail: parsed.detail }
  if (!isObject(parsed.value)) return { ok: false, error: 'not_object', detail: '' }
  const { properties, required, inherited } = rootOf(parsed.value)
  if (properties.length === 0 && inherited.length === 0) return { ok: false, error: 'no_properties', detail: '' }
  const existing = new Set(options.existing)
  const seen = new Set<string>()
  const reading: SchemaReading = { columns: [], lists: [], skipped: [], inherited, unlisted: [] }
  let enums: { name: string; values: string[] }[] = []
  for (const [name, raw] of properties) {
    // Une propriété redite (par un `allOf` puis par le schéma) : la dernière l'emporte.
    if (seen.has(name)) {
      reading.columns = reading.columns.filter((c) => c.name !== name)
      reading.skipped = reading.skipped.filter((s) => s.name !== name)
      enums = enums.filter((e) => e.name !== name)
    }
    seen.add(name)
    if (existing.has(name)) {
      reading.skipped.push({ name, reason: 'name_taken', detail: '' })
      continue
    }
    const property = isObject(raw) ? unwrapped(raw) : {}
    if ('ambiguous' in property) {
      reading.skipped.push({ name, reason: 'ambiguous', detail: String(property.ambiguous) })
      continue
    }
    const typed = columnType(property)
    if ('reason' in typed) {
      reading.skipped.push({ name, ...typed })
      continue
    }
    if (!options.columnTypes.includes(typed.type)) {
      reading.skipped.push({ name, reason: 'untyped', detail: '' })
      continue
    }
    reading.columns.push(column(name, property, typed.type, required.has(name)))
    if (Array.isArray(property.enum)) {
      // `null` dit seulement que la colonne peut rester vide : ce n'est pas une valeur.
      const values = property.enum.map(scalar).filter((v): v is string => v !== null)
      if (values.length > 0) enums.push({ name, values })
    }
  }
  const taken = new Set(options.existingLists ?? [])
  for (const { name, values } of enums) {
    if (!listable(values)) {
      reading.unlisted.push({ name, values })
      continue
    }
    const key = listKey(name, taken)
    taken.add(key)
    reading.lists.push({ key, name, description: '', values: values.map((value) => ({ value, description: '' })) })
    reading.columns = reading.columns.map((c) => (c.name === name ? { ...c, list_key: key } : c))
  }
  return { ok: true, reading }
}
