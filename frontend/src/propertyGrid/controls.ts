// Epic « Property grid » (ticket 83c2cf15) : le contrôle d'une propriété se déduit de
// son schéma (JSON Schema), jamais d'un réglage écran par écran. Ces règles sont le
// socle commun de la fiche d'un objet de cartographie, du panneau de valeur des
// Référentiels et des inspecteurs (le contrôle déduit y est affiché en lecture seule).

export type Schema = Record<string, unknown>

export type Control =
  | 'segmented'
  | 'select'
  | 'scale'
  | 'number'
  | 'switch'
  | 'chips'
  | 'date'
  | 'datetime'
  | 'color'
  | 'textarea'
  | 'text'
  | 'object'
  | 'objectList'
  | 'unknown'

/** Une énumération de 4 valeurs ou moins : sélecteur segmenté ; au-delà, liste. */
export const SEGMENTED_MAX = 4
/** Un entier borné couvrant 10 valeurs ou moins : échelle ; au-delà, champ numérique. */
export const SCALE_MAX = 10
/** Un texte dont la longueur permise dépasse ce seuil se saisit dans une zone de texte. */
export const LONG_TEXT = 200

const COLOR_FORMATS = new Set(['color', 'hex-color'])
const LONG_FORMATS = new Set(['textarea', 'markdown', 'multiline'])

function typeOf(schema: Schema | undefined): string {
  const type = schema?.type
  if (Array.isArray(type)) return String(type.find((t) => t !== 'null') ?? '')
  return typeof type === 'string' ? type : ''
}

export function enumOf(schema: Schema | undefined): unknown[] | null {
  return Array.isArray(schema?.enum) ? (schema.enum as unknown[]) : null
}

export function itemsOf(schema: Schema | undefined): Schema | undefined {
  const items = schema?.items
  return items && typeof items === 'object' && !Array.isArray(items) ? (items as Schema) : undefined
}

/** Les bornes d'un entier, si elles couvrent une échelle (au plus `SCALE_MAX` valeurs). */
export function scaleOf(schema: Schema | undefined): { min: number; max: number } | null {
  if (typeOf(schema) !== 'integer') return null
  const min = schema?.minimum
  const max = schema?.maximum
  if (typeof min !== 'number' || typeof max !== 'number') return null
  if (!Number.isInteger(min) || !Number.isInteger(max) || max < min) return null
  return max - min + 1 <= SCALE_MAX ? { min, max } : null
}

export function isColor(schema: Schema | undefined): boolean {
  return typeOf(schema) === 'string' && COLOR_FORMATS.has(String(schema?.format ?? ''))
}

function isLongText(schema: Schema | undefined): boolean {
  if (LONG_FORMATS.has(String(schema?.format ?? ''))) return true
  if (schema?.['x-multiline'] === true || schema?.['x-plain-lines'] === true) return true
  const max = schema?.maxLength
  return typeof max === 'number' && max > LONG_TEXT
}

/** Le contrôle d'une propriété, déduit de son schéma. */
export function controlOf(schema: Schema | undefined): Control {
  const type = typeOf(schema)
  const values = enumOf(schema)
  // Des choix rangés par groupe (`x-groups`) passent toujours par le sélecteur filtrable.
  if (values) return values.length <= SEGMENTED_MAX && !schema?.['x-groups'] ? 'segmented' : 'select'
  if (type === 'boolean') return 'switch'
  if (type === 'integer') return scaleOf(schema) ? 'scale' : 'number'
  if (type === 'number') return 'number'
  if (type === 'string') {
    if (schema?.format === 'date') return 'date'
    if (schema?.format === 'date-time') return 'datetime'
    if (isColor(schema)) return 'color'
    if (isLongText(schema)) return 'textarea'
    return 'text'
  }
  if (type === 'object') return 'object'
  if (type === 'array') return typeOf(itemsOf(schema)) === 'object' ? 'objectList' : 'chips'
  return 'unknown'
}

/** Le libellé affiché d'une valeur d'énumération (`x-labels`, attributs ArchiMate). */
export function enumLabel(schema: Schema | undefined, value: unknown): string {
  const labels = (schema?.['x-labels'] ?? {}) as Record<string, unknown>
  const label = labels[String(value)]
  return typeof label === 'string' && label ? label : String(value)
}

export function isEmpty(value: unknown): boolean {
  return (
    value === undefined ||
    value === null ||
    value === '' ||
    (Array.isArray(value) && value.length === 0) ||
    (typeof value === 'object' && !Array.isArray(value) && Object.keys(value as object).length === 0)
  )
}

/** Deux valeurs égales pour la fiche (vide et absent se valent). */
export function sameValue(a: unknown, b: unknown): boolean {
  return (isEmpty(a) && isEmpty(b)) || JSON.stringify(a) === JSON.stringify(b)
}

/** Lecture d'une saisie selon le contrôle : `undefined` si vide (la propriété est retirée). */
export function parseText(schema: Schema | undefined, raw: string): unknown {
  if (raw === '') return undefined
  const type = typeOf(schema)
  if (type === 'integer') {
    const n = Number(raw)
    return Number.isInteger(n) ? n : raw
  }
  if (type === 'number') {
    const n = Number(raw)
    return Number.isFinite(n) ? n : raw
  }
  return raw
}

/** Une valeur d'énumération reprise de son texte (l'énumération peut porter des nombres). */
export function enumValue(schema: Schema | undefined, raw: string): unknown {
  if (raw === '') return undefined
  return (enumOf(schema) ?? []).find((v) => String(v) === raw) ?? raw
}

export function propertiesOf(schema: Schema | undefined): [string, Schema][] {
  const props = schema?.properties
  return props && typeof props === 'object' ? (Object.entries(props) as [string, Schema][]) : []
}

export function requiredOf(schema: Schema | undefined): string[] {
  return Array.isArray(schema?.required) ? (schema.required as string[]).map(String) : []
}

/** La couleur d'un objet : la valeur de la première propriété de couleur de son schéma
 *  (pastille dans l'en-tête d'une fiche). */
export function objectColor(schema: Schema | null | undefined, values: Record<string, unknown>): string | null {
  for (const [name, sub] of propertiesOf(schema ?? undefined)) {
    const value = values[name]
    if (isColor(sub) && typeof value === 'string' && value) return value
  }
  return null
}

/** Le contrôle réglé dans les réglages d'une propriété : `controle.type` (ticket
 *  2cdb871a : `{type: jauge, coloration: …}`), ou `controle` écrit seul. */
export function controlTypeOf(settings: Record<string, unknown> | undefined): string | undefined {
  const control = settings?.controle
  if (typeof control === 'string') return control
  if (control && typeof control === 'object') {
    const type = (control as Record<string, unknown>).type
    if (typeof type === 'string') return type
  }
  return undefined
}
