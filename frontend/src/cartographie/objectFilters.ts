import type { CartoObjectColumn, CartoObjectSummary } from '../apiClient'
import { asciiLower } from '../slug'

// Colonnes et filtres avancés de la vue Objets (ticket 7cbf87be, Gael : « ajouter une
// propriété alors que celle-ci n'existe pas sur tous les objets, et faire un filtre sur
// une valeur de cette propriété. La solution doit être générique »). Logique pure : quelles
// conditions, quels opérateurs selon le genre de la propriété, et si un objet les remplit.
//
// Le texte se compare sans la casse ni les accents (« blanc » trouve « Alice LEBLANC » et
// « LE BLANC alice ») : le cas pratique est de retrouver des variantes mal écrites. Une
// propriété tableau remplit la condition si au moins un élément la remplit. Plusieurs
// conditions se combinent en ET (le OU est hors ticket).

export type Kind = CartoObjectColumn['kind']
export type Op =
  | 'eq' | 'contains' | 'starts' | 'neq'
  | 'lt' | 'gt' | 'between'
  | 'before' | 'after'
  | 'true' | 'false'
  | 'in'
  | 'empty' | 'notempty'

export interface Condition {
  prop: string
  op: Op
  value?: string
  /** Seconde borne de « entre ». */
  to?: string
  /** « est parmi » : les valeurs choisies. */
  values?: string[]
}

/** Les propriétés de base, toujours proposées aux filtres. */
export const BASE_NAME = '@nom'
export const BASE_KEY = '@cle'
export const BASE_TYPE = '@type'
export const BASE_PROPS = [BASE_NAME, BASE_KEY, BASE_TYPE]

const BY_KIND: Record<Kind, Op[]> = {
  text: ['eq', 'contains', 'starts', 'neq'],
  number: ['eq', 'lt', 'gt', 'between'],
  date: ['before', 'after', 'between'],
  boolean: ['true', 'false'],
  list: ['in'],
}

export function opsFor(kind: Kind): Op[] {
  return [...BY_KIND[kind], 'empty', 'notempty']
}

/** Les opérateurs sans valeur à saisir. */
export function needsValue(op: Op): boolean {
  return !['empty', 'notempty', 'true', 'false'].includes(op)
}

function present(value: unknown): boolean {
  return value !== undefined && value !== null && value !== '' && !(Array.isArray(value) && value.length === 0)
}

/** La valeur d'une propriété (de base ou ajoutée) pour un objet. */
export function rawValue(o: CartoObjectSummary, prop: string, values: Record<string, Record<string, unknown>>): unknown {
  if (prop === BASE_NAME) return o.name
  if (prop === BASE_KEY) return o.key
  if (prop === BASE_TYPE) return o.type
  return values[o.ref]?.[prop]
}

const norm = (v: unknown) => asciiLower(String(v).trim())

function one(item: unknown, c: Condition): boolean {
  const v = c.value ?? ''
  switch (c.op) {
    case 'eq':
      return typeof item === 'number' ? item === Number(v) : norm(item) === norm(v)
    case 'contains':
      return norm(item).includes(norm(v))
    case 'starts':
      return norm(item).startsWith(norm(v))
    case 'lt':
      return Number(item) < Number(v)
    case 'gt':
      return Number(item) > Number(v)
    case 'before':
      return String(item).slice(0, 10) < v
    case 'after':
      return String(item).slice(0, 10) > v
    case 'between': {
      const to = c.to ?? ''
      if (typeof item === 'number' || (v !== '' && !Number.isNaN(Number(v)) && !/^\d{4}-/.test(v))) {
        return Number(item) >= Number(v) && Number(item) <= Number(to)
      }
      const day = String(item).slice(0, 10)
      return day >= v && day <= to
    }
    case 'true':
      return item === true || item === 'true'
    case 'false':
      return item === false || item === 'false'
    case 'in':
      return (c.values ?? []).some((x) => norm(x) === norm(item))
    default:
      return false
  }
}

export function matches(raw: unknown, c: Condition): boolean {
  const items = (Array.isArray(raw) ? raw : [raw]).filter(present)
  if (c.op === 'empty') return items.length === 0
  if (c.op === 'notempty') return items.length > 0
  // « n'est pas égal à » : aucun élément n'est égal (un objet sans valeur l'est donc).
  if (c.op === 'neq') return !items.some((item) => one(item, { ...c, op: 'eq' }))
  return items.some((item) => one(item, c))
}

export function filterObjects(
  objects: CartoObjectSummary[],
  conditions: Condition[],
  values: Record<string, Record<string, unknown>>,
): CartoObjectSummary[] {
  if (conditions.length === 0) return objects
  return objects.filter((o) => conditions.every((c) => matches(rawValue(o, c.prop, values), c)))
}

/** Tri sur une colonne ajoutée : les cellules vides à la fin, quel que soit le sens. */
export function compareColumn(a: unknown, b: unknown, dir: 1 | -1): number {
  const ea = !present(a)
  const eb = !present(b)
  if (ea || eb) return ea === eb ? 0 : ea ? 1 : -1
  const fa = Array.isArray(a) ? a[0] : a
  const fb = Array.isArray(b) ? b[0] : b
  const order =
    typeof fa === 'number' && typeof fb === 'number'
      ? fa - fb
      : String(fa).localeCompare(String(fb), undefined, { sensitivity: 'base', numeric: true })
  return order * dir
}

/** Les valeurs distinctes déjà présentes d'une propriété (complétion du champ valeur). */
export function knownValues(prop: string, objects: CartoObjectSummary[], values: Record<string, Record<string, unknown>>): string[] {
  const seen = new Set<string>()
  for (const o of objects) {
    const raw = rawValue(o, prop, values)
    for (const item of Array.isArray(raw) ? raw : [raw]) if (present(item)) seen.add(String(item))
  }
  return [...seen].sort((a, b) => a.localeCompare(b))
}

/** Garde ce qui vise une propriété qui existe encore (une propriété retirée d'un type
 *  fait tomber sa colonne et son filtre, sans erreur). */
export function prune<T extends { prop: string } | string>(items: T[], known: Set<string>): T[] {
  return items.filter((i) => {
    const prop = typeof i === 'string' ? i : i.prop
    return BASE_PROPS.includes(prop) || known.has(prop)
  })
}

/** Une condition relue du stockage du navigateur, ou null si elle est mal formée. */
export function asCondition(raw: unknown): Condition | null {
  if (!raw || typeof raw !== 'object') return null
  const c = raw as Record<string, unknown>
  if (typeof c.prop !== 'string' || typeof c.op !== 'string') return null
  return {
    prop: c.prop,
    op: c.op as Op,
    ...(typeof c.value === 'string' ? { value: c.value } : {}),
    ...(typeof c.to === 'string' ? { to: c.to } : {}),
    ...(Array.isArray(c.values) ? { values: c.values.filter((v): v is string => typeof v === 'string') } : {}),
  }
}
