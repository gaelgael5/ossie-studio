import { type ReactNode, useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { createAjv } from '@jsonforms/core'
import { PropertySheet } from './PropertySheet'
import { type Control, type Schema, controlOf } from './controls'
import { type Section, sheetUiSchema } from './uischema'
import {
  EXTRA,
  INSPECTOR_KEYS,
  ITEM_TYPES,
  PROPERTY_NAME,
  PROPERTY_TYPES,
  STRING_FORMATS,
  type Settings,
  extraKeyword,
  propertySchemaOf,
} from '../cartographie/propertySettings'

// L'Inspecteur de propriété commun (ticket 2795a926, epic « Property grid - Socle des
// affichages de propriété ») : le même panneau partout où l'on édite un schéma — l'écran
// d'un type de la cartographie, l'onglet Modèle d'un référentiel, et tout schéma à venir.
// Repris de l'Inspecteur d'un type (tickets 053d7451, cfb09a1b) : il ne montre que ce que
// l'éditeur de gauche ne gère pas — libellé, valeur par défaut, « plusieurs lignes », le
// contrôle déduit, les mots-clés écrits à la main dans le YAML — en formulaire aéré
// (variante « form » de la fiche commune). Un réglage valide s'applique aussitôt au
// document en mémoire ; un réglage refusé reste dans le panneau, signalé sous son champ,
// et bloque l'enregistrement tant qu'il n'est pas corrigé.
//
// Chaque réglage déclare à quels genres de schéma il s'applique (`INSPECTOR_SETTINGS`) :
// le panneau n'affiche que ceux qui conviennent. Les réglages propres à un écran
// (catégorie, contrainte, champ calculé, masquer… pour un type de carto) se branchent par
// les emplacements `fields`, `actions`, `notice`.

/** Les genres de schéma édités dans l'application (côté serveur : `SCHEMA_KINDS`). */
export type SchemaKind = 'carto_type' | 'referentiel'

/** Les réglages de l'Inspecteur et les genres de schéma auxquels chacun s'applique. */
export const INSPECTOR_SETTINGS: { key: string; kinds: SchemaKind[] }[] = [
  { key: 'category', kinds: ['carto_type'] },
  ...INSPECTOR_KEYS.map((key) => ({ key, kinds: ['carto_type', 'referentiel'] as SchemaKind[] })),
]

/** Les réglages qui s'appliquent à un genre de schéma. */
export function settingsFor(kind: SchemaKind): string[] {
  return INSPECTOR_SETTINGS.filter((s) => s.kinds.includes(kind)).map((s) => s.key)
}

function num(type: string): Schema {
  return { type: type === 'integer' ? 'integer' : 'number' }
}

/** Le schéma des réglages d'une propriété de type `type` : il donne leurs contrôles et
 *  leur validation à la fiche. `extra` : les réglages propres à un écran (la catégorie
 *  d'un type de carto). */
export function settingsSchema(type: string, settings: Settings, t: TFunction, extra: Record<string, Schema> = {}): Schema {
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
    // Ticket 95fec2d9 : « Affichage : texte / icône (tracé SVG) » écrit ou retire
    // `format: svg-path` dans le schéma.
    props.display = {
      type: 'string',
      enum: ['text', 'svg-path'],
      'x-labels': { text: t('pgDisplay_text'), 'svg-path': t('pgDisplay_svg-path') },
    }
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
  Object.assign(props, extra)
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
export function shownSettings(settings: Settings, t: TFunction): Settings {
  const out = { ...settings }
  if (typeof out.control === 'string') {
    out.control = t('pgControlAuto', { control: t(`pgControl_${out.control}`) })
  }
  if (typeof out.properties === 'number') out.properties = t('pgInspFields', { count: out.properties })
  return out
}

/** Les réglages saisis, remis dans leur forme brute (contrôle et compte retirés). */
export function rawSettings(next: Settings, base: Settings): Settings {
  const out: Settings = { ...next, control: base.control }
  if (base.properties !== undefined) out.properties = base.properties
  return out
}

const ajv = createAjv({ allErrors: true })
ajv.addFormat('textarea', true)
ajv.addFormat('svg-path', true)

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

/** Ce qu'un emplacement reçoit : les réglages affichés, l'enregistré, et de quoi en
 *  appliquer un (la validation commune s'applique). */
export interface InspectorSlot {
  settings: Settings
  before: Settings
  control: Control
  /** Applique les réglages (forme affichée) ; refusés, ils restent dans le panneau. */
  apply: (next: Settings) => void
}

export function PropertyInspector({
  kind,
  name,
  schema,
  current,
  before,
  readOnly,
  onApply,
  onInvalid,
  extraSchema,
  fields,
  actions,
  notice,
}: {
  kind: SchemaKind
  name: string
  /** Le schéma de la propriété, tel qu'en mémoire. */
  schema: Schema
  /** Ses réglages en mémoire et ceux de l'enregistrement (forme de `settingsOf`). */
  current: Settings
  before: Settings
  readOnly: boolean
  /** Des réglages valides, en forme brute ; le parent les applique au document. */
  onApply: (next: Settings) => void
  /** Un réglage refusé reste dans le panneau : l'enregistrement attend. */
  onInvalid: (invalid: boolean) => void
  /** Le schéma des réglages propres à un écran (validation). */
  extraSchema?: Record<string, Schema>
  /** Les champs propres à un écran, en tête du formulaire. */
  fields?: (slot: InspectorSlot) => ReactNode
  /** Des boutons d'action sous l'en-tête. */
  actions?: ReactNode
  /** Un avis au-dessus du formulaire (refus du dernier enregistrement). */
  notice?: ReactNode
}) {
  const { t } = useTranslation()
  const shownBefore = useMemo(() => shownSettings(before, t), [before, t])
  // La saisie refusée, gardée tant qu'elle n'est pas corrigée.
  const [draft, setDraft] = useState<{ settings: Settings; problems: Map<string, string[]> } | null>(null)
  useEffect(() => {
    onInvalid(draft !== null)
  }, [draft, onInvalid])
  useEffect(() => () => onInvalid(false), [onInvalid])
  const settings = draft?.settings ?? current
  const type = typeof settings.type === 'string' ? settings.type : ''
  const meta = useMemo(() => settingsSchema(type, settings, t, extraSchema), [type, settings, t, extraSchema])
  const apply = (next: Settings) => {
    const value = rawSettings(next, current)
    const problems = new Map<string, string[]>()
    const target = propertySchemaOf(schema, value)
    if (!defaultFits(target, target.default)) problems.set('default', [t('pgInspDefault')])
    // Le contrôle déduit et le compte des sous-propriétés ne se saisissent pas.
    const typed = { ...value }
    delete typed.control
    delete typed.properties
    const valid = fits(settingsSchema(typeof value.type === 'string' ? value.type : '', value, t, extraSchema), typed)
    if (!valid || problems.size > 0) {
      setDraft({ settings: value, problems })
      return
    }
    setDraft(null)
    onApply(value)
  }
  // Seuls les réglages que la gauche ne gère pas, ceux qu'a ce type de propriété et qui
  // s'appliquent à ce genre de schéma ; les mots-clés écrits à la main dans le YAML, à part.
  const keys = Object.keys(meta.properties as Record<string, Schema>)
  const allowed = settingsFor(kind)
  const main = INSPECTOR_KEYS.filter((key) => keys.includes(key) && allowed.includes(key))
  const extras = keys.filter((key) => key.startsWith(EXTRA))
  const sections: Section[] = [
    { label: null, names: main },
    ...(extras.length > 0 ? [{ label: t('pgInspOther'), names: extras }] : []),
  ]
  const label = (key: string) => (key.startsWith(EXTRA) ? extraKeyword(key) : t(`pgInspLabel_${key}`))
  const control: Control = controlOf(propertySchemaOf(schema, rawSettings(settings, current)))
  const titleText = typeof settings.title === 'string' && settings.title ? settings.title : null
  const slot: InspectorSlot = { settings: shownSettings({ ...settings, control }, t), before: shownBefore, control, apply }
  return (
    <section className="stack pg-inspector-panel" aria-label={t('pgInspOf', { name })}>
      <div className="pg-head">
        <h3 className="pg-head-title">
          <span>{name}</span>
          <span className="pg-type-badge">{t(`pgInspType_${type}`, { defaultValue: type || '?' })}</span>
        </h3>
        {titleText ? <p className="pg-head-doc">{titleText}</p> : null}
      </div>
      {actions}
      {notice}
      <div className="pg-form-card">
        {fields ? <div className="pg-sheet pg-form">{fields(slot)}</div> : null}
        <PropertySheet
          schema={meta}
          uischema={sheetUiSchema(sections, label)}
          data={slot.settings}
          saved={shownBefore}
          readOnly={readOnly}
          problems={draft?.problems}
          locked={['control', ...extras]}
          marks={new Map(extras.map((key) => [key, t('pgMarkYaml')]))}
          variant="form"
          label={t('pgInspOf', { name })}
          onChange={apply}
        />
      </div>
    </section>
  )
}
