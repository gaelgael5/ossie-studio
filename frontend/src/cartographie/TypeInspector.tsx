import { type ReactNode, useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { createAjv } from '@jsonforms/core'
import type { CartoCategories, CartoComputed, CartoConstraint, CartoConstraintTargets } from '../apiClient'
import { ConstraintField } from './ConstraintField'
import { PropertyValuesDialog } from './PropertyValuesDialog'
import { DisplayDialog } from './ValueDisplay'
import { BASE_FIELDS, ComputedField } from './ComputedField'
import type { RefModel } from '../referentiels/modelRules'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'
import { PropertySheet } from '../propertyGrid/PropertySheet'
import { type Control, type Schema, controlOf, requiredOf } from '../propertyGrid/controls'
import { type Section, sheetUiSchema } from '../propertyGrid/uischema'
import {
  EXTRA,
  INSPECTOR_KEYS,
  ITEM_TYPES,
  PROPERTY_NAME,
  PROPERTY_TYPES,
  STRING_FORMATS,
  type Settings,
  applySettings,
  extraKeyword,
  propertySchemaOf,
  settingsOf,
} from './propertySettings'

// L'Inspecteur de l'onglet Propriétés d'un type (epic « Property grid », ticket
// 053d7451). Ticket cfb09a1b, décision de Gael : « certaines propriétés sont définies
// sur la gauche, je n'ai pas besoin qu'elles s'affichent à droite » ; il ne montre que
// ce que l'éditeur de gauche ne gère pas — la catégorie en tête (avec « Nouvelle
// catégorie… »), le libellé, la valeur par défaut, « plusieurs lignes », le contrôle
// déduit, et les mots-clés écrits à la main dans le YAML — en formulaire aéré
// (variante « form » de la fiche commune). Il travaille sur le même document en mémoire
// que la liste et le YAML : un réglage valide s'y écrit aussitôt ; un réglage refusé
// (valeur par défaut hors des règles de la propriété…) reste dans l'Inspecteur,
// signalé sous son champ, et bloque l'enregistrement tant qu'il n'est pas corrigé.

import { ProblemSummary } from './ProblemSummary'

const NEW_CATEGORY = '__new__'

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
  constraints = [],
  savedConstraints = [],
  targets,
  onConstraint,
  computed = [],
  savedComputed = [],
  computedProblems = [],
  onComputed,
  exhaustive,
  hidden = [],
  savedHidden = [],
  onHidden,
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
  /** Contraintes du type (ticket 1a0b1abb), en mémoire et enregistrées. */
  constraints?: CartoConstraint[]
  savedConstraints?: CartoConstraint[]
  /** Ce que le champ « Contrainte » propose ; absent : en cours de lecture. */
  targets?: CartoConstraintTargets
  /** Absent : pas de champ « Contrainte » (écran qui ne les gère pas). */
  onConstraint?: (property: string, next: CartoConstraint | null) => void
  /** Champs calculés du type (ticket 3846b80d), en mémoire et enregistrés. */
  computed?: CartoComputed[]
  savedComputed?: CartoComputed[]
  /** Refus du serveur sur un calcul (`computed_template`…), par propriété. */
  computedProblems?: { field: string; detail: string }[]
  /** Absent : pas de champ « Champ calculé ». */
  onComputed?: (property: string, next: CartoComputed | null) => void
  /** Absent : pas de bouton « Voir l'exhaustivité » (ticket f16cdab5). */
  exhaustive?: Exhaustive
  /** Propriétés masquées dans les grilles des objets (ticket cfb749d4). */
  hidden?: string[]
  savedHidden?: string[]
  /** Absent : pas de case « Masquer dans les fiches ». */
  onHidden?: (property: string, hidden: boolean) => void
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
  const computedField = (property: string) =>
    onComputed ? (
      <ComputedField
        key={`computed-${property}`}
        property={property}
        value={computed.find((c) => c.property === property)}
        saved={savedComputed.find((c) => c.property === property)}
        readOnly={readOnly}
        problem={computedProblems.find((p) => p.field === property)?.detail}
        onChange={(next) => onComputed(property, next)}
      />
    ) : null
  // Une propriété de base (`cle`, `nom`, `documentation`) : figée par ArchiMate, seul
  // son calcul se règle (ticket 3846b80d, « même les propriétés de base »).
  if (name !== null && BASE_FIELDS.includes(name) && !schema) {
    return (
      <div className="stack">
        <div className="pg-insp-head">
          <strong>{name}</strong> <span className="muted">{t('pgComputedBase')}</span>
        </div>
        <div className="pg-sheet pg-form">{computedField(name)}</div>
      </div>
    )
  }
  if (name === null || !schema || typeof schema !== 'object') {
    return <p className="empty-note">{t('pgInspPick')}</p>
  }
  const required = Array.isArray(model.required) && (model.required as string[]).includes(name)
  const isHidden = hidden.includes(name)
  return (
    <>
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
      constraint={constraints.find((c) => c.property === name)}
      savedConstraint={savedConstraints.find((c) => c.property === name)}
      targets={targets}
      onConstraint={onConstraint}
      computedField={computedField(name)}
      exhaustive={exhaustive}
    />
    {onHidden ? (
      // Ticket cfb749d4 (Gael : « cacher le champ dans les propertyGrid ») : la valeur
      // reste dans les objets ; seule la grille des fiches ne la montre plus.
      <div className={`field carto-hidden-field${isHidden !== savedHidden.includes(name) ? ' pg-changed' : ''}`}>
        <label className="row">
          <input
            type="checkbox"
            checked={isHidden}
            disabled={readOnly || (required && !isHidden)}
            onChange={(e) => onHidden(name, e.target.checked)}
          />
          {t('cartoHideProperty')}
        </label>
        <span className="field-hint">{required && !isHidden ? t('cartoHidePropertyRequired') : t('cartoHidePropertyHint')}</span>
      </div>
    ) : null}
    </>
  )
}

/** De quoi lire les valeurs saisies d'une propriété et en créer un référentiel. */
export interface Exhaustive {
  spaceId: string
  branchId: string
  typeSlug: string
  canCreate: boolean
}

/** Le champ « Catégorie » : liste des catégories du type, « Sans catégorie » et
 *  « Nouvelle catégorie… », qui crée la catégorie sur place et y range la propriété
 *  (même création que le panneau des catégories sous la liste). */
function CategoryField({
  value,
  saved,
  cats,
  readOnly,
  onPick,
  onCreate,
}: {
  value: string | undefined
  saved: string | undefined
  cats: CartoCategories
  readOnly: boolean
  onPick: (slug: string | undefined) => void
  onCreate: (category: { slug: string; label: string }) => void
}) {
  const { t } = useTranslation()
  const pair = useLabelSlug()
  const [adding, setAdding] = useState(false)
  const taken = cats.categories.some((c) => c.slug === pair.finalSlug)
  const canAdd = pair.label.trim() !== '' && pair.finalSlug !== '' && !taken
  const close = () => {
    pair.reset()
    setAdding(false)
  }
  const create = () => {
    if (!canAdd) return
    onCreate({ slug: pair.finalSlug, label: pair.label.trim() })
    close()
  }
  return (
    <div className={`pg-row${(value ?? '') !== (saved ?? '') ? ' modified' : ''}`} data-testid="pg-row-category">
      <label className="pg-name" htmlFor="pg-insp-category">
        {t('pgInspLabel_category')}
      </label>
      <span className="pg-help">{t('pgInspHint_category')}</span>
      <div className="pg-cell">
        <select
          id="pg-insp-category"
          className="select"
          value={adding ? NEW_CATEGORY : (value ?? '')}
          disabled={readOnly}
          onChange={(e) => {
            if (e.target.value === NEW_CATEGORY) setAdding(true)
            else onPick(e.target.value || undefined)
          }}
        >
          <option value="">{t('pgNoCategory')}</option>
          {cats.categories.map((c) => (
            <option key={c.slug} value={c.slug}>
              {c.label}
            </option>
          ))}
          {!readOnly ? <option value={NEW_CATEGORY}>{t('cartoCategoryNew')}</option> : null}
        </select>
        {adding ? (
          <div
            className="pg-new-category"
            role="group"
            aria-label={t('pgInspNewCategory')}
            onKeyDown={(e) => {
              if (e.key === 'Enter') create()
              if (e.key === 'Escape') close()
            }}
          >
            <LabelSlugFields
              idPrefix="pg-insp-category"
              state={pair}
              labelText={t('cartoCategoryLabel')}
              slugText={t('cartoCategorySlug')}
            />
            {taken ? <span className="pg-error">{t('cartoCategoryTaken', { slug: pair.finalSlug })}</span> : null}
            <div className="row">
              <button type="button" className="btn btn-primary btn-sm" disabled={!canAdd} onClick={create}>
                {t('cartoCategoryCreate')}
              </button>
              <button type="button" className="btn btn-sm" onClick={close}>
                {t('cancelEdit')}
              </button>
            </div>
          </div>
        ) : null}
      </div>
    </div>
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
  constraint,
  savedConstraint,
  targets,
  onConstraint,
  computedField,
  exhaustive,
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
  constraint: CartoConstraint | undefined
  savedConstraint: CartoConstraint | undefined
  targets: CartoConstraintTargets | undefined
  onConstraint?: (property: string, next: CartoConstraint | null) => void
  computedField?: ReactNode
  exhaustive?: Exhaustive
}) {
  const { t } = useTranslation()
  const [showValues, setShowValues] = useState(false)
  const [showDisplay, setShowDisplay] = useState(false)
  const current = useMemo(
    () => settingsOf(name, schema, requiredOf(model).includes(name), cats.properties[name]),
    [name, schema, model, cats],
  )
  const savedSchema = ((saved.properties ?? {}) as Record<string, Schema>)[name]
  const before = useMemo(
    () =>
      savedSchema
        ? shown(settingsOf(name, savedSchema, requiredOf(saved).includes(name), savedCats.properties[name]), t)
        : {},
    [name, savedSchema, saved, savedCats, t],
  )
  // La saisie refusée, gardée tant qu'elle n'est pas corrigée.
  const [draft, setDraft] = useState<{ settings: Settings; problems: Map<string, string[]> } | null>(null)
  useEffect(() => {
    onInvalid(draft !== null)
  }, [draft, onInvalid])
  useEffect(() => () => onInvalid(false), [onInvalid])
  const settings = draft?.settings ?? current
  const type = typeof settings.type === 'string' ? settings.type : ''
  const meta = useMemo(() => settingsSchema(type, settings, cats, t), [type, settings, cats, t])
  const apply = (next: Settings) => {
    const value = raw(next, current)
    const problems = new Map<string, string[]>()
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
  const createCategory = (category: { slug: string; label: string }) => {
    const nextCats: CartoCategories = { ...cats, categories: [...cats.categories, category] }
    setDraft(null)
    onApply(applySettings(model, nextCats, name, { ...raw(settings, current), category: category.slug }))
  }
  // Seuls les réglages que la gauche ne gère pas, et ceux qu'a ce type de propriété ;
  // les mots-clés écrits à la main dans le YAML, à part.
  const keys = Object.keys(meta.properties as Record<string, Schema>)
  const main = INSPECTOR_KEYS.filter((key) => keys.includes(key))
  const extras = keys.filter((key) => key.startsWith(EXTRA))
  const sections: Section[] = [
    { label: null, names: main },
    ...(extras.length > 0 ? [{ label: t('pgInspOther'), names: extras }] : []),
  ]
  const label = (key: string) => (key.startsWith(EXTRA) ? extraKeyword(key) : t(`pgInspLabel_${key}`))
  const refusals = refused.filter((p) => p.field === name || p.field.startsWith(`${name}/`))
  const control: Control = controlOf(propertySchemaOf(schema, raw(settings, current)))
  const titleText = typeof settings.title === 'string' && settings.title ? settings.title : null
  return (
    <section className="stack pg-inspector-panel" aria-label={t('pgInspOf', { name })}>
      <div className="pg-head">
        <h3 className="pg-head-title">
          <span>{name}</span>
          <span className="pg-type-badge">{t(`pgInspType_${type}`, { defaultValue: type || '?' })}</span>
        </h3>
        {titleText ? <p className="pg-head-doc">{titleText}</p> : null}
      </div>
      {/* Ticket f16cdab5 : seulement pour une propriété déjà enregistrée dans le type,
          la seule que des objets peuvent porter. */}
      {exhaustive && savedSchema ? (
        <div className="row">
          <button type="button" className="btn btn-sm" onClick={() => setShowValues(true)}>
            {t('cartoExhaustiveButton')}
          </button>
          {/* Ticket 65cacaec : seulement une fois la contrainte « Référentiel » enregistrée
              (à clé simple) ; l'affichage se règle sur les valeurs de ce référentiel. */}
          {savedConstraint?.kind === 'referentiel' && savedConstraint.editable !== false ? (
            <button type="button" className="btn btn-sm" onClick={() => setShowDisplay(true)}>
              {t('cartoDisplayButton')}
            </button>
          ) : null}
        </div>
      ) : null}
      {showDisplay && exhaustive ? (
        <DisplayDialog
          spaceId={exhaustive.spaceId}
          branchId={exhaustive.branchId}
          typeSlug={exhaustive.typeSlug}
          property={name}
          propertyTitle={titleText ?? name}
          readOnly={readOnly}
          canCreateIcons={exhaustive.canCreate}
          onClose={() => setShowDisplay(false)}
        />
      ) : null}
      {showValues && exhaustive ? (
        <PropertyValuesDialog
          spaceId={exhaustive.spaceId}
          branchId={exhaustive.branchId}
          typeSlug={exhaustive.typeSlug}
          property={name}
          propertyTitle={titleText ?? name}
          propertyType={type === 'array' ? (typeof settings.itemType === 'string' ? settings.itemType : 'string') : type}
          canCreate={exhaustive.canCreate && !readOnly && Boolean(onConstraint)}
          onClose={() => setShowValues(false)}
          onCreated={(referentiel) => {
            setShowValues(false)
            // « pour après spécifier la contrainte » : pré-remplie, à enregistrer avec le type.
            onConstraint?.(name, { property: name, kind: 'referentiel', target: referentiel })
          }}
        />
      ) : null}
      {refusals.length > 0 ? (
        <div className="notice pg-refused" role="alert">
          <span>{t('pgInspRefused')}</span>
          <ProblemSummary problems={refusals} showField={false} />
        </div>
      ) : null}
      <div className="pg-form-card">
        <div className="pg-sheet pg-form">
          <CategoryField
          value={typeof settings.category === 'string' ? settings.category : undefined}
          saved={typeof before.category === 'string' ? before.category : undefined}
          cats={cats}
          readOnly={readOnly}
          onPick={(slug) => apply({ ...shown({ ...settings, control }, t), category: slug })}
          onCreate={createCategory}
        />
          {onConstraint ? (
            <ConstraintField
              key={name}
              property={name}
              propertyType={type}
              value={constraint}
              saved={savedConstraint}
              targets={targets}
              readOnly={readOnly}
              onChange={(next) => onConstraint(name, next)}
            />
          ) : null}
          {computedField}
        </div>
        <PropertySheet
        schema={meta}
        uischema={sheetUiSchema(sections, label)}
        data={shown({ ...settings, control }, t)}
        saved={before}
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
