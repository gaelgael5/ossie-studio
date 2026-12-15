import { useMemo, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api, sessionCapabilities } from '../apiClient'
import type { DefinitionModel } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { NoBranchNote } from '../components/NoBranchNote'
import { useSession } from '../hooks'
import { useWorkspace } from '../workspace'
import SchemaEditor from '../referentiels/SchemaEditor'
import { ModelInspector } from '../referentiels/ModelInspector'
import { fromVisual, modelText, parseModel } from '../referentiels/modelRules'
import type { RefModel } from '../referentiels/modelRules'
import { technicalNames } from '../cartographie/propertySettings'
import { followProperties } from '../cartographie/PropertyCategories'
import type { PropertySettings } from '../propertyGrid/valueKinds'
import { DEFINITIONS_QUERY } from './paths'
import { DEFINITION_MODEL_QUERY, useDefinitionModel } from './DefinitionAddedProperties'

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
  const canWrite = sessionCapabilities(useSession().data).includes('cartographie:write')
  const detail = useDefinitionModel(spaceId, branchId)
  return (
    <div className="stack">
      <ErrorList messages={detail.error ? errorMessages(t, detail.error) : []} />
      {detail.isPending ? <p className="muted">{t('loading')}</p> : null}
      {detail.data ? (
        // Relu après un enregistrement : le texte en mémoire repart du fichier.
        <ModelEditor key={detail.data.yaml + JSON.stringify(detail.data.proprietes)} spaceId={spaceId} branchId={branchId} detail={detail.data} readOnly={!canWrite} />
      ) : null}
    </div>
  )
}

/** Ce qui empêche d'enregistrer, vu avant l'envoi (le serveur refuse de même). */
type Block = { kind: 'reserved'; property: string } | { kind: 'drop'; property: string; count: number }

function blockOf(model: RefModel, detail: DefinitionModel): Block | null {
  const names = Object.keys(model.properties ?? {})
  const reserved = names.find((n) => detail.fixed.includes(n))
  if (reserved) return { kind: 'reserved', property: reserved }
  // Retirer une propriété renseignée est refusé (critère du ticket) ; le dire avant
  // l'envoi. Un renommage garde ses valeurs : son nouveau nom est dans le modèle, mais
  // pas l'ancien — le serveur, qui reconnaît le renommage, a le dernier mot.
  const dropped = Object.entries(detail.usage).find(([name, count]) => count > 0 && !names.includes(name))
  if (dropped && Object.keys(model.properties ?? {}).length !== Object.keys(detail.usage).length) {
    return { kind: 'drop', property: dropped[0], count: dropped[1] }
  }
  return null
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
  const [text, setText] = useState(detail.yaml)
  const parsed = useMemo(() => parseModel(text), [text])
  const [settings, setSettings] = useState<Record<string, PropertySettings>>(detail.proprietes as Record<string, PropertySettings>)
  const [picked, setPicked] = useState<string | null>(null)
  const [pickedPath, setPickedPath] = useState<string[] | null>(null)
  const [inspectorInvalid, setInspectorInvalid] = useState(false)
  const settingsDirty = JSON.stringify(settings) !== JSON.stringify(detail.proprietes)
  const dirty = (parsed.ok ? JSON.stringify(parsed.model) !== JSON.stringify(saved) : text !== detail.yaml) || settingsDirty
  const model = parsed.ok ? parsed.model : saved
  const block = parsed.ok ? blockOf(parsed.model, detail) : null
  const save = useMutation({
    mutationFn: (next: RefModel) => api.saveDefinitionModel(spaceId, branchId, next, settingsDirty ? settings : undefined),
    // Les fiches et la liste lisent le modèle (propriétés renommées : leurs valeurs suivent).
    onSuccess: () =>
      Promise.all(
        [DEFINITION_MODEL_QUERY, 'definition', DEFINITIONS_QUERY, 'draft', 'draftChanges'].map((k) =>
          queryClient.invalidateQueries({ queryKey: [k] }),
        ),
      ),
  })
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
    setText(detail.yaml)
    setSettings(detail.proprietes as Record<string, PropertySettings>)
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
      {block ? (
        <p className="empty-note text-danger" role="alert">
          {block.kind === 'reserved'
            ? t('definitionsModelReserved', { property: block.property })
            : t('definitionsModelDropBlocked', { property: block.property, count: block.count })}
        </p>
      ) : null}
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
            savedSettings={detail.proprietes as Record<string, PropertySettings>}
            onSettings={readOnly ? undefined : setSettings}
            path={pickedPath}
          />
        }
      />
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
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
            disabled={!dirty || !parsed.ok || block !== null || inspectorInvalid}
            onClick={() => parsed.ok && save.mutate(parsed.model)}
          >
            {t('refSave')}
          </BusyButton>
        </div>
      ) : null}
    </div>
  )
}
