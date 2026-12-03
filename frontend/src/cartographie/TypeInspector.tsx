import { type ReactNode, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { CartoCategories, CartoComputed, CartoConstraint, CartoConstraintTargets } from '../apiClient'
import { ConstraintField } from './ConstraintField'
import { PropertyValuesDialog } from './PropertyValuesDialog'
import { useCartoDisplay } from './ValueDisplay'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../apiClient'
import type { DisplaySource } from '../propertyGrid/DisplaySettingsDialog'
import type { ConditionTargets } from '../propertyGrid/ConditionField'
import { BASE_FIELDS, ComputedField } from './ComputedField'
import type { RefModel } from '../referentiels/modelRules'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'
import { type Schema, requiredOf } from '../propertyGrid/controls'
import { PropertyInspector, rawSettings, withEntry } from '../propertyGrid/PropertyInspector'
import type { PropertySettings } from '../propertyGrid/valueKinds'
import { type Settings, applySettings, settingsOf } from './propertySettings'
import { DefinitionSetting, definitionOf, withDefinition } from '../definitions/PropertyDefinition'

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
//
// Ticket 2795a926 : le panneau est l'Inspecteur commun (`propertyGrid/PropertyInspector`),
// partagé avec l'onglet Modèle d'un référentiel ; s'y branchent ici les réglages propres
// aux types de carto — catégorie, contrainte, champ calculé, exhaustivité et affichage
// par valeur, masquer dans les fiches.

import { ProblemSummary } from './ProblemSummary'

const NEW_CATEGORY = '__new__'

/** Un refus du serveur à l'enregistrement (objets que le changement rendrait invalides). */
export interface SaveProblem {
  path: string
  code: string
  field: string
  detail?: string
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
  settings,
  savedSettings,
  onSettings,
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
  /** Réglages par propriété du fichier d'extension (contrôle, ticket 2cdb871a). */
  settings?: Record<string, PropertySettings>
  savedSettings?: Record<string, PropertySettings>
  /** Absent : le contrôle reste déduit (affiché seulement). */
  onSettings?: (next: Record<string, PropertySettings>) => void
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
    <CartoPropertyInspector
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
      extension={settings?.[name]}
      savedExtension={savedSettings?.[name]}
      onExtension={onSettings ? (entry) => onSettings(withEntry(settings ?? {}, name, entry)) : undefined}
      hiddenInSheets={isHidden}
      schemaSettings={settings}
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
    {onSettings ? (
      // Ticket 0a62d480 : la propriété renvoie à une définition du glossaire ; la clé va
      // dans la section `proprietes` du fichier d'extension, avec les autres réglages.
      <DefinitionSetting
        value={definitionOf(settings?.[name])}
        saved={definitionOf(savedSettings?.[name])}
        readOnly={readOnly}
        onChange={(key) => onSettings(withEntry(settings ?? {}, name, withDefinition(settings?.[name], key)))}
      />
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

function CartoPropertyInspector({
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
  extension,
  savedExtension,
  onExtension,
  hiddenInSheets,
  schemaSettings,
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
  extension?: PropertySettings
  savedExtension?: PropertySettings
  onExtension?: (next: PropertySettings) => void
  hiddenInSheets?: boolean
  schemaSettings?: Record<string, PropertySettings>
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [showValues, setShowValues] = useState(false)
  // « Tester sur » d'une condition d'affichage (ticket 10b654fa) : les objets du type ;
  // l'objet testé est lu en entier, tel que le voit sa fiche (propriétés à la racine,
  // clé, nom, documentation).
  const objects = useQuery({
    queryKey: ['carto-objects', exhaustive?.spaceId, exhaustive?.branchId],
    queryFn: () => api.listCartoObjects(exhaustive?.spaceId ?? '', exhaustive?.branchId ?? ''),
    enabled: Boolean(exhaustive),
  })
  const conditionTargets: ConditionTargets | undefined = exhaustive
    ? {
        options: objects.data?.objects
          .filter((o) => o.type === exhaustive.typeSlug)
          .map((o) => ({ id: o.ref, label: o.name && o.name !== o.key ? `${o.key} — ${o.name}` : o.key })),
        recordOf: async (ref) => {
          const obj = await api.getCartoObject(exhaustive.spaceId, exhaustive.branchId, ref)
          return { cle: obj.key, nom: obj.name, documentation: obj.documentation, ...obj.properties }
        },
      }
    : undefined
  // « Personnaliser l'affichage » (tickets 65cacaec, 1341837e) : les icônes et les
  // valeurs des référentiels liés, lues pour une propriété enregistrée du type ; le
  // réglage s'applique en mémoire et s'enregistre avec le type.
  const savedPropSchema = ((saved.properties ?? {}) as Record<string, Schema>)[name]
  const displayData = useCartoDisplay(exhaustive?.spaceId ?? '', exhaustive?.branchId ?? '', exhaustive && savedPropSchema ? exhaustive.typeSlug : '')
  const createIcons = useMutation({
    mutationFn: () => api.createCartoIcons(exhaustive?.spaceId ?? '', exhaustive?.branchId ?? ''),
    onSuccess: () =>
      Promise.all([['carto-display'], ['referentiels'], ['draft'], ['draftChanges']].map((queryKey) => queryClient.invalidateQueries({ queryKey }))),
  })
  const linked =
    savedConstraint?.kind === 'referentiel' && savedConstraint.editable !== false
      ? displayData.data?.properties.find((p) => p.property === name)
      : undefined
  const display: DisplaySource | undefined = exhaustive
    ? {
        icons: displayData.data ? displayData.data.icons : undefined,
        error: displayData.error ?? undefined,
        canCreateIcons: exhaustive.canCreate,
        onCreateIcons: () => createIcons.mutate(),
        creatingIcons: createIcons.isPending,
        createError: createIcons.error ?? undefined,
        linked: linked ? { referentiel: linked.referentiel, values: linked.values } : undefined,
      }
    : undefined
  const current = useMemo(
    () => settingsOf(name, schema, requiredOf(model).includes(name), cats.properties[name]),
    [name, schema, model, cats],
  )
  const savedSchema = ((saved.properties ?? {}) as Record<string, Schema>)[name]
  const before = useMemo(
    () => (savedSchema ? settingsOf(name, savedSchema, requiredOf(saved).includes(name), savedCats.properties[name]) : {}),
    [name, savedSchema, saved, savedCats],
  )
  // La catégorie, réglage propre aux types de carto : sa validation dans le panneau commun.
  const extraSchema = useMemo<Record<string, Schema>>(
    () => ({
      category:
        cats.categories.length > 0
          ? {
              type: 'string',
              enum: cats.categories.map((c) => c.slug),
              'x-labels': Object.fromEntries(cats.categories.map((c) => [c.slug, c.label])),
              'x-unset': t('pgNoCategory'),
            }
          : { type: 'string' },
    }),
    [cats, t],
  )
  const createCategory = (category: { slug: string; label: string }, settings: Settings) => {
    const nextCats: CartoCategories = { ...cats, categories: [...cats.categories, category] }
    onApply(applySettings(model, nextCats, name, { ...rawSettings(settings, current), category: category.slug }))
  }
  const refusals = refused.filter((p) => p.field === name || p.field.startsWith(`${name}/`))
  const type = typeof current.type === 'string' ? current.type : ''
  const titleText = typeof current.title === 'string' && current.title ? current.title : null
  return (
    <PropertyInspector
      kind="carto_type"
      name={name}
      schema={schema}
      current={current}
      before={before}
      readOnly={readOnly}
      onApply={(value) => onApply(applySettings(model, cats, name, value))}
      onInvalid={onInvalid}
      extraSchema={extraSchema}
      extension={extension}
      savedExtension={savedExtension}
      onExtension={onExtension}
      display={display}
      templateFields={[...Object.keys((model.properties ?? {}) as Record<string, unknown>), ...BASE_FIELDS]}
      conditionTargets={conditionTargets}
      hiddenInSheets={hiddenInSheets}
      schemaSettings={schemaSettings}
      actions={
        <>
          {/* Ticket f16cdab5 : seulement pour une propriété déjà enregistrée dans le type,
              la seule que des objets peuvent porter. */}
          {exhaustive && savedSchema ? (
            <div className="row">
              <button type="button" className="btn btn-sm" onClick={() => setShowValues(true)}>
                {t('cartoExhaustiveButton')}
              </button>
            </div>
          ) : null}
          {showValues && exhaustive ? (
            <PropertyValuesDialog
              spaceId={exhaustive.spaceId}
              branchId={exhaustive.branchId}
              typeSlug={exhaustive.typeSlug}
              property={name}
              propertyTitle={titleText ?? name}
              propertyType={type === 'array' ? (typeof current.itemType === 'string' ? current.itemType : 'string') : type}
              canCreate={exhaustive.canCreate && !readOnly && Boolean(onConstraint)}
              onClose={() => setShowValues(false)}
              onCompleted={(referentiel) =>
                onConstraint?.(name, { property: name, kind: 'referentiel', target: referentiel })
              }
              onCreated={(referentiel) => {
                setShowValues(false)
                // « pour après spécifier la contrainte » : pré-remplie, à enregistrer avec le type.
                onConstraint?.(name, { property: name, kind: 'referentiel', target: referentiel })
              }}
            />
          ) : null}
        </>
      }
      notice={
        refusals.length > 0 ? (
          <div className="notice pg-refused" role="alert">
            <span>{t('pgInspRefused')}</span>
            <ProblemSummary problems={refusals} showField={false} />
          </div>
        ) : null
      }
      fields={(slot) => (
        <>
          <CategoryField
            value={typeof slot.settings.category === 'string' ? slot.settings.category : undefined}
            saved={typeof slot.before.category === 'string' ? slot.before.category : undefined}
            cats={cats}
            readOnly={readOnly}
            onPick={(slug) => slot.apply({ ...slot.settings, category: slug })}
            onCreate={(category) => createCategory(category, slot.settings)}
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
        </>
      )}
    />
  )
}
