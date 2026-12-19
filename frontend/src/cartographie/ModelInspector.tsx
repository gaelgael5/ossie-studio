import { useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { UPDATE, cartoKind, useKindRights } from '../kindRights'
import { api } from '../apiClient'
import type { CartoEnd, CartoLinkChoices, CartoObjectDetail } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { PropertySheet } from '../propertyGrid/PropertySheet'
import { type Schema, objectColor, sameValue } from '../propertyGrid/controls'
import { sectionsOf, sheetUiSchema } from '../propertyGrid/uischema'
import { lockHint } from './ObjectLock'
import { cartoObjectPath } from './ObjectsTab'
import { linkedProperties, useLinkChoices } from './ReferentielFields'
import { DisplayIcons } from '../propertyGrid/display'
import { ObjectCultureLabels, ShownCultureSheet } from './ModelCultures'
import type { CultureControls } from './ModelCultures'
import { ElementLegendMarks } from './ModelLegend'
import type { LegendControls } from './ModelLegend'
import { NoteColorInspector } from './NoteColor'
import type { NoteColorControls } from './NoteColor'
import { OpenSplitLink } from '../components/OpenSplitLink'

// L'inspecteur du diagramme d'un modèle (epic « Property grid », ticket 5468fbed) : à
// droite du diagramme, l'objet de cartographie de l'élément ou de la relation
// sélectionné, en grille compacte (variante « inspector » de la fiche commune) : une
// section « Identité », puis une par catégorie du type, puis « Sans catégorie ». Sur
// le diagramme, il remplace l'édition en place : le composant `urban-archimate` ne
// montre plus son propre panneau (`no-properties`) et n'écrit rien.
//
// Les modifications restent dans la page jusqu'à « Enregistrer » du modèle, qui les
// envoie avec le dessin, en un seul enregistrement, avec les contrôles de la fiche
// de l'objet. Les propriétés liées à un référentiel se choisissent sur la fiche de
// l'objet : ici, en lecture seule, avec leur repère.

/** Ce que l'inspecteur modifie d'un objet. */
export interface ObjectEdit {
  name: string
  documentation: string
  properties: Record<string, unknown>
}

/** Un objet de la sélection, tel que le composant le signale (`elements`). */
export interface DiagramSelectionElement {
  cle?: string
  /** 'node' | 'connection' | 'note' | 'cadre'. */
  kind: string
  /** Son identifiant dans la vue (nœud ou connexion). */
  viewElementId?: string
  /** Un élément générique ou un lien dessiné seulement (maquette, ticket 4a43e2d2) : sans clé. */
  generique?: boolean
  /** La couleur de fond d'une note (urban-archimate 0.17.0) : un id, null pour le fond par défaut. */
  couleur?: string | null
}

/** La sélection signalée par le composant (événement `selection`). `cle` et `kind` sont
 * ceux du PREMIER objet sélectionné ; `elements`, tous (urban-archimate 0.12.0, « Tout
 * sélectionner » du clic droit et Ctrl + A / Cmd + A, ticket 85ad9e27). */
export interface DiagramSelection {
  cle?: string
  kind?: string | null
  viewElementId?: string
  generique?: boolean
  /** La couleur de fond du premier objet, une note (ticket b7963f48). */
  couleur?: string | null
  elements?: DiagramSelectionElement[]
}

/** L'élément générique ou le lien dessiné seulement sélectionné (maquette, ticket 4a43e2d2),
 * tel que le modèle en cours le dessine. */
export interface GenericSelection {
  kind: 'node' | 'connection'
  /** Son identifiant dans la vue (`viewElementId`), que prennent `attachGeneric` et `associateLink`. */
  id: string
  /** Le titre de son type de l'espace (le slug si le type est inconnu). */
  typeTitle: string
  /** Le libellé de son type ArchiMate. */
  archimate: string
  nom?: string
  /** Un lien : le nom de ses deux extrémités, et s'il relie deux objets de la cartographie. */
  source?: string
  cible?: string
  objects?: boolean
}

// L'ordre des genres dans le résumé d'une sélection de plusieurs objets.
const SELECTED_KINDS = ['node', 'connection', 'note', 'cadre'] as const

/** Un refus du serveur à l'enregistrement, pour l'objet `key` (`type/CLÉ`). */
export interface ObjectRefusal {
  key: string
  problems: { code: string; field: string }[]
}

const IDENTITY_KEYS = ['cle', 'type', 'nom', 'source', 'cible', 'documentation']
const FIELD_CODES: Record<string, string> = {
  property_required: 'value_required',
  property_unknown: 'value_unknown_property',
  property_invalid: 'other',
  object_name_missing: 'value_required',
}

function endLabel(end: CartoEnd | undefined, fallback: string | null): string | undefined {
  if (end?.key) return end.name ? `${end.key} · ${end.name}` : end.key
  return fallback ?? undefined
}

function editOf(detail: CartoObjectDetail): ObjectEdit {
  return { name: detail.name, documentation: detail.documentation, properties: detail.properties ?? {} }
}

export function sameEdit(a: ObjectEdit, b: ObjectEdit): boolean {
  const keys = new Set([...Object.keys(a.properties), ...Object.keys(b.properties)])
  return (
    a.name === b.name &&
    a.documentation === b.documentation &&
    [...keys].every((k) => sameValue(a.properties[k], b.properties[k]))
  )
}

export function ModelInspector({
  spaceId,
  branchId,
  selection,
  objectRef,
  model,
  edits,
  readOnly,
  refusal,
  onEdit,
  onInvalid,
  generic,
  onAttach,
  onAssociate,
  onRenameGeneric,
  cultures,
  legend,
  noteColors,
  modelExtra,
}: {
  spaceId: string
  branchId: string
  selection: DiagramSelection | null
  /** L'objet de l'élément sélectionné (`type/CLÉ`) ; undefined : pas d'objet dans l'espace. */
  objectRef: string | undefined
  /** Le modèle, montré quand rien n'est sélectionné. */
  model: { name: string; elements: number; relationships: number }
  edits: Map<string, ObjectEdit>
  readOnly: boolean
  refusal: ObjectRefusal | null
  onEdit: (ref: string, edit: ObjectEdit | null) => void
  onInvalid: (ref: string, invalid: boolean) => void
  /** L'élément générique ou le lien dessiné sélectionné seul (ticket 4a43e2d2). */
  generic?: GenericSelection | null
  /** « Rattacher à un objet » d'un élément générique (identifiant du nœud dans la vue). */
  onAttach?: (nodeId: string) => void
  /** « Associer à une relation » d'un lien dessiné (identifiant de la connexion dans la vue). */
  onAssociate?: (connectionId: string) => void
  /** Renomme l'élément générique ou le lien dessiné sélectionné (texte vide : sans nom). */
  onRenameGeneric?: (generic: GenericSelection, name: string) => void
  /** Les cultures du modèle (ticket cde9907e) ; absentes : pas de culture à montrer. */
  cultures?: CultureControls
  /** La légende du modèle (ticket 87a8eec1) ; absente : pas de case à montrer. */
  legend?: LegendControls
  /** La couleur de fond des notes (ticket b7963f48) ; absente : pas de ligne à montrer. */
  noteColors?: NoteColorControls
  /** Sous le résumé du modèle (rien de sélectionné) : ce qui le référence, comme les colonnes
   *  de contrats (ticket 682eb892). */
  modelExtra?: ReactNode
}) {
  const { t } = useTranslation()
  const can = useKindRights(spaceId)
  // Plusieurs objets sélectionnés : leur nombre par genre, jamais la fiche du premier comme
  // s'il était seul (ticket 85ad9e27). Les modifier d'un coup n'est pas prévu.
  const elements = selection?.elements ?? []
  if (elements.length > 1) return <SelectionSummary elements={elements} />
  if (generic) {
    return (
      <>
        <GenericInspector
          generic={generic}
          readOnly={readOnly}
          onAction={() => (generic.kind === 'node' ? onAttach?.(generic.id) : onAssociate?.(generic.id))}
          onRename={onRenameGeneric ? (name) => onRenameGeneric(generic, name) : undefined}
        />
        {/* Un élément générique n'a pas de clé : le composant le désigne par son nœud dans la
            vue affichée. Un lien dessiné n'est pas marqué (une relation non plus). */}
        {legend && generic.kind === 'node' ? (
          <ElementLegendMarks key={generic.id} target={{ viewElementId: generic.id }} controls={legend} />
        ) : null}
      </>
    )
  }
  // Une note seule : sa couleur de fond, dans la palette du composant (ticket b7963f48).
  if (selection?.kind === 'note' && selection.viewElementId && noteColors && noteColors.palette.length > 0) {
    return <NoteColorInspector key={selection.viewElementId} noteId={selection.viewElementId} controls={noteColors} />
  }
  const object = selection?.cle && (selection.kind === 'node' || selection.kind === 'connection')
  if (!object)
    return (
      <>
        <ModelSummary model={model} cultures={cultures} />
        {modelExtra}
      </>
    )
  // Les libellés par culture sont ceux du modèle, pas de l'objet : ils suivent le droit de
  // modifier le modèle, même sur un objet verrouillé ou une relation pas encore écrite.
  const labels = cultures && selection.cle ? <ObjectCultureLabels key={selection.cle} objectKey={selection.cle} controls={cultures} /> : null
  // Les marques de légende aussi (ticket 87a8eec1) : propres au modèle, elles suivent le droit
  // de le modifier, pas celui de l'objet. Un élément seulement : les relations ne se marquent pas.
  const marks =
    legend && selection.cle && selection.kind === 'node' ? (
      <ElementLegendMarks key={`legend:${selection.cle}`} target={selection.cle} controls={legend} />
    ) : null
  if (!objectRef) {
    return (
      <>
        <p className="empty-note">{t('pgInspNewRelation', { key: selection.cle })}</p>
        {marks}
        {labels}
      </>
    )
  }
  return (
    <>
      <ObjectInspector
        key={objectRef}
        spaceId={spaceId}
        branchId={branchId}
        objectRef={objectRef}
        edit={edits.get(objectRef)}
        // Droit « modifier » sur le type de l'objet ou de la relation (ticket e33f145d) : sans
        // lui, l'inspecteur reste en lecture (le serveur refuserait l'enregistrement).
        readOnly={readOnly || !can(cartoKind(objectRef.split('/')[0], selection.kind === 'connection'), UPDATE)}
        refusal={refusal?.key === objectRef ? refusal : null}
        onEdit={(edit) => onEdit(objectRef, edit)}
        onInvalid={(invalid) => onInvalid(objectRef, invalid)}
      />
      {marks}
      {labels}
    </>
  )
}

function SelectionSummary({ elements }: { elements: DiagramSelectionElement[] }) {
  const { t } = useTranslation()
  const counts = new Map<string, number>()
  for (const element of elements) {
    const kind = (SELECTED_KINDS as readonly string[]).includes(element.kind) ? element.kind : 'other'
    counts.set(kind, (counts.get(kind) ?? 0) + 1)
  }
  const parts = [...SELECTED_KINDS, 'other']
    .filter((kind) => counts.has(kind))
    .map((kind) => t(`pgInspSelected_${kind}`, { count: counts.get(kind) }))
  return (
    <section className="stack pg-inspector-panel" aria-label={t('pgInspSelection')}>
      <p role="status">
        {t('pgInspSelectionCount', { parts: parts.join(', ') })}
      </p>
      <p className="pg-head-doc">{t('pgInspSelectionHint')}</p>
    </section>
  )
}

/** Un élément générique ou un lien dessiné seulement (maquette, ticket 4a43e2d2) : ce qu'il
 * est, son type, son nom, et son action. Il n'a pas d'objet dans la cartographie, donc pas de
 * fiche. Son nom se change sur le dessin (double-clic) ou ici (Gael, 15/12/2026 : « on ne
 * peut pas la renommer dans la propertygrid »). */
function GenericInspector({
  generic,
  readOnly,
  onAction,
  onRename,
}: {
  generic: GenericSelection
  readOnly: boolean
  onAction: () => void
  onRename?: (name: string) => void
}) {
  const { t } = useTranslation()
  const link = generic.kind === 'connection'
  const title = link ? t('pgInspGenericLink') : t('pgInspGeneric')
  // « Associer à une relation » veut deux objets : sinon grisé, avec la raison au survol.
  const blocked = link && !generic.objects ? t('pgInspGenericAssociateWhy') : null
  return (
    <section className="stack pg-inspector-panel" aria-label={title}>
      <div className="pg-head">
        <h3 className="pg-head-title">{title}</h3>
        <p className="pg-head-doc">{link ? t('pgInspGenericLinkHint') : t('pgInspGenericHint')}</p>
      </div>
      <dl className="carto-file-list">
        <dt>{t('pgInspGenericName')}</dt>
        <dd>
          {readOnly || !onRename ? (
            generic.nom || <span className="muted">{t('pgInspGenericUnnamed')}</span>
          ) : (
            // Remonté quand le nom change ailleurs (double-clic sur le dessin) : il repart du nom.
            <GenericNameInput key={`${generic.id}:${generic.nom ?? ''}`} name={generic.nom ?? ''} onRename={onRename} />
          )}
        </dd>
        <dt>{t('pgInspGenericType')}</dt>
        <dd>{generic.typeTitle}</dd>
        <dt>{t('pgInspGenericArchimate')}</dt>
        <dd>{generic.archimate}</dd>
        {link ? (
          <>
            <dt>{t('pgInspGenericSource')}</dt>
            <dd>{generic.source}</dd>
            <dt>{t('pgInspGenericTarget')}</dt>
            <dd>{generic.cible}</dd>
          </>
        ) : null}
      </dl>
      {readOnly ? null : (
        <div className="row">
          <button type="button" className="btn btn-sm" disabled={Boolean(blocked)} title={blocked ?? undefined} onClick={onAction}>
            {link ? t('pgInspGenericAssociate') : t('pgInspGenericAttach')}
          </button>
        </div>
      )}
      {blocked && !readOnly ? <p className="muted small">{blocked}</p> : null}
    </section>
  )
}

/** Le nom d'un générique, appliqué en quittant le champ ou par Entrée ; Échap rend le nom. */
function GenericNameInput({ name, onRename }: { name: string; onRename: (name: string) => void }) {
  const { t } = useTranslation()
  const [text, setText] = useState(name)
  const commit = () => {
    if (text.trim() !== name) onRename(text.trim())
  }
  return (
    <input
      className="input"
      aria-label={t('pgInspGenericName')}
      placeholder={t('pgInspGenericUnnamed')}
      value={text}
      onChange={(e) => setText(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => {
        if (e.key === 'Enter') {
          e.preventDefault()
          commit()
        } else if (e.key === 'Escape') setText(name)
      }}
    />
  )
}

function ModelSummary({
  model,
  cultures,
}: {
  model: { name: string; elements: number; relationships: number }
  cultures?: CultureControls
}) {
  const { t } = useTranslation()
  // Le nom en ligne de la grille, pas en titre : le titre de la page le porte déjà.
  const schema: Schema = {
    type: 'object',
    properties: { nom: { type: 'string' }, elements: { type: 'integer' }, relationships: { type: 'integer' } },
  }
  const data = { nom: model.name, elements: model.elements, relationships: model.relationships }
  return (
    <section className="stack pg-inspector-panel" aria-label={t('pgInspModel', { name: model.name })}>
      <p className="pg-head-doc">{t('pgInspModelHint')}</p>
      <PropertySheet
        schema={schema}
        uischema={sheetUiSchema([{ label: t('pgInspSection_model'), names: ['nom', 'elements', 'relationships'] }])}
        data={data}
        saved={data}
        readOnly
        variant="inspector"
        foldable
        label={t('pgInspModel', { name: model.name })}
        onChange={() => undefined}
      />
      {cultures ? <ShownCultureSheet controls={cultures} /> : null}
    </section>
  )
}

function ObjectInspector({
  spaceId,
  branchId,
  objectRef,
  edit,
  readOnly,
  refusal,
  onEdit,
  onInvalid,
}: {
  spaceId: string
  branchId: string
  objectRef: string
  edit: ObjectEdit | undefined
  readOnly: boolean
  refusal: ObjectRefusal | null
  onEdit: (edit: ObjectEdit | null) => void
  onInvalid: (invalid: boolean) => void
}) {
  const { t } = useTranslation()
  const detail = useQuery({
    queryKey: ['carto-object', spaceId, branchId, objectRef],
    queryFn: () => api.getCartoObject(spaceId, branchId, objectRef),
  })
  const choices = useLinkChoices(spaceId, branchId, detail.data?.type ?? '').data
  if (detail.isPending) return <p className="muted">{t('loading')}</p>
  if (detail.error) return <ErrorList messages={errorMessages(t, detail.error)} />
  const { schema, locked } = constrainedSchema(detail.data.schema, choices)
  // Bug 8e3d90ce : un objet verrouillé (sa fiche, son type pour un objet importé, une
  // extrémité pour une relation) se lit ici sans se modifier, avec le message de sa fiche
  // (Gael, 06/12/2026 : « le diagram ne permet que de le pointer »). Le serveur refuse de
  // toute façon l'enregistrement ; l'écran évite de laisser saisir ce qui sera refusé.
  const lockNote = lockHint(t, detail.data)
  return (
    <ObjectSheets
      detail={schema === detail.data.schema ? detail.data : { ...detail.data, schema }}
      linked={[...linkedProperties(choices)]}
      locked={locked}
      edit={edit}
      readOnly={readOnly || lockNote !== null}
      lockNote={lockNote}
      refusal={refusal}
      onEdit={onEdit}
      onInvalid={onInvalid}
    />
  )
}

/** Ticket 10283112 (Gael : « sur le composant criticity qui est contraint je n'arrive pas
 *  à l'éditer, je devrais pouvoir sélectionner dans une liste et voir l'icône choisie ») :
 *  une propriété contrainte à clé simple (référentiel, type, domaine) devient une
 *  énumération de ses valeurs admises, avec leur libellé (`x-labels`) ; son affichage
 *  par valeur (icône, badge) vient de ses réglages, par le registre des rendus (ticket
 *  4af73d7e). Seul un lien à clé composée, qui se choisit d'un coup sur plusieurs
 *  propriétés, reste verrouillé. Une valeur absente du référentiel est alors signalée
 *  par la grille, comme le serveur la signale. */
export function constrainedSchema(
  schema: Schema | null,
  choices: CartoLinkChoices | undefined,
  {
    keep,
    plain = false,
  }: {
    /** Ticket dac3b05f (panneau de l'onglet Objets, en lecture) : la valeur de l'objet
     *  reste admise telle quelle, même absente du référentiel ou au-delà des choix
     *  rendus ; la garder est permis (la fiche la signale), la grille ne la refuse pas. */
    keep?: Record<string, unknown>
    /** Le label seul, comme la fiche (ticket 16802124), sans la clé en second. */
    plain?: boolean
  } = {},
): { schema: Schema | null; locked: string[] } {
  const links = choices?.links ?? []
  const locked = links.filter((l) => l.properties.length > 1).flatMap((l) => l.properties)
  const properties = (schema?.properties ?? {}) as Record<string, Schema>
  const next: Record<string, Schema> = { ...properties }
  let changed = false
  for (const link of links) {
    if (link.properties.length !== 1) continue
    const prop = link.properties[0]
    const base = properties[prop]
    // Un tableau (plusieurs valeurs) garde son verrou : hors du ticket. Sans valeur
    // admise (référentiel vide ou illisible), rien à choisir : verrouillée aussi (une
    // énumération vide n'est pas un schéma valide).
    if (!base || base.type === 'array' || !link.readable || link.choices.length === 0) {
      locked.push(prop)
      continue
    }
    const values = link.choices.map((c) => c.value[prop])
    const kept = keep?.[prop]
    if (kept !== undefined && kept !== null && kept !== '' && !values.some((v) => String(v) === String(kept))) {
      values.push(kept)
    }
    const labels: Record<string, string> = {}
    for (const c of link.choices) labels[String(c.value[prop])] = c.hint && !plain ? `${c.label} — ${c.hint}` : c.label
    next[prop] = { ...base, enum: values, 'x-labels': labels }
    changed = true
  }
  return { schema: changed && schema ? { ...schema, properties: next } : schema, locked }
}

function ObjectSheets({
  detail,
  linked,
  locked,
  edit,
  readOnly,
  lockNote,
  refusal,
  onEdit,
  onInvalid,
}: {
  detail: CartoObjectDetail
  linked: string[]
  /** Les propriétés contraintes qui ne se choisissent pas ici (clé composée). */
  locked: string[]
  edit: ObjectEdit | undefined
  readOnly: boolean
  /** Pourquoi l'objet est verrouillé (message de sa fiche) ; null : il ne l'est pas. */
  lockNote: string | null
  refusal: ObjectRefusal | null
  onEdit: (edit: ObjectEdit | null) => void
  onInvalid: (invalid: boolean) => void
}) {
  const { t } = useTranslation()
  const saved = useMemo(() => editOf(detail), [detail])
  const current = edit ?? saved
  const relation = detail.source !== null || detail.target !== null
  const [identityErrors, setIdentityErrors] = useState<Set<string>>(new Set())
  const [propertyErrors, setPropertyErrors] = useState<Set<string>>(new Set())
  const invalid = identityErrors.size + propertyErrors.size > 0
  // Une saisie invalide reste en attente quand on sélectionne autre chose : elle bloque
  // l'enregistrement jusqu'à sa correction (pas de remise à zéro au démontage).
  const report = useRef(onInvalid)
  report.current = onInvalid
  useEffect(() => {
    report.current(invalid)
  }, [invalid])
  const change = (next: ObjectEdit) => onEdit(sameEdit(next, saved) ? null : next)

  // Identité : clé et type figés, nom ; pour une relation, ses extrémités en lecture.
  const identityNames = IDENTITY_KEYS.filter((k) => relation || (k !== 'source' && k !== 'cible'))
  const identitySchema: Schema = {
    type: 'object',
    required: ['nom'],
    properties: {
      cle: { type: 'string' },
      type: { type: 'string' },
      nom: { type: 'string', minLength: 1 },
      ...(relation ? { source: { type: 'string' }, cible: { type: 'string' } } : {}),
      documentation: { type: 'string', format: 'textarea' },
    },
  }
  const identityOf = (value: ObjectEdit) => ({
    cle: detail.key,
    type: detail.type_title || detail.type,
    // Vide : « requis », comme sur la fiche de l'objet.
    nom: value.name || undefined,
    ...(relation
      ? { source: endLabel(detail.ends?.source, detail.source), cible: endLabel(detail.ends?.target, detail.target) }
      : {}),
    documentation: value.documentation || undefined,
  })

  // Les refus du serveur, sous le champ en cause.
  const messages = (fields: (field: string) => string | null) => {
    const out = new Map<string, string[]>()
    for (const p of refusal?.problems ?? []) {
      const field = fields(p.field || (p.code === 'object_name_missing' ? 'nom' : ''))
      if (!field) continue
      const code = FIELD_CODES[p.code] ?? 'other'
      out.set(field, [...(out.get(field) ?? []), t(`refValueError_${code}`, { defaultValue: t('refValueError_other') })])
    }
    return out
  }
  const schema = detail.schema
  const propertyNames = Object.keys((schema?.properties ?? {}) as Record<string, unknown>)
  const sections = schema
    ? sectionsOf(schema, detail.categories ?? null, null, t('pgNoCategory'), t('pgArchimate')).map((s) => ({
        ...s,
        label: s.label ?? t('pgNoCategory'),
      }))
    : []
  const marks = new Map(linked.map((p) => [p, t('pgMarkReferentiel')]))
  const color = objectColor(schema, current.properties)
  return (
    <section className="stack pg-inspector-panel" aria-label={t('pgSheet', { name: current.name || detail.key })}>
      <div className="pg-head">
        <h3 className="pg-head-title">
          {color ? <span className="pg-object-color" style={{ background: color }} /> : null}
          {current.name || detail.key}
          <span className="pg-head-key">{detail.key}</span>
        </h3>
        <p className="pg-head-doc">{detail.type_title || detail.type}</p>
        <OpenSplitLink to={cartoObjectPath(detail.ref)} label={t('pgOpenSheet')} />
      </div>
      {lockNote ? (
        <p className="info-note" role="status">
          {lockNote}
        </p>
      ) : null}
      {refusal ? (
        <p className="notice" role="alert">
          {t('pgInspObjectRefused')}
        </p>
      ) : null}
      <PropertySheet
        schema={identitySchema}
        uischema={sheetUiSchema([{ label: t('pgInspSection_identity'), names: identityNames }])}
        data={identityOf(current)}
        saved={identityOf(saved)}
        readOnly={readOnly}
        problems={messages((f) => (f === 'nom' ? 'nom' : null))}
        locked={['cle', 'type', 'source', 'cible']}
        variant="inspector"
        foldable
        label={t('pgInspIdentityOf', { name: detail.key })}
        onErrors={setIdentityErrors}
        onChange={(next) =>
          change({
            ...current,
            name: typeof next.nom === 'string' ? next.nom : '',
            documentation: typeof next.documentation === 'string' ? next.documentation : '',
          })
        }
      />
      {schema && propertyNames.length > 0 ? (
        <DisplayIcons icons={detail.icones}>
        <PropertySheet
          schema={schema}
          uischema={sheetUiSchema(sections)}
          data={current.properties}
          saved={saved.properties}
          readOnly={readOnly}
          problems={messages((f) => {
            const path = f.split('/').join(' › ')
            return propertyNames.includes(f.split('/')[0]) ? path : null
          })}
          locked={locked}
          marks={marks}
          variant="inspector"
          foldable
          label={t('pgSheetOf', { name: detail.key })}
          onErrors={setPropertyErrors}
          onChange={(next) => change({ ...current, properties: next })}
          settings={detail.proprietes}
          base={{ cle: detail.key, nom: current.name, documentation: current.documentation }}
        />
        </DisplayIcons>
      ) : null}
    </section>
  )
}
