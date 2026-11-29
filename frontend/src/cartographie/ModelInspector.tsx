import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api } from '../apiClient'
import type { CartoEnd, CartoObjectDetail } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { PropertySheet } from '../propertyGrid/PropertySheet'
import { type Schema, objectColor, sameValue } from '../propertyGrid/controls'
import { sectionsOf, sheetUiSchema } from '../propertyGrid/uischema'
import { cartoObjectPath } from './ObjectsTab'
import { linkedProperties, useLinkChoices } from './ReferentielFields'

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

/** La sélection signalée par le composant (événement `selection`). */
export interface DiagramSelection {
  cle?: string
  kind?: string | null
}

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
}) {
  const { t } = useTranslation()
  const object = selection?.cle && (selection.kind === 'node' || selection.kind === 'connection')
  if (!object) return <ModelSummary model={model} />
  if (!objectRef) return <p className="empty-note">{t('pgInspNewRelation', { key: selection.cle })}</p>
  return (
    <ObjectInspector
      key={objectRef}
      spaceId={spaceId}
      branchId={branchId}
      objectRef={objectRef}
      edit={edits.get(objectRef)}
      readOnly={readOnly}
      refusal={refusal?.key === objectRef ? refusal : null}
      onEdit={(edit) => onEdit(objectRef, edit)}
      onInvalid={(invalid) => onInvalid(objectRef, invalid)}
    />
  )
}

function ModelSummary({ model }: { model: { name: string; elements: number; relationships: number } }) {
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
  return (
    <ObjectSheets
      detail={detail.data}
      linked={[...linkedProperties(choices)]}
      edit={edit}
      readOnly={readOnly}
      refusal={refusal}
      onEdit={onEdit}
      onInvalid={onInvalid}
    />
  )
}

function ObjectSheets({
  detail,
  linked,
  edit,
  readOnly,
  refusal,
  onEdit,
  onInvalid,
}: {
  detail: CartoObjectDetail
  linked: string[]
  edit: ObjectEdit | undefined
  readOnly: boolean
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
  useEffect(() => report.current(invalid), [invalid])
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
        <Link to={cartoObjectPath(detail.ref)} className="link-strong small">
          {t('pgOpenSheet')}
        </Link>
      </div>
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
          locked={linked}
          marks={marks}
          variant="inspector"
          foldable
          label={t('pgSheetOf', { name: detail.key })}
          onErrors={setPropertyErrors}
          onChange={(next) => change({ ...current, properties: next })}
        />
      ) : null}
    </section>
  )
}
