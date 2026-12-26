// Validation des schémas JSON à l'écran, sans code généré (ticket 5085ef67).
//
// AJV compile chaque schéma en une fonction JavaScript (`new Function`), que la politique
// de contenu de l'écran interdit (`script-src` sans 'unsafe-eval'). Les schémas validés ici
// sont ceux des propriétés, écrits par les utilisateurs et lus à l'exécution : ils ne
// peuvent pas être compilés à la construction. Ce module les valide donc avec un
// interpréteur (@cfworker/json-schema, qui n'évalue aucun code) et rend les erreurs dans
// la forme d'AJV, celle que JSON Forms et la fiche lisent (`instancePath`, `keyword`,
// `params`, `parentSchema`). Il expose le sous-ensemble d'AJV dont l'écran se sert :
// `compile`, `validate`, `errors`, `addFormat`, `removeSchema`.

import { Validator, format as knownFormats, type OutputUnit, type Schema, type SchemaDraft } from '@cfworker/json-schema'
import { SERVER_FORMATS } from './formats'

// Les formats `date`, `date-time`, `uri` et `email` sont vérifiés avec les règles du
// serveur, pas celles de l'interpréteur (ticket D11, voir `formats.ts`). La table des
// formats de l'interpréteur est partagée par tous ses validateurs : ce module est le seul
// de l'écran à s'en servir, la remplacer ici vaut pour toute la fiche.
Object.assign(knownFormats, SERVER_FORMATS)

export interface SchemaError {
  instancePath: string
  schemaPath: string
  keyword: string
  params: Record<string, unknown>
  message: string
  parentSchema?: unknown
  schema?: unknown
  data?: unknown
}

export interface ValidateFunction {
  (data: unknown): boolean
  errors: SchemaError[] | null
  schema: unknown
}

export interface SchemaValidator {
  compile(schema: unknown): ValidateFunction
  validate(schema: unknown, data: unknown): boolean
  errors: SchemaError[] | null
  /** Seul un format accepté tel quel (`true`) est permis, et seulement pour un nom que
   *  l'interpréteur ne connaît pas : un format inconnu n'y est jamais vérifié. */
  addFormat(name: string, format: true): SchemaValidator
  /** Sans effet : rien n'est mis en cache (présent pour la forme d'AJV). */
  removeSchema(schema?: unknown): SchemaValidator
}

/** Le brouillon du schéma, lu dans `$schema` ; 2020-12 par défaut, celui du serveur. */
function draftOf(schema: unknown): SchemaDraft {
  const declared = schema && typeof schema === 'object' ? (schema as { $schema?: unknown }).$schema : undefined
  if (typeof declared !== 'string') return '2020-12'
  if (declared.includes('draft-04')) return '4'
  if (declared.includes('draft-06') || declared.includes('draft-07')) return '7'
  if (declared.includes('2019-09')) return '2019-09'
  return '2020-12'
}

/** Une valeur absente n'est pas une valeur : AJV ignore une propriété `undefined` (et la
 *  compte manquante si elle est requise), l'interpréteur la refuserait. */
function withoutUndefined(value: unknown): unknown {
  if (Array.isArray(value)) return value.map((item) => (item === undefined ? null : withoutUndefined(item)))
  if (value !== null && typeof value === 'object') {
    const out: Record<string, unknown> = {}
    for (const [key, item] of Object.entries(value)) if (item !== undefined) out[key] = withoutUndefined(item)
    return out
  }
  return value
}

/** Les segments d'un pointeur rendu par l'interpréteur (`#/a/b%20c`), décodés. */
function segments(location: string): string[] {
  const pointer = decodeURI(location.replace(/^#/, ''))
  return pointer
    .split('/')
    .slice(1)
    .map((part) => part.replace(/~1/g, '/').replace(/~0/g, '~'))
}

/** Le pointeur d'AJV (`/a/b c`), à partir de celui de l'interpréteur. */
function ajvPointer(location: string): string {
  return segments(location)
    .map((part) => `/${part.replace(/~/g, '~0').replace(/\//g, '~1')}`)
    .join('')
}

/** Ce qu'il y a au bout d'un chemin de segments, dans le schéma ou dans la donnée ;
 *  un `$ref` traversé est suivi dans la table du validateur. */
function walk(root: unknown, parts: string[], lookup?: Record<string, unknown>): unknown {
  let current = root
  for (const part of parts) {
    if (current === null || typeof current !== 'object') return undefined
    if (part === '$ref' && lookup) {
      const target = (current as { __absolute_ref__?: string; $ref?: string }).__absolute_ref__ ?? (current as { $ref?: string }).$ref
      current = target === undefined ? undefined : lookup[target]
      continue
    }
    current = (current as Record<string, unknown>)[part]
  }
  return current
}

/** Le texte entre guillemets d'un message de l'interpréteur (`… "nom" …`). */
function quoted(message: string, pattern: RegExp): string | undefined {
  return pattern.exec(message)?.[1]
}

// Les erreurs « conteneur » de l'interpréteur (une sous-partie a échoué) : AJV ne les
// rend pas, seules les erreurs de la sous-partie comptent.
const CONTAINERS = new Set([
  'properties',
  'patternProperties',
  '$ref',
  '$recursiveRef',
  'items',
  'prefixItems',
  'allOf',
  'dependentSchemas',
])

function toAjv(unit: OutputUnit, root: unknown, data: unknown, lookup: Record<string, unknown>): SchemaError | null {
  const keywordParts = segments(unit.keywordLocation)
  const parentSchema = walk(root, keywordParts.slice(0, -1), lookup)
  const keywordValue = walk(root, keywordParts, lookup)
  const base = {
    instancePath: ajvPointer(unit.instanceLocation),
    schemaPath: unit.keywordLocation,
    keyword: unit.keyword,
    message: unit.error,
    parentSchema,
    schema: keywordValue,
    data: walk(data, segments(unit.instanceLocation)),
  }
  switch (unit.keyword) {
    case 'required':
      return { ...base, params: { missingProperty: quoted(unit.error, /^Instance does not have required property "(.*)"\.$/s) } }
    case 'additionalProperties':
    case 'unevaluatedProperties': {
      // Seul le refus net (`false`) est une erreur d'AJV ; un sous-schéma rend les siennes.
      if (keywordValue !== false) return null
      const property = quoted(unit.error, /^Property "(.*)" does not match/s)
      const param = unit.keyword === 'additionalProperties' ? 'additionalProperty' : 'unevaluatedProperty'
      return { ...base, params: { [param]: property } }
    }
    case 'additionalItems':
    case 'unevaluatedItems':
      return keywordValue === false ? { ...base, params: {} } : null
    case 'false':
      // Un sous-schéma `false` (une propriété interdite) : « false schema » chez AJV. Celui
      // d'`additionalProperties` est retiré à part, AJV n'en rend qu'une erreur.
      return { ...base, keyword: 'false schema', schemaPath: '', parentSchema: undefined, schema: false, params: {} }
    case 'dependentRequired':
    case 'dependencies': {
      const match = /^Instance has "(.*)" but does not have "(.*)"\.$/s.exec(unit.error)
      if (!match) return null
      return { ...base, keyword: unit.keyword === 'dependencies' ? 'dependencies' : 'dependentRequired', params: { property: match[1], missingProperty: match[2] } }
    }
    case 'type':
      return { ...base, params: { type: keywordValue } }
    case 'enum':
      return { ...base, params: { allowedValues: keywordValue } }
    case 'const':
      return { ...base, params: { allowedValue: keywordValue } }
    case 'format':
      return { ...base, params: { format: keywordValue } }
    case 'pattern':
      return { ...base, params: { pattern: keywordValue } }
    case 'multipleOf':
      return { ...base, params: { multipleOf: keywordValue } }
    case 'minimum':
    case 'maximum':
    case 'exclusiveMinimum':
    case 'exclusiveMaximum':
    case 'minLength':
    case 'maxLength':
    case 'minItems':
    case 'maxItems':
    case 'minProperties':
    case 'maxProperties':
    case 'minContains':
    case 'maxContains':
      return { ...base, params: { limit: keywordValue } }
    default:
      return CONTAINERS.has(unit.keyword) ? null : { ...base, params: {} }
  }
}

function compileOne(schema: unknown): ValidateFunction {
  // Un schéma booléen ou absent : l'interpréteur attend un objet ou un booléen.
  const usable = (schema === undefined ? true : schema) as Schema | boolean
  const validator = new Validator(usable as Schema, draftOf(schema), false)
  const lookup = (validator as unknown as { lookup: Record<string, unknown> }).lookup
  const fn = ((data: unknown) => {
    // Rien à valider : AJV ne serait pas appelé sur une donnée absente par la fiche.
    if (data === undefined) {
      fn.errors = null
      return true
    }
    const instance = withoutUndefined(data)
    const result = validator.validate(instance)
    if (result.valid) {
      fn.errors = null
      return true
    }
    const errors = result.errors.map((unit) => toAjv(unit, usable, instance, lookup)).filter((e): e is SchemaError => e !== null)
    // Une propriété refusée par `additionalProperties: false` ne compte qu'une fois.
    const refused = new Set(
      errors
        .filter((e) => e.keyword === 'additionalProperties' || e.keyword === 'unevaluatedProperties')
        .map((e) => `${e.instancePath}/${String(e.params.additionalProperty ?? e.params.unevaluatedProperty).replace(/~/g, '~0').replace(/\//g, '~1')}`),
    )
    fn.errors = errors.filter((e) => !(e.keyword === 'false schema' && refused.has(e.instancePath)))
    return false
  }) as ValidateFunction
  fn.errors = null
  fn.schema = schema
  return fn
}

/** Un validateur à la forme d'AJV, sans `new Function` : à passer à JSON Forms (`ajv`). */
export function createSchemaValidator(): SchemaValidator {
  const self: SchemaValidator = {
    errors: null,
    compile: compileOne,
    validate(schema, data) {
      const fn = compileOne(schema)
      const ok = fn(data)
      self.errors = fn.errors
      return ok
    },
    addFormat(name) {
      if (Object.prototype.hasOwnProperty.call(knownFormats, name)) {
        throw new Error(`Le format « ${name} » est déjà vérifié : il ne peut pas être accepté tel quel.`)
      }
      return self
    },
    removeSchema() {
      return self
    },
  }
  return self
}
