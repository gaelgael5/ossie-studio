import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { createAjv } from '@jsonforms/core'
import type { CartoCategories } from '../apiClient'
import type { RefModel } from '../referentiels/modelRules'
import { PropertySheet } from '../propertyGrid/PropertySheet'
import { type Control, type Schema, controlOf, requiredOf } from '../propertyGrid/controls'
import { type Categories, sectionsOf, sheetUiSchema } from '../propertyGrid/uischema'
import {
  EXTRA,
  ITEM_TYPES,
  PROPERTY_NAME,
  PROPERTY_TYPES,
  SECTION_KEYS,
  STRING_FORMATS,
  type Settings,
  applySettings,
  propertySchemaOf,
  settingLabel,
  settingsOf,
} from './propertySettings'

// L'Inspecteur de l'onglet Propriétés d'un type (epic « Property grid », ticket
// 053d7451) : les réglages de la propriété choisie dans la liste de gauche, en grille
// compacte (variante « inspector » de la fiche commune), rangés en quatre sections
// repliables. Il travaille sur le même document en mémoire que la liste et le YAML :
// un réglage valide s'y écrit aussitôt ; un réglage refusé (mauvais type, minimum
// au-dessus du maximum…) reste dans l'Inspecteur, signalé sous son champ, et bloque
// l'enregistrement tant qu'il n'est pas corrigé ou abandonné.

const SECTIONS = ['definition', 'constraints', 'display', 'documentation'] as const

/** Un refus du serveur à l'enregistrement (objets que le changement rendrait invalides). */
export interface SaveProblem {
  path: string
  code: string
  field: string
  detail?: string
}

function num(type: string): Schema {
  return { type: type === 'integer' ? 'integer' : 'number' }
}

/** Le schéma des réglages d'une propriété de type `type` : il donne leurs contrôles et
 *  leur validation à la fiche. */
export function settingsSchema(type: string, settings: Settings, cats: CartoCategories, t: TFunction): Schema {
  const hint = (key: string) => t(`pgInspHint_${key}`, { defaultValue: '' })
  const props: Record<string, Schema> = {
    name: { type: 'string', pattern: PROPERTY_NAME },
    title: { type: 'string' },
    type: { type: 'string', enum: PROPERTY_TYPES },
    required: { type: 'boolean' },
  }
  const enumValues = Array.isArray(settings.enum) && settings.enum.length > 0 ? settings.enum : null
  if (type === 'string') {
    props.minLength = { type: 'integer', minimum: 0 }
    props.maxLength = { type: 'integer', minimum: 0 }
    props.pattern = { type: 'string' }
    props.format = { type: 'string', enum: STRING_FORMATS }
    props.enum = { type: 'array', items: { type: 'string' }, uniqueItems: true }
    props.default = enumValues
      ? { type: 'string', enum: enumValues }
      : settings.format
        ? { type: 'string', format: settings.format }
        : { type: 'string' }
    props['x-multiline'] = { type: 'boolean' }
  } else if (type === 'integer' || type === 'number') {
    for (const key of ['minimum', 'maximum', 'exclusiveMinimum', 'exclusiveMaximum']) props[key] = num(type)
    props.multipleOf = { type: 'number', exclusiveMinimum: 0 }
    props.enum = { type: 'array', items: num(type), uniqueItems: true }
    props.default = enumValues ? { ...num(type), enum: enumValues } : num(type)
  } else if (type === 'boolean') {
    props.default = { type: 'boolean' }
  } else if (type === 'array') {
    props.itemType = { type: 'string', enum: ITEM_TYPES }
    if (settings.itemType === 'string' || settings.itemType === undefined) {
      props.itemEnum = { type: 'array', items: { type: 'string' }, uniqueItems: true }
    }
    props.minItems = { type: 'integer', minimum: 0 }
    props.maxItems = { type: 'integer', minimum: 0 }
    props.uniqueItems = { type: 'boolean' }
  } else if (type === 'object') {
    props.properties = { type: 'string' }
  }
  props.category =
    cats.categories.length > 0
      ? {
          type: 'string',
          enum: cats.categories.map((c) => c.slug),
          'x-labels': Object.fromEntries(cats.categories.map((c) => [c.slug, c.label])),
          'x-unset': t('pgNoCategory'),
        }
      : { type: 'string' }
  props.control = { type: 'string' }
  props.description = { type: 'string', format: 'textarea' }
  for (const key of Object.keys(settings)) {
    if (key.startsWith(EXTRA)) props[key] = {}
  }
  for (const [key, schema] of Object.entries(props)) {
    const text = hint(key.startsWith(EXTRA) ? 'extra' : key)
    if (text) schema.description = text
  }
  return { type: 'object', required: ['name', 'type'], properties: props }
}

/** Ce que l'Inspecteur affiche d'un réglage : le contrôle déduit et le nombre de
 *  sous-propriétés d'un objet sont rédigés. */
function shown(settings: Settings, t: TFunction): Settings {
  const out = { ...settings }
  if (typeof out.control === 'string') {
    out.control = t('pgControlAuto', { control: t(`pgControl_${out.control}`) })
  }
  if (typeof out.properties === 'number') out.properties = t('pgInspFields', { count: out.properties })
  return out
}

/** Les réglages saisis, remis dans leur forme brute (contrôle et compte retirés). */
function raw(next: Settings, base: Settings): Settings {
  const out: Settings = { ...next, control: base.control }
  if (base.properties !== undefined) out.properties = base.properties
  return out
}

/** Les refus propres à l'Inspecteur (au-delà du schéma des réglages), par réglage. */
function checks(next: Settings, name: string, others: string[], t: TFunction): Map<string, string[]> {
  const out = new Map<string, string[]>()
  const add = (key: string, message: string) => out.set(key, [...(out.get(key) ?? []), message])
  const target = typeof next.name === 'string' ? next.name : ''
  if (target && target !== name && others.includes(target)) add('name', t('pgInspDuplicate'))
  const pairs: [string, string][] = [
    ['minLength', 'maxLength'],
    ['minimum', 'maximum'],
    ['minItems', 'maxItems'],
  ]
  for (const [low, high] of pairs) {
    const a = next[low]
    const b = next[high]
    if (typeof a === 'number' && typeof b === 'number' && a > b) add(high, t('pgInspRange', { low, high }))
  }
  if (typeof next.pattern === 'string' && next.pattern) {
    try {
      new RegExp(next.pattern, 'u')
    } catch {
      add('pattern', t('pgInspPattern'))
    }
  }
  return out
}

const ajv = createAjv({ allErrors: true })
ajv.addFormat('textarea', true)

/** Une validation ponctuelle : le schéma compilé ne reste pas dans le cache d'AJV. */
function fits(schema: Schema, value: unknown): boolean {
  try {
    return ajv.validate(schema, value) === true
  } catch {
    return false
  } finally {
    ajv.removeSchema(schema)
  }
}

/** La valeur par défaut respecte-t-elle la propriété qu'elle accompagne ? */
function defaultFits(schema: Schema, value: unknown): boolean {
  if (value === undefined) return true
  const rest = { ...schema }
  delete rest.default
  return fits(rest, value)
}

export function TypeInspector({
  model,
  saved,
  cats,
  savedCats,
  name,
  readOnly,
  refused,
  onApply,
  onInvalid,
}: {
  model: RefModel
  /** Le type enregistré : un réglage qui en diffère porte le trait « modifié ». */
  saved: RefModel
  cats: CartoCategories
  savedCats: CartoCategories
  /** La propriété choisie dans la liste ; null : aucune. */
  name: string | null
  readOnly: boolean
  /** Les refus du dernier enregistrement. */
  refused: SaveProblem[]
  onApply: (next: { model: RefModel; cats: CartoCategories; name: string }) => void
  /** Un réglage refusé reste dans l'Inspecteur : l'enregistrement attend. */
  onInvalid: (invalid: boolean) => void
}) {
  const { t } = useTranslation()
  // Une autre propriété choisie remonte le panneau (saisie refusée abandonnée, état
  // enregistré relu) ; renommée depuis l'Inspecteur, la propriété garde son panneau
  // et le champ en cours de saisie.
  const [session, setSession] = useState({ name, id: 0 })
  const [renamed, setRenamed] = useState<string | null>(null)
  if (name !== session.name) setSession({ name, id: name !== null && name === renamed ? session.id : session.id + 1 })
  const props = (model.properties ?? {}) as Record<string, Schema>
  const schema = name !== null ? props[name] : undefined
  if (name === null || !schema || typeof schema !== 'object') {
    return <p className="empty-note">{t('pgInspPick')}</p>
  }
  return (
    <PropertyInspector
      key={session.id}
      model={model}
      saved={saved}
      cats={cats}
      savedCats={savedCats}
      name={name}
      schema={schema}
      readOnly={readOnly}
      refused={refused}
      onApply={(next) => {
        setRenamed(next.name)
        onApply(next)
      }}
      onInvalid={onInvalid}
    />
  )
}

function PropertyInspector({
  model,
  saved,
  cats,
  savedCats,
  name,
  schema,
  readOnly,
  refused,
  onApply,
  onInvalid,
}: {
  model: RefModel
  saved: RefModel
  cats: CartoCategories
  savedCats: CartoCategories
  name: string
  schema: Schema
  readOnly: boolean
  refused: SaveProblem[]
  onApply: (next: { model: RefModel; cats: CartoCategories; name: string }) => void
  onInvalid: (invalid: boolean) => void
}) {
  const { t } = useTranslation()
  const current = useMemo(
    () => settingsOf(name, schema, requiredOf(model).includes(name), cats.properties[name]),
    [name, schema, model, cats],
  )
  // Le nom à l'ouverture : renommée ici, la propriété se compare toujours à son état
  // enregistré.
  const [origin] = useState(name)
  const savedSchema = ((saved.properties ?? {}) as Record<string, Schema>)[origin]
  const before = useMemo(
    () =>
      savedSchema
        ? shown(settingsOf(origin, savedSchema, requiredOf(saved).includes(origin), savedCats.properties[origin]), t)
        : {},
    [origin, savedSchema, saved, savedCats, t],
  )
  // La saisie refusée, gardée tant qu'elle n'est pas corrigée.
  const [draft, setDraft] = useState<{ settings: Settings; problems: Map<string, string[]> } | null>(null)
  useEffect(() => {
    onInvalid(draft !== null)
  }, [draft, onInvalid])
  useEffect(() => () => onInvalid(false), [onInvalid])
  const [search, setSearch] = useState('')
  const settings = draft?.settings ?? current
  const type = typeof settings.type === 'string' ? settings.type : ''
  const meta = useMemo(() => settingsSchema(type, settings, cats, t), [type, settings, cats, t])
  const others = Object.keys(model.properties ?? {}).filter((key) => key !== name)
  const apply = (next: Settings) => {
    const value = raw(next, current)
    const problems = checks(value, name, others, t)
    const target = propertySchemaOf(schema, value)
    if (!defaultFits(target, target.default)) problems.set('default', [t('pgInspDefault')])
    // Le contrôle déduit et le compte des sous-propriétés ne se saisissent pas.
    const typed = { ...value }
    delete typed.control
    delete typed.properties
    const valid = fits(settingsSchema(typeof value.type === 'string' ? value.type : '', value, cats, t), typed)
    if (!valid || problems.size > 0) {
      setDraft({ settings: value, problems })
      return
    }
    setDraft(null)
    onApply(applySettings(model, cats, name, value))
  }
  // La recherche filtre les réglages sur leur nom et sur leur description.
  const needle = search.trim().toLowerCase()
  const keys = Object.keys(meta.properties as Record<string, Schema>)
  const visible = keys.filter((key) => {
    if (!needle) return true
    const description = String(((meta.properties as Record<string, Schema>)[key]?.description as string | undefined) ?? '')
    return `${settingLabel(key)} ${description}`.toLowerCase().includes(needle)
  })
  const sectionOf = (key: string) =>
    key.startsWith(EXTRA) ? 'constraints' : (SECTIONS.find((s) => SECTION_KEYS[s].includes(key)) ?? 'constraints')
  const ordered = (list: string[]) =>
    [...list].sort((a, b) => {
      const order = (key: string) => {
        const section = SECTION_KEYS[sectionOf(key)]
        const at = section.indexOf(key)
        return at >= 0 ? at : section.length
      }
      return order(a) - order(b)
    })
  const categories: Categories = {
    categories: SECTIONS.map((slug) => ({ slug, label: t(`pgInspSection_${slug}`) })),
    properties: Object.fromEntries(keys.map((key) => [key, sectionOf(key)])),
  }
  const orderedMeta: Schema = {
    ...meta,
    properties: Object.fromEntries(ordered(keys).map((key) => [key, (meta.properties as Record<string, Schema>)[key]])),
  }
  const sections = sectionsOf(orderedMeta, categories, visible, t('pgNoCategory'))
  const extras = keys.filter((key) => key.startsWith(EXTRA))
  const locked = ['control', 'properties', ...extras, ...(cats.categories.length === 0 ? ['category'] : [])]
  const marks = new Map(extras.map((key) => [key, t('pgMarkYaml')]))
  const refusals = refused.filter((p) => p.field === name || p.field.startsWith(`${name}/`))
  const control: Control = controlOf(propertySchemaOf(schema, raw(settings, current)))
  return (
    <section className="stack pg-inspector-panel" aria-label={t('pgInspOf', { name })}>
      <div className="pg-head">
        <h3 className="pg-head-title">
          <span className="mono">{name}</span>
          <span className="pg-head-key">{type || '?'}</span>
        </h3>
      </div>
      <input
        type="search"
        className="input pg-search"
        aria-label={t('pgInspSearch')}
        placeholder={t('pgInspSearch')}
        value={search}
        onChange={(e) => setSearch(e.target.value)}
      />
      {refusals.length > 0 ? (
        <div className="notice pg-refused" role="alert">
          <span>{t('pgInspRefused')}</span>
          <ul>
            {refusals.map((p, i) => (
              <li key={i} className="small">
                <span className="mono">{p.path.split('/').pop()?.replace(/\.ya?ml$/, '')}</span>
                {' · '}
                {t(`cartoProblem_${p.code}`, { defaultValue: p.code })}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {visible.length === 0 ? <p className="muted small">{t('pgInspNoMatch')}</p> : null}
      <PropertySheet
        schema={orderedMeta}
        uischema={sheetUiSchema(sections, settingLabel)}
        data={shown({ ...settings, control }, t)}
        saved={before}
        readOnly={readOnly}
        problems={draft?.problems}
        locked={locked}
        marks={marks}
        variant="inspector"
        foldable
        label={t('pgInspOf', { name })}
        onChange={apply}
      />
    </section>
  )
}
