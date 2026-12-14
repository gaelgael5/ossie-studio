import type { ReferentielChoices } from '../apiClient'
import type { RefModel } from './modelRules'

// Un champ de référentiel contraint par un autre référentiel (ticket f3363062, Gael : « je
// voudrais que coté referentiel on puisse avoir une contrainte vers un autre referentiel.
// j'enlèverais l'enum et dans la liste de choix j'aurai le label du referentiel »).
// Le mot-clé `x-referentiel` vit sur le schéma du champ, à toute profondeur (même format
// que le serveur, `referentiels/model.py`) ; un chemin de champ est la suite de ses noms,
// `[]` désignant les éléments d'un tableau (« Subscriptions », « [] », « Plan »).

export const CONSTRAINT = 'x-referentiel'
export const ITEMS = '[]'
const SIMPLE = new Set(['string', 'integer', 'number', 'boolean'])

type Schema = Record<string, unknown>

function asSchema(value: unknown): Schema | undefined {
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as Schema) : undefined
}

function propsOf(schema: Schema | undefined): Record<string, unknown> {
  return asSchema(schema?.properties) ?? {}
}

/** Le chemin d'un champ désigné par les noms de ses cartes dans l'éditeur visuel : la carte
 *  d'un tableau contient directement celles des propriétés de ses éléments (jsonjoy-builder),
 *  on y descend par `items`. null : un nom ne se retrouve pas dans le modèle. */
export function fieldPath(model: RefModel, names: string[]): string[] | null {
  let current: Schema | undefined = model
  const parts: string[] = []
  for (const name of names) {
    if (current?.type === 'array') {
      current = asSchema(current.items)
      parts.push(ITEMS)
    }
    current = asSchema(propsOf(current)[name])
    if (!current) return null
    parts.push(name)
  }
  return parts.length > 0 ? parts : null
}

export function fieldAt(model: RefModel, parts: string[]): Schema | undefined {
  let current: Schema | undefined = model
  for (const part of parts) current = asSchema(part === ITEMS ? current?.items : propsOf(current)[part])
  return current
}

export function isSimpleField(schema: Schema | undefined): boolean {
  return SIMPLE.has(String(schema?.type ?? ''))
}

export function constraintOf(schema: Schema | undefined): string | null {
  const target = schema?.[CONSTRAINT]
  return typeof target === 'string' && target ? target : null
}

/** « Subscriptions › Plan » pour l'écran. */
export function shownField(parts: string[]): string {
  return parts.filter((p) => p !== ITEMS).join(' › ')
}

function setAt(schema: Schema, parts: string[], update: (field: Schema) => Schema): Schema {
  const [head, ...rest] = parts
  if (head === undefined) return update(schema)
  if (head === ITEMS) return { ...schema, items: setAt(asSchema(schema.items) ?? {}, rest, update) }
  const props = propsOf(schema)
  return { ...schema, properties: { ...props, [head]: setAt(asSchema(props[head]) ?? {}, rest, update) } }
}

/** Le modèle avec (ou sans, `target` null) la contrainte sur ce champ ; le reste intact. */
export function withConstraint(model: RefModel, parts: string[], target: string | null): RefModel {
  return setAt(model, parts, (field) => {
    const next = { ...field }
    if (target) next[CONSTRAINT] = target
    else delete next[CONSTRAINT]
    return next
  }) as RefModel
}

/** Les champs contraints du modèle, à toute profondeur. */
export function constrainedFields(model: Schema, parts: string[] = []): { parts: string[]; target: string }[] {
  const out: { parts: string[]; target: string }[] = []
  if (model.type === 'array') {
    const items = asSchema(model.items)
    if (items) {
      const target = constraintOf(items)
      if (target && isSimpleField(items)) out.push({ parts: [...parts, ITEMS], target })
      out.push(...constrainedFields(items, [...parts, ITEMS]))
    }
    return out
  }
  for (const [name, raw] of Object.entries(propsOf(model))) {
    const sub = asSchema(raw)
    if (!sub) continue
    const target = constraintOf(sub)
    if (target && isSimpleField(sub)) out.push({ parts: [...parts, name], target })
    out.push(...constrainedFields(sub, [...parts, name]))
  }
  return out
}

/** Les valeurs d'une valeur au bout d'un chemin de champ (tous les éléments des tableaux). */
export function valuesAt(value: unknown, parts: string[]): unknown[] {
  const [head, ...rest] = parts
  if (head === undefined) return value === undefined || value === null || value === '' ? [] : [value]
  if (head === ITEMS) return Array.isArray(value) ? value.flatMap((item) => valuesAt(item, rest)) : []
  const obj = asSchema(value)
  return obj && head in obj ? valuesAt(obj[head], rest) : []
}

/** Les choix d'un référentiel qui se vise lui-même : ses propres valeurs (celles en attente
 *  comprises : « le lot en cours compte », critère 9). */
export function ownChoices(model: RefModel, values: Record<string, unknown>[]): ReferentielChoices {
  const key = Array.isArray(model['x-key']) ? (model['x-key'] as string[]) : []
  const label = typeof model['x-label'] === 'string' ? model['x-label'] : null
  const items = key.length === 1
    ? values
        .map((v) => v[key[0]])
        .filter((k): k is string | number | boolean => ['string', 'number', 'boolean'].includes(typeof k) && k !== '')
        .map((k) => {
          const found = values.find((v) => v[key[0]] === k)
          const text = label && found ? found[label] : null
          return { key: k, label: typeof text === 'string' && text.trim() ? text : null }
        })
    : []
  return { title: String(model.title ?? ''), labelled: label !== null, error: key.length === 1 ? null : 'constraint_target_composite', items }
}

/**
 * Le modèle tel que la saisie le montre : chaque champ contraint devient une liste de choix
 * (`enum` des clés, `x-labels` de leurs labels — le rendu commun des énumérations). Pour
 * l'écran SEULEMENT : le modèle enregistré et validé par le serveur reste celui sans `enum`
 * (sinon la règle « pas d'enum et de contrainte » le refuserait).
 *
 * - Deux labels identiques se distinguent par la clé entre parenthèses (même règle que la
 *   cartographie, ticket 16802124) ; une valeur sans label montre sa clé.
 * - `kept` : les valeurs enregistrées dont les absentes du référentiel visé restent dans la
 *   liste, marquées (`absentLabel`) : elles sont signalées, pas refusées (critère 5), et la
 *   fiche ne doit pas les compter en erreur. Pour une fiche, la seule valeur ouverte telle
 *   qu'enregistrée : le serveur ne garde une valeur absente que pour la valeur qui l'avait.
 * - Un référentiel visé illisible ou sans choix connus laisse le champ en saisie libre : le
 *   serveur ne vérifie rien contre lui (le modèle est signalé).
 */
export function withChoices(
  model: RefModel,
  choices: Record<string, ReferentielChoices> | undefined,
  kept: Record<string, unknown>[],
  absentLabel: (value: string, referentiel: string) => string,
): RefModel {
  let next = model
  for (const { parts, target } of constrainedFields(model)) {
    const offered = choices?.[target]
    if (!offered || offered.error) continue
    const keys = offered.items.map((i) => i.key)
    const texts = offered.items.map((i) => i.label ?? String(i.key))
    const labels: Record<string, string> = {}
    offered.items.forEach((item, i) => {
      const text = texts[i]
      labels[String(item.key)] = texts.filter((t) => t === text).length > 1 ? `${text} (${String(item.key)})` : text
    })
    const known = new Set(keys.map(String))
    const absent = [...new Set(kept.flatMap((v) => valuesAt(v, parts)).filter((v) => !known.has(String(v))))]
    // Aucun choix (référentiel visé vide, ou qui se vise lui-même avant sa première valeur) :
    // pas d'`enum` vide, que la fiche ne saurait pas rendre ; le champ reste libre et le
    // serveur refuse une valeur absente.
    if (keys.length === 0 && absent.length === 0) continue
    for (const value of absent) labels[String(value)] = absentLabel(String(value), offered.title)
    next = setAt(next, parts, (field) => ({ ...field, enum: [...keys, ...absent], 'x-labels': labels })) as RefModel
  }
  return next
}

/** Le référentiel visé par le champ d'un problème (« Subscriptions[2] › Plan ») ; null sinon. */
export function constraintAtField(model: RefModel, field: string): string | null {
  const names = field.split(' › ').map((part) => part.replace(/\[\d+\]/g, ''))
  const parts = fieldPath(model, names)
  return parts ? constraintOf(fieldAt(model, parts)) : null
}
