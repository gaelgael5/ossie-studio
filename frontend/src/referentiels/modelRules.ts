import { YAMLParseError, parse, stringify } from 'yaml'

/** Modèle d'un référentiel : un JSON Schema de type objet, clé sous `x-key`. */
export type RefModel = Record<string, unknown> & {
  properties?: Record<string, Record<string, unknown>>
  required?: string[]
  'x-key'?: string[]
  /** Tags libres du référentiel (ticket 43478978). */
  'x-tags'?: string[]
  /** À usage interne de l'application (ticket 46a4c5cb). */
  'x-interne'?: boolean
  /** La propriété qui donne le libellé d'une valeur (ticket 16802124). */
  'x-label'?: string
}

/** La propriété qui sert de label, null sans label. */
export function modelLabel(model: RefModel): string | null {
  const label = model['x-label']
  return typeof label === 'string' && label !== '' ? label : null
}

/** Le modèle avec ce label ; « Aucun » (null) retire `x-label` du fichier : sans label,
 *  la clé s'affiche comme avant (ticket 16802124). */
export function withLabel(model: RefModel, label: string | null): RefModel {
  const next: RefModel = { ...model }
  if (label) next['x-label'] = label
  else delete next['x-label']
  return next
}

/** Le référentiel est-il à usage interne de l'application ? */
export function modelInternal(model: RefModel): boolean {
  return model['x-interne'] === true
}

/** Le modèle avec ce réglage ; faux, `x-interne` disparaît du fichier. */
export function withInternal(model: RefModel, internal: boolean): RefModel {
  const next: RefModel = { ...model }
  if (internal) next['x-interne'] = true
  else delete next['x-interne']
  return next
}

/** Longueur maximale d'un tag (la même règle que le serveur). */
export const MAX_TAG_LENGTH = 40

/** Les tags du modèle (liste vide sans tags). */
export function modelTags(model: RefModel): string[] {
  return Array.isArray(model['x-tags']) ? model['x-tags'].filter((t) => typeof t === 'string') : []
}

/** Le modèle avec ces tags ; sans tag, `x-tags` disparaît du fichier. */
export function withTags(model: RefModel, tags: string[]): RefModel {
  const next: RefModel = { ...model }
  if (tags.length > 0) next['x-tags'] = tags
  else delete next['x-tags']
  return next
}

/** Pourquoi ce tag ne peut pas s'ajouter (null : il peut). */
export function tagProblem(tags: string[], tag: string): 'empty' | 'too_long' | 'duplicate' | null {
  if (!tag) return 'empty'
  if (tag.length > MAX_TAG_LENGTH) return 'too_long'
  if (tags.some((t) => t.toLocaleLowerCase() === tag.toLocaleLowerCase())) return 'duplicate'
  return null
}

/** Le modèle lu dans le YAML, ou pourquoi il ne se lit pas (ligne et colonne). */
export type Parsed = { ok: true; model: RefModel } | { ok: false; message: string }

const SIMPLE_TYPES = new Set(['string', 'integer', 'number', 'boolean'])

export function parseModel(text: string): Parsed {
  try {
    const value: unknown = parse(text)
    if (value === null || typeof value !== 'object' || Array.isArray(value)) {
      return { ok: false, message: 'object expected' }
    }
    return { ok: true, model: value as RefModel }
  } catch (err) {
    if (err instanceof YAMLParseError) {
      const at = err.linePos?.[0]
      return { ok: false, message: at ? `${at.line}:${at.col} ${err.code}` : err.message }
    }
    return { ok: false, message: String(err) }
  }
}

/** Le modèle en YAML, dans l'ordre de ses clés (comme le serveur). */
export function modelText(model: RefModel): string {
  return stringify(model, { lineWidth: 0 })
}

export function modelKey(model: RefModel): string[] {
  return Array.isArray(model['x-key']) ? model['x-key'].filter((k) => typeof k === 'string') : []
}

/** Propriétés de premier niveau qui peuvent entrer dans la clé : simples (chaîne,
 * date, énumération, entier, nombre, booléen), jamais un objet ou un tableau. */
export function simpleProperties(model: RefModel): string[] {
  return Object.entries(model.properties ?? {})
    .filter(([, schema]) => SIMPLE_TYPES.has(String(schema?.type ?? '')))
    .map(([name]) => name)
}

/** La clé posée : liste ordonnée de propriétés simples, toutes obligatoires. */
export function withKey(model: RefModel, key: string[]): RefModel {
  const required = [...(model.required ?? [])]
  for (const name of key) if (!required.includes(name)) required.push(name)
  return { ...model, 'x-key': key, required }
}

export type KeyViolation = {
  kind: 'removed' | 'optional' | 'not_simple' | 'label_removed' | 'label_not_simple'
  property: string
}

/** Une modification qui retirerait une propriété de la clé, la rendrait
 * facultative, ou en ferait un objet ou un tableau : la première violation, ou null. */
export function keyViolation(next: RefModel, key: string[]): KeyViolation | null {
  const properties = next.properties ?? {}
  const required = next.required ?? []
  for (const property of key) {
    const schema = properties[property]
    if (schema === undefined) return { kind: 'removed', property }
    if (!SIMPLE_TYPES.has(String(schema?.type ?? ''))) return { kind: 'not_simple', property }
    if (!required.includes(property)) return { kind: 'optional', property }
  }
  return null
}

/** La garde du label (ticket 16802124, critère 8) : la même que celle de la clé — la
 *  propriété du label ne se supprime pas et ne devient pas un objet ou un tableau tant
 *  qu'elle est le label (le renommage la fait suivre, `fromVisual`). Sans l'obligation :
 *  une valeur au label vide montre sa clé. */
export function labelViolation(next: RefModel): KeyViolation | null {
  const label = modelLabel(next)
  if (label === null) return null
  const schema = (next.properties ?? {})[label]
  if (schema === undefined) return { kind: 'label_removed', property: label }
  if (!SIMPLE_TYPES.has(String(schema?.type ?? ''))) return { kind: 'label_not_simple', property: label }
  return null
}

/** La première violation de la clé, puis du label. */
export function modelViolation(next: RefModel, key: string[]): KeyViolation | null {
  return keyViolation(next, key) ?? labelViolation(next)
}

/** Ce que l'éditeur visuel renvoie, avec la clé et les annotations de premier
 * niveau du modèle courant : la clé se règle dans le bandeau, jamais dans l'éditeur
 * (qui ignore `x-key`). */
export function fromVisual(current: RefModel, visual: Record<string, unknown>): RefModel {
  const next: RefModel = { ...visual }
  if (current['x-key'] !== undefined) next['x-key'] = current['x-key']
  // Les tags se règlent dans leur bandeau, comme la clé (ticket 43478978).
  if (current['x-tags'] !== undefined) next['x-tags'] = current['x-tags']
  // L'usage interne se règle dans son bandeau (ticket 46a4c5cb).
  if (current['x-interne'] !== undefined) next['x-interne'] = current['x-interne']
  // Le label se règle dans son bandeau (ticket 16802124) : sans cette ligne, la
  // première modification dans l'éditeur visuel le ferait disparaître.
  if (current['x-label'] !== undefined) next['x-label'] = current['x-label']
  // Renommage (bug 38bc8dc0) : une seule propriété disparaît et une seule
  // apparaît. Sans cela, renommer `code` (dans la clé) se lisait comme sa
  // suppression, la garde refusait et l'éditeur revenait à l'ancien nom. La clé
  // et `required` suivent le nouveau nom, à la même place.
  const rename = renamedProperty(current, next)
  if (rename) {
    const [from, to] = rename
    const swap = (names: string[]) => names.map((n) => (n === from ? to : n))
    if (Array.isArray(next['x-key'])) next['x-key'] = swap(next['x-key'])
    // Le label suit le renommage comme la clé (ticket 16802124, critère 8).
    if (next['x-label'] === from) next['x-label'] = to
    if (Array.isArray(next.required)) {
      next.required = [...new Set(swap(next.required))]
    } else if (current.required?.includes(from)) {
      next.required = swap(current.required)
    }
  }
  for (const annotation of ['title', 'description'] as const) {
    if (next[annotation] === undefined && current[annotation] !== undefined) {
      next[annotation] = current[annotation]
    }
  }
  return next
}

/** (ancien nom, nouveau nom) si une seule propriété de premier niveau a changé
 * de nom entre deux versions du modèle, sinon null. */
export function renamedProperty(before: RefModel, after: RefModel): [string, string] | null {
  const old = Object.keys(before.properties ?? {})
  const now = Object.keys(after.properties ?? {})
  const gone = old.filter((n) => !now.includes(n))
  const added = now.filter((n) => !old.includes(n))
  return gone.length === 1 && added.length === 1 ? [gone[0], added[0]] : null
}
