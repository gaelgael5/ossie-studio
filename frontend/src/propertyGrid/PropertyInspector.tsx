import { type ReactNode, useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { PropertySheet } from './PropertySheet'
import { type Control, type Schema, controlOf, controlTypeOf } from './controls'
import { type Section, sheetUiSchema } from './uischema'
import type { PropertySettings } from './valueKinds'
import { COLORATIONS, GAUGE, GAUGE_MAX_STEPS, GaugePreview, colorationOf, scaleProblem } from './gauge'
import { type DisplaySettings, allowedValues, displaySettingsOf } from './display'
import { BitsDisplayDialog, type DisplaySource, DisplaySettingsDialog } from './DisplaySettingsDialog'
import { resolveTemplate, templateOf, templatePaths } from './linkKind'
import { ConditionField, type ConditionTargets, staleCitations } from './ConditionField'
import { conditionOf } from './conditions'
import { enumLabel, itemsOf } from './controls'
import {
  EXTRA,
  INDEXABLE_TYPES,
  INDEXED,
  INSPECTOR_KEYS,
  ITEM_TYPES,
  PROPERTY_NAME,
  PROPERTY_TYPES,
  STRING_FORMATS,
  type Settings,
  extraKeyword,
  propertySchemaOf,
} from '../cartographie/propertySettings'
import { createSchemaValidator } from './schemaValidator'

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
  // « Indexée » : seuls les objets de la cartographie sont cherchés en texte intégral.
  ...INSPECTOR_KEYS.map((key) => ({ key, kinds: (key === INDEXED ? ['carto_type'] : ['carto_type', 'referentiel']) as SchemaKind[] })),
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
  const hint = (key: string) => t(`pgInspHint_${key}`, { defaultValue: '', max: HELP_MAX })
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
  if (INDEXABLE_TYPES.includes(type)) props[INDEXED] = { type: 'boolean' }
  Object.assign(props, extra)
  props.control = { type: 'string' }
  // L'aide (ticket 77e13556) : texte court, sans mise en forme — un champ d'une ligne.
  props.description = { type: 'string' }
  for (const key of Object.keys(settings)) {
    if (key.startsWith(EXTRA)) props[key] = {}
  }
  for (const [key, schema] of Object.entries(props)) {
    const text = hint(key.startsWith(EXTRA) ? 'extra' : key)
    if (text) schema.description = text
  }
  return { type: 'object', required: ['name', 'type'], properties: props }
}

/** Les contrôles qu'on choisit dans l'Inspecteur, par type de propriété (epics
 *  « Property grid - … ») : « auto » est le contrôle déduit du schéma (aucune entrée
 *  dans le fichier d'extension). Jauge à traits (ticket 2cdb871a), lien (06e46d8b),
 *  e-mail (39c5e8f0), lien par gabarit (04b3b489), date relative (e16e6698). */
export const CONTROL_CHOICES: Record<string, string[]> = {
  integer: ['auto', GAUGE, 'url_gabarit'],
  number: ['auto', 'url_gabarit'],
  string: ['auto', 'url', 'email', 'url_gabarit', 'date_relative'],
}
/** Les contrôles qui ne valent que pour certains formats (une date relative : une date). */
const CONTROL_FORMATS: Record<string, string[]> = { date_relative: ['date', 'date-time'] }
/** Les réglages propres à un contrôle, montrés sous lui quand il est choisi. */
const CONTROL_FIELDS: Record<string, string[]> = {
  [GAUGE]: ['minimum', 'maximum', 'coloration'],
  url: ['onglet'],
  url_gabarit: ['gabarit', 'onglet'],
}
/** Les réglages de contrôle qui ne sont pas des mots-clés du schéma. */
const CONTROL_KEYS = ['coloration', 'onglet', 'gabarit', 'unite', 'unitePosition']
/** L'aide d'une propriété (ticket 77e13556) : 300 caractères au plus (comme le serveur,
 *  en caractères et non en unités UTF-16). */
export const HELP_MAX = 300
/** L'unité d'une propriété numérique (ticket 8c442f92) : 12 caractères au plus. */
const UNIT_MAX = 12
const UNIT_POSITIONS = ['apres', 'avant'] as const
export const TABS = ['nouveau', 'meme'] as const

function tabOf(extension: PropertySettings | undefined): string {
  const control = extension?.controle
  const tab = control && typeof control === 'object' ? (control as Record<string, unknown>).onglet : undefined
  return tab === 'meme' ? 'meme' : 'nouveau'
}

/** Le schéma des réglages quand le contrôle se choisit : la liste des contrôles du
 *  type, puis les réglages propres au contrôle choisi. */
function withControlSettings(meta: Schema, settings: Settings, deduced: Control, choices: string[], t: TFunction): Schema {
  const props = { ...(meta.properties as Record<string, Schema>) }
  props.control = {
    type: 'string',
    enum: choices,
    'x-labels': Object.fromEntries(
      choices.map((c) => [c, c === 'auto' ? t('pgControlAuto', { control: t(`pgControl_${deduced}`) }) : t(`pgControl_${c}`)]),
    ),
    description: t('pgInspHint_controlChoice'),
  }
  if (settings.control === GAUGE) {
    props.minimum = { type: 'integer', description: t('pgInspHint_gaugeMinimum') }
    props.maximum = { type: 'integer', description: t('pgInspHint_gaugeMaximum') }
    props.coloration = {
      type: 'string',
      enum: [...COLORATIONS],
      'x-labels': Object.fromEntries(COLORATIONS.map((c) => [c, t(`pgColoration_${c}`)])),
      description: t('pgInspHint_coloration'),
    }
  }
  if (settings.control === 'url_gabarit') {
    props.gabarit = { type: 'string', description: t('pgInspHint_gabarit') }
  }
  if (settings.control === 'url' || settings.control === 'url_gabarit') {
    props.onglet = {
      type: 'string',
      enum: [...TABS],
      'x-labels': Object.fromEntries(TABS.map((tab) => [tab, t(`pgTab_${tab}`)])),
      description: t('pgInspHint_onglet'),
    }
  }
  // Le contrôle a toujours une valeur (« Automatique » au moins) : pas de choix vide.
  const required = Array.isArray(meta.required) ? (meta.required as string[]) : []
  return { ...meta, properties: props, required: [...required, 'control'] }
}

/** Les champs de l'unité d'une propriété numérique (ticket 8c442f92). */
function withUnitSettings(meta: Schema, t: TFunction): Schema {
  const props = { ...(meta.properties as Record<string, Schema>) }
  props.unite = { type: 'string', description: t('pgInspHint_unite', { max: UNIT_MAX }) }
  props.unitePosition = {
    type: 'string',
    enum: [...UNIT_POSITIONS],
    'x-labels': Object.fromEntries(UNIT_POSITIONS.map((p) => [p, t(`pgUnitPosition_${p}`)])),
    description: t('pgInspHint_unitePosition'),
  }
  return { ...meta, properties: props }
}

/** Les réglages affichés de l'unité. */
function withUnit(base: Settings, extension: PropertySettings | undefined): Settings {
  const unit = extension?.unite && typeof extension.unite === 'object' ? (extension.unite as Record<string, unknown>) : undefined
  const out: Settings = { ...base }
  if (typeof unit?.texte === 'string') out.unite = unit.texte
  else delete out.unite
  out.unitePosition = unit?.position === 'avant' ? 'avant' : 'apres'
  return out
}

/** L'entrée `unite` du fichier d'extension (undefined : aucune unité). */
function unitEntry(next: Settings): Record<string, unknown> | undefined {
  const text = typeof next.unite === 'string' ? next.unite.trim() : ''
  if (!text) return undefined
  return { texte: text, position: next.unitePosition === 'avant' ? 'avant' : 'apres' }
}

/** L'entrée `controle` du fichier d'extension pour les réglages saisis (undefined :
 *  automatique). */
function controlEntry(next: Settings): Record<string, unknown> | undefined {
  if (next.control === GAUGE) return { type: GAUGE, coloration: next.coloration === 'amelioration' ? 'amelioration' : 'risque' }
  if (next.control === 'url') return { type: 'url', onglet: next.onglet === 'meme' ? 'meme' : 'nouveau' }
  if (next.control === 'email') return { type: 'email' }
  if (next.control === 'date_relative') return { type: 'date_relative' }
  if (next.control === 'url_gabarit')
    return { type: 'url_gabarit', gabarit: typeof next.gabarit === 'string' ? next.gabarit : '', onglet: next.onglet === 'meme' ? 'meme' : 'nouveau' }
  return undefined
}

/** Pourquoi un gabarit de lien est refusé (mêmes règles que le serveur) ; null : il
 *  convient. `fields` : les champs qu'il peut employer (absents : pas de vérification). */
function templateProblem(template: string, fields: string[] | undefined): { code: string; path?: string } | null {
  if (!template.trim()) return { code: 'empty' }
  if (!/^https?:\/\//i.test(template.trim())) return { code: 'scheme' }
  const paths = templatePaths(template)
  if (paths === null) return { code: 'syntax' }
  const unknown = fields ? paths.find((p) => !fields.includes(p.split('.')[0])) : undefined
  return unknown ? { code: 'path', path: `$.${unknown}` } : null
}

/** L'aperçu d'un gabarit : chaque emplacement remplacé par le nom de son champ, en
 *  guise de valeur d'exemple. */
function TemplatePreview({ template }: { template: string }) {
  const { t } = useTranslation()
  const example = Object.fromEntries((templatePaths(template) ?? []).map((p) => [p.split('.')[0], exampleOf(p)]))
  const resolved = resolveTemplate(template, example)
  return (
    <div className="pg-gauge-preview pg-template-preview">
      <span className="pg-name">{t('pgTemplatePreview')}</span>
      <span className="mono small">{'url' in resolved ? resolved.url : template}</span>
    </div>
  )
}

/** Une valeur d'exemple pour un chemin : le nom de son dernier champ, à sa place. */
function exampleOf(path: string): unknown {
  const parts = path.split('.')
  let value: unknown = parts[parts.length - 1]
  for (const part of parts.slice(1).reverse()) value = { [part]: value }
  return value
}

/** Les réglages par propriété où `name` prend `entry` (vide : elle disparaît). */
export function withEntry(
  settings: Record<string, PropertySettings>,
  name: string,
  entry: PropertySettings,
): Record<string, PropertySettings> {
  const next = { ...settings }
  if (Object.keys(entry).length > 0) next[name] = entry
  else delete next[name]
  return next
}

/** Les réglages par propriété après le renommage de `from` en `to` (inchangés sinon). */
export function renamedEntry(
  settings: Record<string, PropertySettings>,
  from: string,
  to: string,
): Record<string, PropertySettings> {
  if (from === to || !(from in settings)) return settings
  return Object.fromEntries(Object.entries(settings).map(([key, value]) => [key === from ? to : key, value]))
}

/** Les réglages affichés d'une propriété dont le contrôle se choisit. */
function withControl(base: Settings, extension: PropertySettings | undefined, choices: string[]): Settings {
  const type = controlTypeOf(extension)
  const chosen = type && choices.includes(type) ? type : 'auto'
  const out: Settings = { ...base, control: chosen }
  for (const key of CONTROL_KEYS) delete out[key]
  if (chosen === GAUGE) out.coloration = colorationOf(extension)
  if (chosen === 'url' || chosen === 'url_gabarit') out.onglet = tabOf(extension)
  if (chosen === 'url_gabarit') out.gabarit = templateOf(extension) ?? ''
  return out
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

// Sans code évalué : la politique de contenu de l'écran l'interdit (schemaValidator.ts).
const ajv = createSchemaValidator()
ajv.addFormat('textarea', true)
ajv.addFormat('svg-path', true)

/** Une validation ponctuelle (rien n'est gardé en cache). */
function fits(schema: Schema, value: unknown): boolean {
  try {
    return ajv.validate(schema, value) === true
  } catch {
    return false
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
  extension,
  savedExtension,
  onExtension,
  display,
  templateFields,
  conditionTargets,
  hiddenInSheets,
  schemaSettings,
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
  /** Les réglages d'affichage de la propriété (section `proprietes` du fichier
   *  d'extension), en mémoire et enregistrés (ticket 2cdb871a). */
  extension?: PropertySettings
  savedExtension?: PropertySettings
  /** Les réglages d'affichage modifiés ; absent : le contrôle reste déduit (affiché). */
  onExtension?: (next: PropertySettings) => void
  /** De quoi personnaliser l'affichage par valeur (icônes, valeurs d'un référentiel lié,
   *  ticket 1341837e) ; absent : pas de bouton. */
  display?: DisplaySource
  /** Les champs qu'un gabarit de lien peut employer : les propriétés du schéma, et dans
   *  la carto la clé, le nom, la documentation (ticket 04b3b489). */
  templateFields?: string[]
  /** Les objets sur lesquels tester une condition d'affichage (ticket 10b654fa). */
  conditionTargets?: ConditionTargets
  /** La propriété est masquée dans les fiches (cartographie, ticket cfb749d4). */
  hiddenInSheets?: boolean
  /** Les réglages de toutes les propriétés du schéma, en mémoire : les conditions qui
   *  citent un champ absent sont signalées. */
  schemaSettings?: Record<string, PropertySettings>
}) {
  const { t } = useTranslation()
  const [displayOpen, setDisplayOpen] = useState(false)
  // Une propriété dont l'écran gère les réglages d'affichage : son contrôle se choisit
  // parmi ceux de son type (« Automatique », « Jauge à traits », « Lien (URL) »…).
  const propertyType = typeof current.type === 'string' ? current.type : ''
  const propertyFormat = typeof schema.format === 'string' ? schema.format : ''
  const choices = useMemo(
    () =>
      onExtension
        ? (CONTROL_CHOICES[propertyType] ?? []).filter((c) => !CONTROL_FORMATS[c] || CONTROL_FORMATS[c].includes(propertyFormat))
        : [],
    [onExtension, propertyType, propertyFormat],
  )
  const controllable = choices.length > 1
  // Une propriété numérique a une unité (ticket 8c442f92).
  const numeric = Boolean(onExtension) && (propertyType === 'integer' || propertyType === 'number')
  const shownBefore = useMemo(() => {
    const base = controllable ? withControl(before, savedExtension, choices) : shownSettings(before, t)
    return numeric ? withUnit(base, savedExtension) : base
  }, [controllable, numeric, before, savedExtension, t, choices])
  // La saisie refusée, gardée tant qu'elle n'est pas corrigée.
  const [draft, setDraft] = useState<{ settings: Settings; problems: Map<string, string[]> } | null>(null)
  useEffect(() => {
    onInvalid(draft !== null)
  }, [draft, onInvalid])
  useEffect(() => () => onInvalid(false), [onInvalid])
  const shownCurrent = useMemo(() => {
    const base = controllable ? withControl(current, extension, choices) : current
    return numeric ? withUnit(base, extension) : base
  }, [controllable, numeric, current, extension, choices])
  const settings = draft?.settings ?? shownCurrent
  const type = typeof settings.type === 'string' ? settings.type : ''
  const deduced: Control = controlOf(schema)
  const meta = useMemo(() => {
    const base = settingsSchema(type, settings, t, extraSchema)
    const withControls = controllable ? withControlSettings(base, settings, deduced, choices, t) : base
    return numeric ? withUnitSettings(withControls, t) : withControls
  }, [type, settings, t, extraSchema, controllable, numeric, deduced, choices])
  const apply = (next: Settings) => {
    const value = rawSettings(next, current)
    for (const key of CONTROL_KEYS) delete value[key]
    const problems = new Map<string, string[]>()
    const gauge = controllable && next.control === GAUGE
    if (gauge && settings.control !== GAUGE && value.minimum === undefined && value.maximum === undefined) {
      // Jauge choisie sans échelle : 1 à 5 proposés, à ajuster.
      value.minimum = 1
      value.maximum = 5
    }
    if (gauge) {
      const problem = scaleProblem(value.minimum, value.maximum)
      if (problem) {
        const at = problem === 'bounds' && !Number.isInteger(value.minimum) ? 'minimum' : 'maximum'
        problems.set(at, [t(`pgGauge_${problem}`, { max: GAUGE_MAX_STEPS })])
      }
    }
    // Une aide faite d'espaces est une aide vide : elle disparaît du schéma.
    if (typeof value.description === 'string' && !value.description.trim()) delete value.description
    if (typeof value.description === 'string' && [...value.description].length > HELP_MAX) {
      problems.set('description', [t('pgHelpTooLong', { max: HELP_MAX })])
    }
    if (numeric && typeof next.unite === 'string' && next.unite.trim().length > UNIT_MAX) {
      problems.set('unite', [t('pgUnitTooLong', { max: UNIT_MAX })])
    }
    if (controllable && next.control === 'url_gabarit') {
      const problem = templateProblem(typeof next.gabarit === 'string' ? next.gabarit : '', templateFields)
      if (problem) problems.set('gabarit', [t(`pgLinkTemplate_${problem.code}`, { path: problem.path })])
    }
    const target = propertySchemaOf(schema, value)
    if (!defaultFits(target, target.default)) problems.set('default', [t('pgInspDefault')])
    // Le contrôle déduit et le compte des sous-propriétés ne se saisissent pas.
    const typed = { ...value }
    delete typed.control
    delete typed.properties
    const valid = fits(settingsSchema(typeof value.type === 'string' ? value.type : '', value, t, extraSchema), typed)
    const entry = controllable ? controlEntry(next) : undefined
    const unit = numeric ? unitEntry(next) : undefined
    let shown: Settings = controllable ? { ...value, ...withControl({}, entry ? { controle: entry } : {}, choices) } : value
    // Une saisie refusée garde l'unité tapée telle quelle.
    if (numeric) shown = { ...shown, unite: next.unite, unitePosition: next.unitePosition ?? 'apres' }
    if (!valid || problems.size > 0) {
      setDraft({ settings: shown, problems })
      return
    }
    setDraft(null)
    onApply(value)
    if ((controllable || numeric) && onExtension) {
      const nextExtension: PropertySettings = { ...(extension ?? {}) }
      if (controllable) {
        if (entry) nextExtension.controle = entry
        else delete nextExtension.controle
      }
      if (numeric) {
        if (unit) nextExtension.unite = unit
        else delete nextExtension.unite
      }
      if (JSON.stringify(nextExtension) !== JSON.stringify(extension ?? {})) onExtension(nextExtension)
    }
  }
  // Seuls les réglages que la gauche ne gère pas, ceux qu'a ce type de propriété et qui
  // s'appliquent à ce genre de schéma ; les mots-clés écrits à la main dans le YAML, à part.
  const keys = Object.keys(meta.properties as Record<string, Schema>)
  const allowed = settingsFor(kind)
  const main = INSPECTOR_KEYS.filter((key) => keys.includes(key) && allowed.includes(key))
  if (controllable) main.push(...(CONTROL_FIELDS[String(settings.control)] ?? []))
  if (numeric) main.push('unite', 'unitePosition')
  const extras = keys.filter((key) => key.startsWith(EXTRA))
  const sections: Section[] = [
    { label: null, names: main },
    ...(extras.length > 0 ? [{ label: t('pgInspOther'), names: extras }] : []),
  ]
  const label = (key: string) => (key.startsWith(EXTRA) ? extraKeyword(key) : t(`pgInspLabel_${key}`))
  const control: Control = controlOf(propertySchemaOf(schema, rawSettings(settings, current)))
  const titleText = typeof settings.title === 'string' && settings.title ? settings.title : null
  const slot: InspectorSlot = {
    settings: controllable ? settings : shownSettings({ ...settings, control }, t),
    before: shownBefore,
    control,
    apply,
  }
  const scale =
    controllable && settings.control === GAUGE && scaleProblem(settings.minimum, settings.maximum) === null
      ? { min: settings.minimum as number, max: settings.maximum as number, coloration: settings.coloration === 'amelioration' ? ('amelioration' as const) : ('risque' as const) }
      : null
  // « Personnaliser l'affichage » (tickets 65cacaec, 1341837e) : pour une propriété
  // enregistrée à valeurs connues — énumération (ou liste à valeurs énumérées), ou valeurs
  // d'un référentiel lié (types de la cartographie).
  // Un booléen aussi (ticket 586cb202) : deux lignes, « Vrai » et « Faux ».
  const enumValues = allowedValues(schema)
  const displayValues = display?.linked
    ? display.linked.values
    : enumValues?.map((value) => {
        const label = enumLabel(schema.type === 'array' ? itemsOf(schema) : schema, value)
        return { value, hint: label !== value ? label : '' }
      })
  // Un entier se règle en masque de bits (ticket 29918d9c).
  const bits = schema.type === 'integer'
  const canDisplay = Boolean(onExtension && display && (displayValues || bits) && Object.keys(before).length > 0)
  // Condition d'affichage (ticket 10b654fa) : une expression JSLT, dans le fichier
  // d'extension ; les conditions qui citent un champ absent (propriété renommée ou
  // retirée : les expressions ne sont pas réécrites) sont signalées.
  const applyCondition = (next: string | undefined) => {
    if (!onExtension) return
    const entry: PropertySettings = { ...(extension ?? {}) }
    if (next) entry.condition = next
    else delete entry.condition
    onExtension(entry)
  }
  const stale = templateFields ? staleCitations(schemaSettings, templateFields) : []
  const applyDisplay = (next: DisplaySettings | undefined) => {
    if (!onExtension) return
    const entry: PropertySettings = { ...(extension ?? {}) }
    if (next) entry.affichage = next
    else delete entry.affichage
    onExtension(entry)
  }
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
      {canDisplay ? (
        <div className="row">
          <button type="button" className="btn btn-sm" onClick={() => setDisplayOpen(true)}>
            {t('cartoDisplayButton')}
          </button>
        </div>
      ) : null}
      {displayOpen && display && bits ? (
        <BitsDisplayDialog
          title={t('cartoDisplayTitle', { name: titleText ?? name })}
          display={displaySettingsOf(extension) ?? undefined}
          source={display}
          readOnly={readOnly}
          onApply={applyDisplay}
          onClose={() => setDisplayOpen(false)}
        />
      ) : null}
      {displayOpen && display && displayValues && !bits ? (
        <DisplaySettingsDialog
          title={t('cartoDisplayTitle', { name: titleText ?? name })}
          hint={display.linked ? t('cartoDisplayHint', { referentiel: display.linked.referentiel }) : t('pgDisplayHint')}
          values={displayValues}
          display={displaySettingsOf(extension) ?? undefined}
          source={display}
          schema={schema}
          readOnly={readOnly}
          onApply={applyDisplay}
          onClose={() => setDisplayOpen(false)}
        />
      ) : null}
      {notice}
      {stale.length > 0 ? (
        <div className="panel pg-condition-stale" role="note">
          <p className="text-warn small">{t('pgConditionStale')}</p>
          <ul className="small">
            {stale.map((s) => (
              <li key={s.property}>{t('pgConditionStaleItem', { property: s.property, fields: s.cited.join(', ') })}</li>
            ))}
          </ul>
        </div>
      ) : null}
      <div className="pg-form-card">
        {fields ? <div className="pg-sheet pg-form">{fields(slot)}</div> : null}
        <PropertySheet
          schema={meta}
          uischema={sheetUiSchema(sections, label)}
          data={slot.settings}
          saved={shownBefore}
          readOnly={readOnly}
          problems={draft?.problems}
          locked={controllable ? extras : ['control', ...extras]}
          marks={new Map(extras.map((key) => [key, t('pgMarkYaml')]))}
          variant="form"
          label={t('pgInspOf', { name })}
          onChange={apply}
        />
        {scale ? <GaugePreview key={`${scale.min}-${scale.max}`} scale={scale} /> : null}
        {controllable && settings.control === 'url_gabarit' && typeof settings.gabarit === 'string' && templatePaths(settings.gabarit) ? (
          <TemplatePreview template={settings.gabarit} />
        ) : null}
        {onExtension ? (
          <div className="pg-sheet pg-form">
            <ConditionField
              value={conditionOf(extension)}
              saved={conditionOf(savedExtension)}
              required={current.required === true}
              hiddenInSheets={hiddenInSheets}
              readOnly={readOnly}
              targets={conditionTargets}
              onChange={applyCondition}
            />
          </div>
        ) : null}
      </div>
    </section>
  )
}
