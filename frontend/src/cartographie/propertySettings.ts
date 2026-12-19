import type { CartoCategories } from '../apiClient'
import type { RefModel } from '../referentiels/modelRules'
import { slugLetters } from '../slug'
import { type Schema, controlOf, isEmpty, itemsOf } from '../propertyGrid/controls'

// Les réglages d'une propriété ajoutée d'un type de cartographie, tels que l'Inspecteur
// de l'onglet Propriétés les montre (epic « Property grid », ticket 053d7451) : une
// donnée plate, éditée par la fiche commune, qui se lit dans le schéma du type et s'y
// réécrit. La catégorie vit dans le fichier d'extension du type (ticket fc3d76ee),
// jamais dans le schéma.
//
// Chaque type de propriété a ses réglages ; ceux que l'Inspecteur ne gère pas (écrits
// à la main dans le YAML) s'affichent en lecture seule et restent tels quels.

export type Settings = Record<string, unknown>

export const PROPERTY_TYPES = ['string', 'integer', 'number', 'boolean', 'array', 'object']
export const ITEM_TYPES = ['string', 'integer', 'number', 'boolean', 'object']
/** Formats acceptés par le serveur (`STRING_FORMATS` côté serveur). */
export const STRING_FORMATS = ['date', 'date-time', 'svg-path']
/** Nom d'une propriété (`_PROPERTY_NAME` côté serveur). */
export const PROPERTY_NAME = '^[a-z][a-z0-9_]*$'

/** La forme technique d'un nom saisi : « Date de début » → `date_de_debut` ; vide si
 *  rien n'en reste qui commence par une lettre (« 123 »). Les caractères suivent la
 *  règle des slugs (bug e5f34151 : « Main d'œuvre » → `main_d_oeuvre`), avec des tirets
 *  bas à la place des tirets et sans coupe. Le serveur nomme de la même façon la
 *  propriété ajoutée depuis une colonne d'import (`property_name`), sauf quand le nom
 *  est vide ou ne commence pas par une lettre : les mêmes cas sont vérifiés des deux
 *  côtés (`propertyNameCases.json`). */
export function technicalName(label: string): string {
  return slugLetters(label)
    .replace(/-/g, '_')
    .replace(/^[^a-z]+/, '')
    .replace(/_+$/, '')
}

/**
 * Les propriétés dont le nom sort de la règle du serveur (`PROPERTY_NAME`) reçoivent
 * leur forme technique, et le nom saisi devient leur libellé s'il n'en ont pas (bug
 * 95ff4e41, Gael : « tu copies le nom dans le libellé puis tu le slugify »). Fait ici,
 * au retour de l'éditeur visuel, parce que son formulaire d'ajout (jsonjoy-builder)
 * n'est pas à nous. Forme vide ou déjà prise : le nom reste, le serveur le refusera
 * avec son message plutôt que d'écraser une autre propriété. `required` suit ; l'ordre
 * des propriétés est gardé. Rend le modèle lui-même quand rien ne change.
 */
export function technicalNames(model: RefModel): RefModel {
  const props = model.properties as Record<string, Schema> | undefined
  if (!props) return model
  const valid = new RegExp(PROPERTY_NAME)
  const renamed: Record<string, string> = {}
  const taken = new Set(Object.keys(props))
  for (const name of Object.keys(props)) {
    if (valid.test(name)) continue
    const target = technicalName(name)
    if (!target || taken.has(target)) continue
    renamed[name] = target
    taken.add(target)
  }
  if (Object.keys(renamed).length === 0) return model
  const properties = Object.fromEntries(
    Object.entries(props).map(([name, schema]) => {
      const to = renamed[name]
      if (!to) return [name, schema]
      const keep = typeof schema === 'object' && schema !== null && typeof schema.title === 'string' && schema.title.trim()
      return [to, keep ? schema : { ...schema, title: name }]
    }),
  )
  const next: RefModel = { ...model, properties }
  if (Array.isArray(model.required)) next.required = model.required.map((n) => renamed[n] ?? n)
  return next
}

const NUMERIC = ['minimum', 'maximum', 'exclusiveMinimum', 'exclusiveMaximum', 'multipleOf', 'enum', 'default']
/** Les mots-clés du schéma qu'un type de propriété gère, hors `type`, `title`, `description`. */
const MANAGED: Record<string, string[]> = {
  string: ['minLength', 'maxLength', 'pattern', 'format', 'enum', 'default', 'x-multiline'],
  integer: NUMERIC,
  number: NUMERIC,
  boolean: ['default'],
  array: ['items', 'minItems', 'maxItems', 'uniqueItems'],
  object: ['properties', 'required'],
}
const COMMON = ['type', 'title', 'description']

/** « Indexée » (Gael, 18/12/2026) : la propriété est cherchée en texte intégral par la
 *  recherche globale et la liste des objets (`summary.is_indexed` côté serveur). Sans le
 *  mot-clé, une propriété sur plusieurs lignes l'est, les autres non ; il ne s'écrit que
 *  pour s'écarter de cette règle. Un booléen ou un objet n'a pas de texte à chercher. */
export const INDEXED = 'x-indexed'
export const INDEXABLE_TYPES = ['string', 'integer', 'number', 'array']

/** La propriété (son schéma) est-elle cherchée en texte intégral ? */
export function indexedOf(schema: Schema): boolean {
  const flag = schema[INDEXED]
  return typeof flag === 'boolean' ? flag : schema['x-multiline'] === true
}

/** Les réglages que l'Inspecteur montre, dans l'ordre (ticket cfb09a1b) : ceux que
 *  l'éditeur de gauche ne gère pas, et l'aide (`description`, ticket 77e13556), qu'il
 *  écrit à la même clé que l'éditeur visuel et le YAML. La catégorie, montrée en tête,
 *  a son propre champ. Nom, type, caractère requis et contraintes se règlent à gauche. */
export const INSPECTOR_KEYS = ['title', 'description', 'default', 'x-multiline', INDEXED, 'display', 'control']

/** Le préfixe d'un réglage non géré (lecture seule) : `extra:<mot-clé>`. */
export const EXTRA = 'extra:'

/** Le mot-clé du schéma d'un réglage non géré. */
export function extraKeyword(key: string): string {
  return key.startsWith(EXTRA) ? key.slice(EXTRA.length) : key
}

function typeOf(schema: Schema | undefined): string {
  return typeof schema?.type === 'string' ? schema.type : ''
}

/** Les réglages d'une propriété (`required` : la propriété est requise par le type). */
export function settingsOf(name: string, schema: Schema, required: boolean, category: string | undefined): Settings {
  const type = typeOf(schema)
  const out: Settings = { name, type, required }
  if (typeof schema.title === 'string') out.title = schema.title
  if (typeof schema.description === 'string') out.description = schema.description
  const managed = MANAGED[type] ?? []
  for (const key of managed) {
    if (key === 'items' || key === 'properties' || key === 'required') continue
    if (schema[key] !== undefined) out[key] = schema[key]
  }
  // « Affichage » d'un texte (ticket 95fec2d9) : icône pour un tracé SVG, texte sinon.
  if (type === 'string') out.display = schema.format === 'svg-path' ? 'svg-path' : 'text'
  if (type === 'array') {
    const items = itemsOf(schema)
    out.itemType = typeOf(items) || undefined
    if (Array.isArray(items?.enum)) out.itemEnum = items.enum
  }
  if (type === 'object') {
    const props = schema.properties
    out.properties = props && typeof props === 'object' ? Object.keys(props).length : 0
  }
  if (category) out.category = category
  if (INDEXABLE_TYPES.includes(type)) out[INDEXED] = indexedOf(schema)
  out.control = controlOf(schema)
  for (const [key, value] of Object.entries(schema)) {
    if (COMMON.includes(key) || managed.includes(key) || key === INDEXED || key.includes('.')) continue
    out[`${EXTRA}${key}`] = value
  }
  return out
}

/** Le schéma de la propriété décrit par `next`, à partir de son schéma courant : les
 *  mots-clés gardent leur place, ceux qu'un changement de type rend sans objet partent. */
export function propertySchemaOf(current: Schema, next: Settings): Schema {
  const before = typeOf(current)
  const type = typeof next.type === 'string' ? next.type : before
  const out: Schema = { ...current }
  if (type !== before) {
    const kept = MANAGED[type] ?? []
    for (const key of MANAGED[before] ?? []) {
      if (!kept.includes(key)) delete out[key]
    }
    // La valeur par défaut d'un entier vaut pour un nombre ; ailleurs, elle change de nature.
    if (!(before === 'integer' && type === 'number')) delete out.default
  }
  out.type = type
  for (const key of ['title', 'description']) {
    if (isEmpty(next[key])) delete out[key]
    else out[key] = next[key]
  }
  for (const key of MANAGED[type] ?? []) {
    if (key === 'items' || key === 'properties' || key === 'required') continue
    if (isEmpty(next[key]) && next[key] !== false) delete out[key]
    else out[key] = next[key]
  }
  if (out['x-multiline'] === false) delete out['x-multiline']
  // « Indexée » : écrit seulement quand la personne l'a changée, et retiré quand il dit
  // la même chose que la règle (une propriété multiligne l'est d'office). Laissée telle
  // quelle, la case suit donc « Plusieurs lignes ».
  if (typeof next[INDEXED] === 'boolean' && next[INDEXED] !== indexedOf(current)) out[INDEXED] = next[INDEXED]
  if (!INDEXABLE_TYPES.includes(type) || out[INDEXED] === (out['x-multiline'] === true)) delete out[INDEXED]
  // « Affichage » (ticket 95fec2d9) : l'icône pose `format: svg-path`, le texte le retire.
  if (type === 'string' && next.display === 'svg-path') out.format = 'svg-path'
  else if (type === 'string' && next.display === 'text' && out.format === 'svg-path') delete out.format
  if (out.uniqueItems === false) delete out.uniqueItems
  if (type === 'array') {
    const items = itemsOf(current)
    const itemType = typeof next.itemType === 'string' && next.itemType ? next.itemType : 'string'
    const nextItems: Schema = items && typeOf(items) === itemType ? { ...items } : { type: itemType }
    if (itemType === 'object' && !nextItems.properties) nextItems.properties = {}
    if (itemType === 'string' && Array.isArray(next.itemEnum) && next.itemEnum.length > 0) nextItems.enum = next.itemEnum
    else delete nextItems.enum
    out.items = nextItems
  }
  if (type === 'object' && !out.properties) out.properties = {}
  return out
}

/** Le type et ses catégories après l'application des réglages d'une propriété ;
 *  `name` : son nom (renommée, elle garde sa place, sa catégorie et son caractère requis). */
export function applySettings(
  model: RefModel,
  cats: CartoCategories,
  name: string,
  next: Settings,
): { model: RefModel; cats: CartoCategories; name: string } {
  const props = (model.properties ?? {}) as Record<string, Schema>
  const target = typeof next.name === 'string' && next.name ? next.name : name
  const schema = propertySchemaOf(props[name] ?? {}, next)
  const properties = Object.fromEntries(
    Object.entries(props).map(([key, value]) => (key === name ? [target, schema] : [key, value])),
  )
  const required = (Array.isArray(model.required) ? (model.required as string[]) : []).filter((r) => r !== name)
  if (next.required === true) {
    const at = Array.isArray(model.required) ? (model.required as string[]).indexOf(name) : -1
    required.splice(at >= 0 ? at : required.length, 0, target)
  }
  const out: RefModel = { ...model, properties }
  if (required.length > 0) out.required = required
  else delete out.required
  const assigned = { ...cats.properties }
  delete assigned[name]
  if (typeof next.category === 'string' && next.category) assigned[target] = next.category
  return { model: out, cats: { categories: cats.categories, properties: assigned }, name: target }
}
