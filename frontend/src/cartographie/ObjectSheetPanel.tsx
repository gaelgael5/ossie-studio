import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { CartoCategories, CartoObjectDetail } from '../apiClient'
import { ApiRequestError, errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import type { FieldProblems } from '../referentiels/ValuePanel'
import { useUnsaved } from '../referentiels/unsaved'
import { objectColor, sameValue } from '../propertyGrid/controls'
import { FoldedProperties, missingRequired } from './FoldedProperties'
import type { Props } from './FoldedProperties'
import { cartoObjectPath } from './ObjectsTab'
import { linkedProperties, useLinkChoices } from './ReferentielFields'
import { constrainedSchema } from './ModelInspector'
import { displaySettingsOf } from '../propertyGrid/display'
import type { CartoLinkChoices } from '../apiClient'
import type { PropertySettings } from '../propertyGrid/valueKinds'
import type { Schema } from '../propertyGrid/controls'
import { OpenSplitLink } from '../components/OpenSplitLink'
import { EditsChangedElsewhere } from '../components/EditsChangedElsewhere'
import { sameFormValue, useFormEdits } from '../formEdits'

// Onglet « Résumé » d'un type (epic « Property grid », ticket 83c2cf15) : le panneau de
// droite est la fiche de l'objet sélectionné, en lecture d'abord, groupée par catégories ;
// un clic sur une valeur l'édite sur place (même présentation que la fiche de l'objet).
// Le fichier YAML de l'objet reste à un clic (« YAML »). Les propriétés liées à un
// référentiel se choisissent sur la fiche de l'objet : ici, en lecture seule.

const FIELD_CODES: Record<string, string> = {
  property_required: 'value_required',
  property_unknown: 'value_unknown_property',
  property_invalid: 'other',
}

export function ObjectSheetPanel({
  spaceId,
  branchId,
  objectRef,
  typeSlug,
  categories,
  writable,
}: {
  spaceId: string
  branchId: string
  objectRef: string
  typeSlug: string
  categories: CartoCategories | null
  writable: boolean
}) {
  const { t } = useTranslation()
  const detail = useQuery({
    queryKey: ['carto-object', spaceId, branchId, objectRef],
    queryFn: () => api.getCartoObject(spaceId, branchId, objectRef),
  })
  if (detail.isPending) return <p className="muted">{t('loading')}</p>
  if (detail.error) return <ErrorList messages={errorMessages(t, detail.error)} />
  return (
    // Une relecture ne remonte pas la fiche (ticket 05af6fbd, suite de C10) : les propriétés
    // modifiées sont gardées par-dessus la lecture (`useFormEdits`) ; seul un autre objet en
    // ouvre une neuve.
    <ObjectSheet
      key={`${spaceId}:${branchId}:${objectRef}`}
      spaceId={spaceId}
      branchId={branchId}
      detail={detail.data}
      typeSlug={typeSlug}
      categories={categories}
      writable={writable}
    />
  )
}

function ObjectSheet({
  spaceId,
  branchId,
  detail,
  typeSlug,
  categories,
  writable,
}: {
  spaceId: string
  branchId: string
  detail: CartoObjectDetail
  typeSlug: string
  categories: CartoCategories | null
  writable: boolean
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const saved = useMemo(() => detail.properties ?? {}, [detail.properties])
  // Chaque propriété est un champ : celle que la personne n'a pas modifiée suit la relecture.
  const form = useFormEdits<Props>(saved)
  const properties = form.values
  /** La fiche rend toutes ses valeurs à chaque frappe : seules celles qui changent sont posées. */
  const setProperties = (next: Props) => {
    for (const p of new Set([...Object.keys(next), ...Object.keys(properties)])) {
      if (!sameFormValue(next[p], properties[p])) form.set(p, next[p])
    }
  }
  const [opened, setOpened] = useState<string[]>([])
  const [yaml, setYaml] = useState(false)
  const [sheetErrors, setSheetErrors] = useState<Set<string>>(new Set())
  const choices = useLinkChoices(spaceId, branchId, typeSlug).data
  const linked = useMemo(() => [...linkedProperties(choices)], [choices])
  const marks = useMemo(() => new Map(linked.map((p) => [p, t('pgMarkReferentiel')])), [linked, t])
  const schema = detail.schema
  const shownSchema = useMemo(
    () => displayedSchema(schema, choices, detail.proprietes, detail.properties ?? {}),
    [schema, choices, detail.proprietes, detail.properties],
  )
  const changed = [...new Set([...Object.keys(properties), ...Object.keys(saved)])].filter(
    (p) => !sameValue(properties[p], saved[p]),
  ).length
  const missing = missingRequired(schema, properties)
  const save = useMutation({
    mutationFn: async () => {
      // Ce qui part : une frappe faite pendant l'envoi reste après le retour (`settle`).
      const sent = form.sending()
      const body = { name: detail.name, documentation: detail.documentation, properties: { ...saved, ...sent } }
      return { answer: await api.saveCartoObject(spaceId, branchId, detail.ref, body), sent }
    },
    onSuccess: async ({ answer, sent }) => {
      queryClient.setQueryData(['carto-object', spaceId, branchId, answer.ref], answer)
      await Promise.all(
        ['carto-objects', 'carto-object', 'carto-types', 'carto-type', 'draft', 'draftChanges'].map((k) =>
          queryClient.invalidateQueries({ queryKey: [k] }),
        ),
      )
      form.settle(sent)
    },
  })
  const serverProblems =
    save.error instanceof ApiRequestError && Array.isArray(save.error.body.error_args?.problems)
      ? (save.error.body.error_args.problems as { code: string; field: string }[])
      : []
  const problems: FieldProblems = new Map()
  for (const p of serverProblems) {
    if (p.field && FIELD_CODES[p.code]) problems.set(p.field, [FIELD_CODES[p.code]])
  }
  const errors = new Set([...sheetErrors, ...problems.keys()]).size
  const saveable = missing.length === 0 && sheetErrors.size === 0
  const reset = () => {
    form.discard()
    setOpened([])
    save.reset()
  }
  useUnsaved(`object:${detail.ref}`, { label: detail.name, dirty: writable && changed > 0, saveable }, () => save.mutateAsync(), reset)
  const color = objectColor(schema, properties)
  return (
    <section className="stack" aria-label={t('pgSheet', { name: detail.name })}>
      <div className="pg-head">
        <h3 className="pg-head-title">
          {color ? <span className="pg-object-color" style={{ background: color }} /> : null}
          {detail.name}
          <span className="pg-head-key">{detail.key}</span>
        </h3>
        {detail.documentation ? <p className="pg-head-doc pg-long">{detail.documentation}</p> : null}
      </div>
      <div className="pg-toolbar">
        <button type="button" className="btn btn-sm" aria-pressed={yaml} onClick={() => setYaml(!yaml)}>
          {yaml ? t('pgShowSheet') : t('pgShowYaml')}
        </button>
        <OpenSplitLink to={cartoObjectPath(detail.ref)} label={t('pgOpenSheet')} />
        {changed > 0 || errors > 0 ? (
          <span className={`pg-counter push-right${errors > 0 ? ' pg-counter-errors' : ''}`}>
            {[changed > 0 ? t('pgChanges', { count: changed }) : '', errors > 0 ? t('pgErrors', { count: errors }) : '']
              .filter(Boolean)
              .join(' · ')}
          </span>
        ) : null}
        {writable && changed > 0 ? (
          <>
            <button type="button" className="btn btn-sm" onClick={reset}>
              {t('refCancel')}
            </button>
            <BusyButton
              type="button"
              className="btn btn-sm btn-primary"
              busy={save.isPending}
              busyText={t('refSaveBusy')}
              disabled={!saveable}
              onClick={() => save.mutate()}
            >
              {t('refSave')}
            </BusyButton>
          </>
        ) : null}
      </div>
      <EditsChangedElsewhere
        show={writable && form.changedElsewhere.length > 0 && !save.isPending}
        onReload={reset}
        message={t('cartoObjectChangedElsewhere')}
      />
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      {yaml ? (
        <pre className="code-block carto-type-object-yaml" aria-label={t('cartoTypeObjectYaml', { key: detail.key })}>
          {detail.yaml ?? ''}
        </pre>
      ) : schema ? (
        <FoldedProperties
          schema={shownSchema ?? schema}
          values={properties}
          saved={saved}
          opened={opened}
          readOnly={!writable}
          problems={problems}
          categories={detail.categories ?? categories}
          settings={detail.proprietes}
          base={{ cle: detail.key, nom: detail.name, documentation: detail.documentation }}
          conditions={detail.conditions ?? null}
          history={{ spaceId, branchId, ref: detail.ref }}
          icons={detail.icones}
          locked={linked}
          marks={marks}
          label={t('pgSheetOf', { name: detail.name })}
          onErrors={setSheetErrors}
          onChange={setProperties}
          onOpen={(p) => setOpened((list) => [...list, p])}
        />
      ) : (
        <p className="muted">{t('cartoNoProperties')}</p>
      )}
    </section>
  )
}

/** Ticket dac3b05f : l'affichage réglé d'une propriété liée à un référentiel à clé simple
 *  (icône, badge) s'applique dans ce panneau comme sur la fiche de l'objet et dans
 *  l'Inspecteur d'un modèle. Même source que l'Inspecteur : la propriété devient
 *  l'énumération de ses valeurs admises, avec leur label (`constrainedSchema`), et le
 *  registre des rendus applique l'affichage réglé. Seules les propriétés dont l'affichage
 *  est réglé : les autres s'affichent comme avant. Elles restent verrouillées ici (elles se
 *  choisissent sur la fiche) ; la valeur de l'objet reste admise telle quelle. */
export function displayedSchema(
  schema: Schema | null | undefined,
  choices: CartoLinkChoices | undefined,
  settings: Record<string, PropertySettings> | undefined,
  values: Props,
): Schema | null {
  const links = (choices?.links ?? []).filter(
    (l) => l.properties.length === 1 && displaySettingsOf(settings?.[l.properties[0]]) !== null,
  )
  if (!schema || !choices || links.length === 0) return schema ?? null
  return constrainedSchema(schema, { ...choices, links }, { keep: values, plain: true }).schema
}
