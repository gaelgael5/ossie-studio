import { useRef, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { DefinitionModel } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { NoBranchNote } from '../components/NoBranchNote'
import { useWorkspace } from '../workspace'
import SchemaEditor from '../referentiels/SchemaEditor'
import { ModelInspector } from '../referentiels/ModelInspector'
import { fromVisual, modelText } from '../referentiels/modelRules'
import type { RefModel } from '../referentiels/modelRules'
import { technicalNames } from '../cartographie/propertySettings'
import { followProperties } from '../cartographie/PropertyCategories'
import type { PropertySettings } from '../propertyGrid/valueKinds'
import { DEFINITIONS_QUERY } from './paths'
import { DEFINITION_MODEL_QUERY, useDefinitionModel } from './DefinitionAddedProperties'
import { useSpaceCapabilities } from '../spaceCapabilities'
import { useModelEdits } from '../referentiels/modelEdits'
import { EditsChangedElsewhere } from '../components/EditsChangedElsewhere'

// Section « Définitions » de la page Réglages (ticket 9e8b6b9c, Gael, 15/12/2026 : « On
// veut le même système d'ajout de propriété que l'on a déjà dans Référentiels et dans les
// types de la cartographie »). Le même éditeur (`SchemaEditor` : éditeur visuel, YAML,
// Inspecteur) que l'onglet Modèle d'un référentiel ; les champs fixes d'une définition au-
// dessus, en lecture seule, comme les propriétés de base d'un type de la cartographie.
// Écrit dans le brouillon de la personne. Modifier demande `cartographie:write` (décision
// de Gael) : sans lui, tout est en lecture seule.

export function DefinitionModelSection() {
  const { t } = useTranslation()
  const ws = useWorkspace()
  if (!ws.spaceId || !ws.branchId) {
    return ws.spaceId ? <NoBranchNote spaceId={ws.spaceId} /> : <div className="empty-note">{t('noSpaceYet')}</div>
  }
  return <ModelScreen spaceId={ws.spaceId} branchId={ws.branchId} />
}

function ModelScreen({ spaceId, branchId }: { spaceId: string; branchId: string }) {
  const { t } = useTranslation()
  const canWrite = useSpaceCapabilities(spaceId).can('cartographie:write')
  const detail = useDefinitionModel(spaceId, branchId)
  return (
    <div className="stack">
      <ErrorList messages={detail.error ? errorMessages(t, detail.error) : []} />
      {detail.isPending ? <p className="muted">{t('loading')}</p> : null}
      {detail.data ? (
        // Une relecture ne remonte pas l'éditeur (ticket 05af6fbd) : la saisie en cours est
        // gardée par-dessus la lecture (`useModelEdits`). Seul un autre espace ou une autre
        // branche en ouvre un neuf.
        <ModelEditor key={`${spaceId}:${branchId}`} spaceId={spaceId} branchId={branchId} detail={detail.data} readOnly={!canWrite} />
      ) : null}
    </div>
  )
}

/** Le nom égal à un champ fixe, qui empêche d'enregistrer (le serveur refuse de même). */
function reservedOf(model: RefModel, detail: DefinitionModel): string | null {
  return Object.keys(model.properties ?? {}).find((n) => detail.fixed.includes(n)) ?? null
}

/** Les propriétés retirées que des définitions renseignent (ticket 193337c5) : elles ne
 *  bloquent plus l'enregistrement, une confirmation nomme les définitions concernées. Un
 *  renommage n'en est pas un (ses valeurs suivent) : même règle de position que les
 *  réglages, `followProperties` ; le serveur, qui reconnaît le renommage, a le dernier mot. */
function removedInUse(model: RefModel, saved: RefModel, detail: DefinitionModel): { property: string; terms: string[] }[] {
  const before = Object.keys(saved.properties ?? {})
  const after = Object.keys(model.properties ?? {})
  const identity = Object.fromEntries(before.map((n) => [n, n]))
  const kept = new Set(Object.values(followProperties({ categories: [], properties: identity }, before, after).properties))
  return Object.entries(detail.usage)
    .filter(([property, count]) => count > 0 && !kept.has(property))
    .map(([property]) => ({ property, terms: detail.usage_terms?.[property] ?? [] }))
}

function ModelEditor({
  spaceId,
  branchId,
  detail,
  readOnly,
}: {
  spaceId: string
  branchId: string
  detail: DefinitionModel
  readOnly: boolean
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const saved = detail.document as RefModel
  const savedSettings = detail.proprietes as Record<string, PropertySettings>
  const edits = useModelEdits(detail.yaml, saved, savedSettings)
  const { form, text, parsed, settings, settingsDirty, dirty } = edits
  const setText = (next: string) => form.set('text', next)
  const setSettings = (next: Record<string, PropertySettings>) => form.set('settings', next)
  const [picked, setPicked] = useState<string | null>(null)
  const [pickedPath, setPickedPath] = useState<string[] | null>(null)
  const [inspectorInvalid, setInspectorInvalid] = useState(false)
  const model = parsed.ok ? parsed.model : saved
  const reserved = parsed.ok ? reservedOf(parsed.model, detail) : null
  // Ticket 193337c5 (Gael, 15/12/2026 : « oui » au geste des types de la cartographie, bug
  // dbbb3d31) : une propriété retirée encore renseignée demande une confirmation sur place ;
  // confirmée, ses valeurs partent des définitions dans le même enregistrement. Une ref,
  // lue au moment de l'envoi.
  const dropping = parsed.ok ? removedInUse(parsed.model, saved, detail) : []
  const [confirmDrop, setConfirmDrop] = useState(false)
  const dropConfirmed = useRef(false)
  const save = useMutation({
    mutationFn: async (next: RefModel) => {
      // Ce qui part : une frappe faite pendant l'envoi reste après le retour (`settle`).
      const sent = form.sending()
      await api.saveDefinitionModel(spaceId, branchId, next, settingsDirty ? settings : undefined, dropConfirmed.current)
      return sent
    },
    // Les fiches et la liste lisent le modèle (propriétés renommées ou retirées : leurs valeurs suivent).
    onSuccess: async (sent) => {
      dropConfirmed.current = false
      setConfirmDrop(false)
      await Promise.all(
        [DEFINITION_MODEL_QUERY, 'definition', DEFINITIONS_QUERY, 'draft', 'draftChanges'].map((k) =>
          queryClient.invalidateQueries({ queryKey: [k] }),
        ),
      )
      form.settle(sent)
    },
    // Un refus n'emporte pas la confirmation : le modèle corrigé ensuite peut retirer
    // d'autres propriétés, que la personne n'a pas vues.
    onError: () => {
      dropConfirmed.current = false
    },
  })
  /** « Enregistrer » : d'abord la confirmation si des valeurs vont partir. */
  const requestSave = () => {
    if (!parsed.ok) return
    if (dropping.length > 0 && !dropConfirmed.current) setConfirmDrop(true)
    else save.mutate(parsed.model)
  }
  const onVisual = (schema: Record<string, unknown>) => {
    if (!parsed.ok) return
    // Même règle de noms que les types de la cartographie : un nom saisi hors règle prend
    // sa forme technique et devient le libellé.
    const next = technicalNames(fromVisual(parsed.model, schema))
    const before = Object.keys(parsed.model.properties ?? {})
    const after = Object.keys(next.properties ?? {})
    // Une propriété renommée garde ses réglages, une propriété retirée les perd.
    const followed = followProperties({ categories: [], properties: Object.fromEntries(Object.keys(settings).map((k) => [k, k])) }, before, after).properties
    setSettings(Object.fromEntries(Object.entries(followed).map(([name, old]) => [name, settings[old]!])))
    if (picked !== null && !after.includes(picked)) setPicked(null)
    setText(modelText(next))
  }
  const cancel = () => {
    dropConfirmed.current = false
    setConfirmDrop(false)
    form.discard()
    save.reset()
  }
  const fixed = (
    <div className="stack" role="group" aria-label={t('definitionsModelFixed')}>
      <h3 className="carto-detail-title">{t('definitionsModelFixed')}</h3>
      <span className="pg-chips">
        {detail.fixed.map((name) => (
          <span key={name} className="pill carto-key">
            {name}
          </span>
        ))}
      </span>
      <span className="field-hint">{t('definitionsModelFixedHint')}</span>
    </div>
  )
  return (
    <div className="stack">
      {readOnly ? (
        <p className="notice" role="note">
          {t('definitionsModelReadOnly')}
        </p>
      ) : null}
      <p className="muted mono small">
        {detail.path}
        {detail.state ? <span className="badge badge-warn">{t('cartoUnpublished')}</span> : null}
      </p>
      {detail.state ? <p className="muted small">{t('definitionsModelUnpublished')}</p> : null}
      {reserved ? (
        <p className="empty-note text-danger" role="alert">
          {t('definitionsModelReserved', { property: reserved })}
        </p>
      ) : null}
      <EditsChangedElsewhere show={edits.changedElsewhere && !save.isPending} onReload={cancel} />
      <SchemaEditor
        path={detail.path}
        text={text}
        parsed={parsed}
        readOnly={readOnly}
        onVisual={onVisual}
        onYaml={setText}
        before={fixed}
        picked={picked}
        onPick={setPicked}
        pickedPath={pickedPath}
        onPickPath={setPickedPath}
        inspector={
          <ModelInspector
            model={model}
            saved={saved}
            name={picked}
            readOnly={readOnly || !parsed.ok}
            onApply={(next) => setText(modelText(next))}
            onInvalid={setInspectorInvalid}
            settings={settings}
            savedSettings={savedSettings}
            onSettings={readOnly ? undefined : setSettings}
            path={pickedPath}
          />
        }
      />
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      {confirmDrop && dropping.length > 0 ? (
        <div className="carto-drop-confirm" role="group" aria-label={t('cartoDropTitle')}>
          <ul className="stack">
            {dropping.map((d) => (
              <li key={d.property}>{t('definitionsModelDropLine', { property: d.property, count: d.terms.length, terms: d.terms.join(', ') })}</li>
            ))}
          </ul>
          <div className="row">
            <button type="button" className="btn btn-sm" onClick={() => setConfirmDrop(false)}>
              {t('refCancel')}
            </button>
            <button
              type="button"
              className="btn btn-sm btn-danger"
              onClick={() => {
                dropConfirmed.current = true
                setConfirmDrop(false)
                requestSave()
              }}
            >
              {t('cartoDropConfirm')}
            </button>
          </div>
        </div>
      ) : null}
      {!readOnly ? (
        <div className="row">
          <button type="button" className="btn" disabled={!dirty} onClick={cancel}>
            {t('refCancel')}
          </button>
          <BusyButton
            type="button"
            className="btn btn-primary"
            busy={save.isPending}
            busyText={t('refSaveBusy')}
            disabled={!dirty || !parsed.ok || reserved !== null || inspectorInvalid}
            onClick={requestSave}
          >
            {t('refSave')}
          </BusyButton>
        </div>
      ) : null}
    </div>
  )
}
