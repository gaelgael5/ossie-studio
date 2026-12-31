import { useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { Link, useLocation, useNavigate, useParams } from 'react-router'
import { api, referentielImports } from '../apiClient'
import type { ReferentielDetail, ReferentielModelPreview, ReferentielProblem } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'
import { NoBranchNote } from '../components/NoBranchNote'
import { NoSpaceNote } from '../components/NoSpaceNote'
import { useWorkspace } from '../workspace'
import { useOpenedDocument } from '../search/recents'
import { asciiLower } from '../slug'
import { UnsavedProvider, useDirty, useSaveDirty, useSaveShortcut, useSwitchGuard, useUnsaved } from '../referentiels/unsaved'
import SchemaEditor from '../referentiels/SchemaEditor'
import { ModelInspector } from '../referentiels/ModelInspector'
import { LabelBar } from '../referentiels/LabelBar'
import { DisplayIcons } from '../propertyGrid/display'
import type { DisplaySource } from '../propertyGrid/DisplaySettingsDialog'
import type { ConditionTargets } from '../propertyGrid/ConditionField'
import { keyLabel } from '../referentiels/valueRules'
import { ValuesTab } from '../referentiels/ValuesTab'
import { ImportsTab } from '../imports/ImportsTab'
import {
  type KeyViolation,
  type RefModel,
  fromVisual,
  modelKey,
  modelViolation,
  modelTags,
  modelText,
  parseModel,
  simpleProperties,
  tagProblem,
  withKey,
  withInternal,
  withLabel,
  withTags,
  modelInternal,
} from '../referentiels/modelRules'
import { IconButton, IconLink } from '../components/IconButton'
import { WikiHelp } from '../components/WikiHelp'
import { useSpaceCapabilities } from '../spaceCapabilities'
import { ReferencingColumnsSection } from '../contrats/ReferencingColumns'
import { useModelEdits } from '../referentiels/modelEdits'
import { EditsChangedElsewhere } from '../components/EditsChangedElsewhere'
import type { PropertySettings } from '../propertyGrid/valueKinds'

// Référentiels (epic dc0bba30, ticket 829a86a7). Gael : « La partie modélisation
// doit pouvoir gérer un objet JSON avec plusieurs propriétés » ; l'éditeur du modèle
// associe JSONJoy et Monaco ; le menu vient juste après « Espaces ».

// Ticket aa65d9aa (Gael, 25/11) : un clic sur un référentiel ouvre ses VALEURS,
// le travail courant ; le crayon de la ligne ouvre son PARAMÉTRAGE (modèle,
// imports, historique), que l'on touche rarement. Chaque vue a son adresse
// (`/referentiels/<nom>` et `…/parametrage`) : un rechargement ou un lien
// partagé retombe au même endroit, et la garde de navigation des modifications
// non enregistrées (useBlocker) couvre le passage de l'une à l'autre.
type Tab = 'model' | 'imports' | 'history'
const TABS: Tab[] = ['model', 'imports', 'history']
const SETTINGS_SUFFIX = '/parametrage'

function refPath(name: string, settings = false): string {
  return `/referentiels/${encodeURIComponent(name)}${settings ? SETTINGS_SUFFIX : ''}`
}

function useBranch(): { spaceId: string; branchId: string } | null {
  const ws = useWorkspace()
  return ws.spaceId && ws.branchId ? { spaceId: ws.spaceId, branchId: ws.branchId } : null
}

export function ReferentielsPage() {
  const ws = useWorkspace()
  const branch = useBranch()
  if (!branch) {
    return (
      <main>
        {ws.spaceId ? <NoBranchNote spaceId={ws.spaceId} /> : <NoSpaceNote />}
      </main>
    )
  }
  return <ReferentielsScreen {...branch} />
}

function ReferentielsScreen({ spaceId, branchId }: { spaceId: string; branchId: string }) {
  const { t } = useTranslation()
  const { name = '' } = useParams()
  const settings = useLocation().pathname.endsWith(SETTINGS_SUFFIX)
  const [filter, setFilter] = useState('')
  // Filtre par tag (ticket 43478978) : « entreprise », « contrainte »…
  const [tag, setTag] = useState('')
  // Les capacités de CET espace, pas l'union de tous (ticket 86c29891).
  const space = useSpaceCapabilities(spaceId)
  const canWrite = space.can('referentiels:write')
  // Un référentiel interne ne se modifie qu'avec ce droit en plus (ticket 46a4c5cb).
  const canInternal = space.can('referentiels:internal_write')
  const [creating, setCreating] = useState(false)
  // Emplacement de la liste des imports, sous la liste des référentiels (ticket 645e7995).
  const [importsHost, setImportsHost] = useState<HTMLDivElement | null>(null)
  const list = useQuery({
    queryKey: ['referentiels', spaceId, branchId],
    queryFn: () => api.listReferentiels(spaceId, branchId),
  })
  const all = list.data?.referentiels ?? []
  const readonly = list.data?.readonly ?? false
  // Filtre sur le libellé et le nom technique, sans casse ni accents :
  // « pays » trouve « Pays de livraison ».
  const needle = asciiLower(filter.trim())
  const tags = [...new Set(all.flatMap((r) => r.tags ?? []))].sort((a, b) => a.localeCompare(b))
  const items = all.filter(
    (r) =>
      (!needle || asciiLower(`${r.title ?? ''} ${r.name}`).includes(needle)) &&
      (!tag || (r.tags ?? []).includes(tag)),
  )
  const editable = canWrite && !readonly
  return (
    <UnsavedProvider>
    <main className="ref-layout">
      <div className="stack ref-side">
        <aside className="panel ref-list" aria-label={t('refTitle')}>
          <div className="row ref-list-head">
            <h1 className="page-title">{t('refTitle')}</h1>
            {/* Ticket 2557e78c : l'aide suit la page — la liste seule tant qu'aucun
                référentiel n'est ouvert ; la fiche ouverte a la sienne dans son en-tête. */}
            {!name ? <WikiHelp topic="referentiels" className="btn btn-sm" /> : null}
          </div>
          {editable ? (
            <button type="button" className="btn btn-primary" onClick={() => setCreating(true)}>
              {t('refNew')}
            </button>
          ) : null}
          <ErrorList messages={list.error ? errorMessages(t, list.error) : []} />
          {list.isLoading ? <p className="muted">{t('loading')}</p> : null}
          {all.length > 0 ? (
            <input
              type="search"
              className="input ref-filter"
              aria-label={t('refFilter')}
              placeholder={t('refFilter')}
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            />
          ) : null}
          {tags.length > 0 ? (
            <select className="input ref-filter" aria-label={t('refTagFilter')} value={tag} onChange={(e) => setTag(e.target.value)}>
              <option value="">{t('refTagFilterAll')}</option>
              {tags.map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </select>
          ) : null}
          {list.data && all.length === 0 ? <p className="empty-note">{t('refEmpty')}</p> : null}
          {all.length > 0 && items.length === 0 ? <p className="empty-note">{t('refFilterNone')}</p> : null}
          <ul className="plain-list">
            {items.map((r) => (
              <li key={r.name} className={r.name === name ? 'ref-item active' : 'ref-item'}>
                <div className="ref-item-head">
                  <Link to={refPath(r.name)} className="link-strong">
                    {r.title || r.name}
                  </Link>
                  {editable ? (
                    <IconLink icon="edit" label={t('refEdit', { name: r.title || r.name })} className={`ref-edit${r.name === name && settings ? ' active' : ''}`} to={refPath(r.name, true)} />
                  ) : null}
                </div>
                <div className="muted mono small">{r.name}</div>
                {(r.tags ?? []).length > 0 ? (
                  <div className="row ref-tags" aria-label={t('refTags')}>
                    {(r.tags ?? []).map((name) => (
                      <span key={name} className="badge badge-muted">
                        {name}
                      </span>
                    ))}
                  </div>
                ) : null}
                <div className="muted small">
                  {r.error ? t(`errors.${r.error}`, { defaultValue: r.error }) : t('refValuesCount', { count: r.count ?? 0 })}
                  {r.unpublished ? <span className="badge badge-warn">{t('refUnpublished')}</span> : null}
                  {r.internal ? <span className="badge badge-muted">{t('refInternalBadge')}</span> : null}
                </div>
              </li>
            ))}
          </ul>
        </aside>
        {/* La liste des imports de l'onglet Imports vient se placer ici, sous celle des
            référentiels (ticket 645e7995) : l'import ouvert garde toute la largeur. */}
        <div ref={setImportsHost} />
      </div>
      <section className="ref-main">
        {creating ? (
          <CreateDialog spaceId={spaceId} branchId={branchId} onClose={() => setCreating(false)} />
        ) : null}
        {name ? (
          <ReferentielView
            key={name}
            spaceId={spaceId}
            branchId={branchId}
            name={name}
            canWrite={canWrite}
            canInternal={canInternal}
            settings={settings}
            importsHost={importsHost}
          />
        ) : (
          <div className="empty-note">{t('refSelect')}</div>
        )}
      </section>
    </main>
    </UnsavedProvider>
  )
}

function CreateDialog({ spaceId, branchId, onClose }: { spaceId: string; branchId: string; onClose: () => void }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  // Règle commune : libellé d'abord, slug déduit et corrigeable ; figé ensuite.
  const pair = useLabelSlug()
  const create = useMutation({
    mutationFn: () => api.createReferentiel(spaceId, branchId, { label: pair.label.trim(), slug: pair.finalSlug }),
    onSuccess: async (created) => {
      await queryClient.invalidateQueries({ queryKey: ['referentiels'] })
      await queryClient.invalidateQueries({ queryKey: ['draft'] })
      onClose()
      // Un référentiel neuf n'a encore ni modèle utile ni valeurs : on ouvre
      // son paramétrage.
      navigate(refPath(created.name, true))
    },
  })
  return (
    <div role="dialog" aria-label={t('refNew')} className="dialog-backdrop">
      <form
        className="panel dialog-panel stack"
        onSubmit={(e) => {
          e.preventDefault()
          create.mutate()
        }}
      >
        <div className="row dialog-head">
          <h2>{t('refNew')}</h2>
          <IconButton icon="close" label={t('close')} onClick={onClose} />
        </div>
        <ErrorList messages={create.error ? errorMessages(t, create.error) : []} />
        <div className="form-grid">
          <LabelSlugFields idPrefix="new-ref" state={pair} labelText={t('fieldLabel')} slugText={t('fieldSlug')} />
        </div>
        <p className="field-hint">{t('refSlugFixed')}</p>
        <div className="row modal-foot">
          <button type="button" className="btn" onClick={onClose}>
            {t('cancelEdit')}
          </button>
          <BusyButton
            type="submit"
            className="btn btn-primary"
            busy={create.isPending}
            busyText={t('refCreateBusy')}
            disabled={!pair.label.trim() || !pair.finalSlug}
          >
            {t('refCreate')}
          </BusyButton>
        </div>
      </form>
    </div>
  )
}

function ReferentielView({
  spaceId,
  branchId,
  name,
  canWrite,
  canInternal,
  settings,
  importsHost = null,
}: {
  spaceId: string
  branchId: string
  name: string
  canWrite: boolean
  canInternal: boolean
  settings: boolean
  /** Où poser la liste des imports (colonne de gauche de l'écran). */
  importsHost?: HTMLElement | null
}) {
  const { t } = useTranslation()
  // « Voir dans le référentiel » depuis une fiche de cartographie : `?valeur=FR`.
  const valueQuery = new URLSearchParams(useLocation().search).get('valeur') ?? ''
  const [tab, setTab] = useState<Tab>('model')
  // Les onglets modifiables restent montés une fois ouverts : leurs
  // modifications non enregistrées survivent à un changement d'onglet (bug
  // 5a6b0213).
  const [opened, setOpened] = useState<Set<Tab>>(() => new Set(['model']))
  // Cmd+S / Ctrl+S : enregistre la vue affichée (valeurs, ou l'onglet du paramétrage).
  const prefixOf: Record<Tab, string> = { model: 'model', imports: 'import:', history: '' }
  const current = useRef('')
  current.current = settings ? prefixOf[tab] : 'values'
  useSaveShortcut(() => current.current)
  // Onglet Imports : « Annuler » / « Enregistrer » dans l'en-tête pour le template
  // et les réglages de l'import ouvert (ticket 91ce0a65, plus de bouton
  // « Enregistrer le template » dans le sous-onglet).
  const importsSave = useSaveDirty(['import'])
  const dirtyTab = {
    model: useDirty('model').length > 0,
    // `import` et non `import:` : les correspondances (`import-mapping:`) comptent aussi.
    imports: useDirty('import').length > 0,
    history: false,
  }
  // Imports lit le modèle enregistré : y aller avec un modèle modifié le demande
  // (bug 9cf80cdb). Les autres passages ne dépendent pas du non-enregistré.
  const { guard: guardSwitch, dialog: switchDialog } = useSwitchGuard()
  const [valueErrors, setValueErrors] = useState(0)
  // Référentiel supprimé : sa fiche n'est plus relue, même si l'écran se redessine avant
  // que la navigation vers la liste (une transition React) n'ait abouti.
  const [deleted, setDeleted] = useState(false)
  const detail = useQuery({
    queryKey: ['referentiel', spaceId, branchId, name],
    queryFn: () => api.getReferentiel(spaceId, branchId, name),
    enabled: !deleted,
  })
  const data = detail.data
  useOpenedDocument(
    spaceId,
    data ? { documentType: 'referentiel_modele', name: data.title || name, url: refPath(name) } : null,
  )
  // Interne sans le droit de le modifier : consultable seulement (ticket 46a4c5cb).
  const readOnly = !data || data.readonly || !canWrite || (Boolean(data.internal) && !canInternal)
  return (
    <div className="stack">
      <div>
        <div className="breadcrumb">
          {t('refTitle')} › {settings ? <Link to={refPath(name)}>{name}</Link> : name}
          {settings ? ` › ${t('refSettings')}` : null}
        </div>
        <div className="row ref-view-head">
          <h2 className="page-title">{data?.title ?? name}</h2>
          <WikiHelp topic="referentiel" className="btn btn-sm" />
          {settings ? (
            <Link to={refPath(name)} className="btn btn-sm">
              {t('refBackToValues')}
            </Link>
          ) : canWrite && data && !data.readonly ? (
            <Link to={refPath(name, true)} className="btn btn-sm">
              {t('refSettingsOpen')}
            </Link>
          ) : null}
          {/* Ticket e2518639 : la suppression vit dans le paramétrage, comme le
              modèle — un geste rare, loin de la saisie des valeurs. */}
          {settings && !readOnly ? (
            <DeleteReferentiel spaceId={spaceId} branchId={branchId} name={name} title={data?.title ?? name} onDeleted={() => setDeleted(true)} />
          ) : null}
          {settings && tab === 'imports' && !readOnly ? (
            <div className="page-actions ref-head-actions">
              <button type="button" className="btn" disabled={!importsSave.dirty} onClick={importsSave.discard}>
                {t('refCancel')}
              </button>
              <BusyButton
                type="button"
                className="btn btn-primary"
                busy={importsSave.busy}
                busyText={t('refSaveBusy')}
                disabled={!importsSave.dirty || !importsSave.saveable}
                onClick={() => void importsSave.save()}
              >
                {t('refSave')}
              </BusyButton>
            </div>
          ) : null}
          {!settings && valueErrors > 0 ? (
            <span className="badge badge-danger">{t('refValuesErrors', { count: valueErrors })}</span>
          ) : null}
        </div>
        {data ? (
          <p className="muted mono small">
            {t('refModelPath', { path: data.model_path })}
            {data.unpublished ? <span className="badge badge-warn">{t('refUnpublished')}</span> : null}
            {data.readonly ? <span className="badge badge-muted">{t('refReadonly')}</span> : null}
            {data.internal ? <span className="badge badge-muted">{t('refInternalBadge')}</span> : null}
          </p>
        ) : null}
      </div>
      {settings ? (
        <div className="tabs" role="tablist">
          {TABS.map((key) => (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={tab === key}
              className={`tab${tab === key ? ' active' : ''}`}
              onClick={() => {
                const go = () => {
                  setTab(key)
                  setOpened((prev) => new Set(prev).add(key))
                }
                if (key === 'imports' && tab !== 'imports') guardSwitch(['model'], go)
                else go()
              }}
            >
              {t(`refTab_${key}`)}
              {dirtyTab[key] ? (
                <span className="tab-dirty" title={t('unsavedTabHint')} aria-label={t('unsavedTabHint')}>
                  {'●'}
                </span>
              ) : null}
            </button>
          ))}
        </div>
      ) : null}
      {switchDialog}
      <ErrorList messages={detail.error ? errorMessages(t, detail.error) : []} />
      {detail.isLoading ? <p className="muted">{t('loading')}</p> : null}
      {data && !settings ? (
        // Les icônes des affichages par valeur (ticket 1341837e), pour la table et le panneau.
        <DisplayIcons icons={data.icones}>
          <ValuesTab
            spaceId={spaceId}
            branchId={branchId}
            name={name}
            model={data.model as RefModel}
            readOnly={readOnly}
            onErrorCount={setValueErrors}
            initialQuery={valueQuery}
            settings={data.proprietes}
          />
        </DisplayIcons>
      ) : null}
      {/* Sous les valeurs, les colonnes de contrats qui référencent le référentiel entier
          (ticket 682eb892) ; absente sans colonne. Pas dans le paramétrage : on y règle le
          référentiel, on ne le consulte pas. */}
      {data && !settings ? <ReferencingColumnsSection spaceId={spaceId} branchId={branchId} kind="referentiel" targetRef={name} /> : null}
      {data && settings && opened.has('model') ? (
        <div hidden={tab !== 'model'}>
          {/* Une relecture ne remonte pas l'onglet (ticket 05af6fbd) : la saisie en cours est
              gardée par-dessus la lecture (`useModelEdits`). */}
          <ModelTab
            key={`${spaceId}:${branchId}:${name}`}
            spaceId={spaceId}
            branchId={branchId}
            detail={data}
            readOnly={readOnly}
            canInternal={canInternal}
          />
        </div>
      ) : null}
      {data && settings && opened.has('imports') ? (
        <div hidden={tab !== 'imports'}>
          <ImportsTab
            spaceId={spaceId}
            branchId={branchId}
            name={name}
            imports={referentielImports(spaceId, branchId, name)}
            readOnly={readOnly}
            listHost={tab === 'imports' ? importsHost : null}
          />
        </div>
      ) : null}
      {settings && tab === 'history' ? <HistoryTab spaceId={spaceId} branchId={branchId} name={name} /> : null}
    </div>
  )
}

/** « Supprimer le référentiel » avec confirmation sur place (ticket e2518639). Le
 *  serveur refuse tant qu'un type de la cartographie y lie une propriété ; le refus
 *  s'affiche sous le bouton. */
function DeleteReferentiel({
  spaceId,
  branchId,
  name,
  title,
  onDeleted,
}: {
  spaceId: string
  branchId: string
  name: string
  title: string
  onDeleted: () => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [confirming, setConfirming] = useState(false)
  const remove = useMutation({
    mutationFn: () => api.deleteReferentiel(spaceId, branchId, name),
    onSuccess: async () => {
      onDeleted()
      queryClient.removeQueries({ queryKey: ['referentiel', spaceId, branchId, name] })
      navigate('/referentiels')
      await Promise.all(
        ['referentiels', 'carto-constraint-targets', 'draft', 'draftChanges'].map((k) => queryClient.invalidateQueries({ queryKey: [k] })),
      )
    },
  })
  return (
    <div className="stack ref-delete">
      {confirming ? (
        <div className="row">
          <span className="small">{t('refDeleteConfirm', { name: title })}</span>
          <BusyButton type="button" className="btn btn-danger" busy={remove.isPending} busyText={t('refDeleteBusy')} onClick={() => remove.mutate()}>
            {t('refDeleteYes')}
          </BusyButton>
          <button
            type="button"
            className="btn"
            onClick={() => {
              setConfirming(false)
              remove.reset()
            }}
          >
            {t('cancelEdit')}
          </button>
        </div>
      ) : (
        <button type="button" className="btn btn-sm" onClick={() => setConfirming(true)}>
          {t('refDelete')}
        </button>
      )}
      <ErrorList messages={remove.error ? errorMessages(t, remove.error) : []} />
    </div>
  )
}

function KeyBar({
  model,
  readOnly,
  onKey,
}: {
  model: RefModel
  readOnly: boolean
  onKey: (key: string[]) => void
}) {
  const { t } = useTranslation()
  const key = modelKey(model)
  const [editing, setEditing] = useState(false)
  const [selection, setSelection] = useState<string[]>(key)
  const candidates = simpleProperties(model)
  const move = (index: number, delta: number) => {
    const next = [...key]
    const [item] = next.splice(index, 1)
    next.splice(index + delta, 0, item)
    onKey(next)
  }
  return (
    <section className="panel ref-key-bar" aria-label={t('refKey')}>
      <div className="row">
        <strong>{t('refKey')}</strong>
        {key.length === 0 ? <span className="muted">{t('refKeyNone')}</span> : null}
        {key.map((property, index) => (
          <span key={property} className="ref-key-chip">
            <span className="badge">{t('refKeyBadge')}</span> <code>{property}</code>
            {!readOnly && key.length > 1 ? (
              <>
                <IconButton icon="up" label={t('refKeyUp', { property })} disabled={index === 0} onClick={() => move(index, -1)} />
                <IconButton icon="down" label={t('refKeyDown', { property })} disabled={index === key.length - 1} onClick={() => move(index, 1)} />
              </>
            ) : null}
          </span>
        ))}
        {!readOnly ? (
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => {
              setSelection(key)
              setEditing((v) => !v)
            }}
          >
            {t('refKeyEdit')}
          </button>
        ) : null}
      </div>
      {editing ? (
        <div className="stack">
          <p className="field-hint">{t('refKeyHelp')}</p>
          {candidates.map((property) => (
            <label key={property} className="row">
              <input
                type="checkbox"
                checked={selection.includes(property)}
                onChange={(e) =>
                  setSelection((prev) =>
                    e.target.checked ? [...prev, property] : prev.filter((p) => p !== property),
                  )
                }
              />
              <code>{property}</code>
            </label>
          ))}
          <div className="row">
            <button type="button" className="btn" onClick={() => setEditing(false)}>
              {t('cancelEdit')}
            </button>
            <button
              type="button"
              className="btn btn-primary"
              disabled={selection.length === 0}
              onClick={() => {
                onKey(selection)
                setEditing(false)
              }}
            >
              {t('refKeyApply')}
            </button>
          </div>
        </div>
      ) : null}
    </section>
  )
}

// Les tags du référentiel (ticket 43478978) : libres, réglés ici comme la clé, et
// enregistrés avec le modèle (`x-tags`).
function TagsBar({ model, readOnly, onTags }: { model: RefModel; readOnly: boolean; onTags: (tags: string[]) => void }) {
  const { t } = useTranslation()
  const tags = modelTags(model)
  const [draft, setDraft] = useState('')
  const value = draft.trim()
  const problem = value ? tagProblem(tags, value) : null
  const add = () => {
    if (!value || problem) return
    onTags([...tags, value])
    setDraft('')
  }
  return (
    <section className="panel ref-key-bar" aria-label={t('refTags')}>
      <div className="row">
        <strong>{t('refTags')}</strong>
        {tags.length === 0 ? <span className="muted">{t('refTagsNone')}</span> : null}
        {tags.map((name) => (
          <span key={name} className="ref-key-chip">
            <span className="badge badge-muted">{name}</span>
            {!readOnly ? (
              <IconButton icon="close" label={t('refTagRemove', { tag: name })} onClick={() => onTags(tags.filter((x) => x !== name))} />
            ) : null}
          </span>
        ))}
        {!readOnly ? (
          <>
            <input
              className="input ref-tag-input"
              aria-label={t('refTagNew')}
              placeholder={t('refTagNew')}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault()
                  add()
                }
              }}
            />
            <button type="button" className="btn btn-sm" disabled={!value || problem !== null} onClick={add}>
              {t('refTagAdd')}
            </button>
          </>
        ) : null}
      </div>
      {problem ? <p className="field-hint text-danger">{t(`refTagProblem_${problem}`)}</p> : null}
      <p className="field-hint">{t('refTagsHelp')}</p>
    </section>
  )
}

// L'usage interne de l'application (ticket 46a4c5cb, Gael : « quand le paramètre est à
// usage interne, les droits pour le voir sont à usage restreint et pour le modifier
// encore plus »). Enregistré avec le modèle (`x-interne`) ; ne se coche ou décoche
// qu'avec le droit « Modifier les référentiels internes » (le serveur le refuse sinon).
function InternalBar({ model, readOnly, onInternal }: { model: RefModel; readOnly: boolean; onInternal: (internal: boolean) => void }) {
  const { t } = useTranslation()
  return (
    <section className="panel ref-key-bar" aria-label={t('refInternal')}>
      <label className="row">
        <input type="checkbox" checked={modelInternal(model)} disabled={readOnly} onChange={(e) => onInternal(e.target.checked)} />
        <strong>{t('refInternal')}</strong>
      </label>
      <p className="field-hint">{t('refInternalHelp')}</p>
    </section>
  )
}

const MODEL_PROBLEM_CODES = new Set([
  'model_not_object',
  'object_without_properties',
  'property_invalid',
  'property_format_unsupported',
  'property_enum_invalid',
  'property_items_missing',
  'property_type_unsupported',
  'property_ref_unsupported',
  // Faille H5 : référence externe, mot-clé hors liste, motif hors RE2, valeur d'un mot-clé
  // hors du méta-schéma.
  'property_ref_external',
  'property_keyword_unsupported',
  'property_pattern_invalid',
  'property_keyword_invalid',
  // Schéma imbriqué au-delà de la borne (défaut D15).
  'schema_too_deep',
  'required_invalid',
  'required_unknown',
  'tags_invalid',
  'tags_duplicate',
  'internal_invalid',
  'key_invalid',
  'key_property_unknown',
  'key_property_not_simple',
  'key_property_optional',
  'label_invalid',
  'label_property_unknown',
  'label_property_not_simple',
  // Contrainte d'un champ vers un référentiel (ticket f3363062).
  'constraint_invalid',
  'constraint_not_simple',
  'constraint_with_enum',
  'constraint_target_unknown',
  'constraint_target_composite',
  'constraint_type_mismatch',
])

/** Le message d'un problème du modèle (codes de `referentiels/model.py`) ; un type
 *  absent a sa propre phrase, un code inconnu se montre tel quel. */
function modelProblemText(t: TFunction, p: ReferentielProblem): string {
  if (p.code === 'property_type_unsupported' && !p.detail) return t('refModelProblem_property_type_missing')
  if (!MODEL_PROBLEM_CODES.has(p.code)) return t('refModelProblem_other', { code: p.code })
  return t(`refModelProblem_${p.code}`, { detail: p.detail })
}

function PreviewNotice({ preview }: { preview: ReferentielModelPreview }) {
  const { t } = useTranslation()
  if (preview.model_problems.length > 0) {
    // Chaque problème dit où et quoi (ticket c7407566, Gael : « on verra ce que je dois
    // faire pour corriger en lisant le message ») ; le seul nombre ne permettait pas de
    // corriger.
    return (
      <div className="empty-note" role="status">
        <p className="text-danger">{t('refPreviewModel', { count: preview.model_problems.length })}</p>
        <ul className="ref-model-problems text-danger">
          {preview.model_problems.map((p, i) => (
            <li key={`${i}-${p.path}-${p.code}`}>
              <strong>{p.path || t('refModelProblemRoot')}</strong> : {modelProblemText(t, p)}
            </li>
          ))}
        </ul>
      </div>
    )
  }
  return (
    <div className="empty-note" role="status">
      {preview.ok ? <p>{t('refPreviewOk', { count: preview.values })}</p> : null}
      {(preview.renamed ?? []).map((r) => (
        <p key={`renamed-${r.from}`}>{t('refPreviewRenamed', { from: r.from, to: r.to, count: r.values })}</p>
      ))}
      {preview.removed.map((r) => (
        <p key={r.property}>{t('refPreviewRemoved', { property: r.property, count: r.values })}</p>
      ))}
      {preview.duplicates.length > 0 ? (
        <p className="text-danger">{t('refPreviewDuplicates', { keys: preview.duplicates.join(', ') })}</p>
      ) : null}
      {!preview.ok ? (
        <p className="text-danger">{t('refPreviewProblems', { count: preview.problem_count })}</p>
      ) : null}
    </div>
  )
}

/** Le référentiel des icônes de la cartographie (créé par l'écran « Affichage », ticket
 *  65cacaec) dont la propriété `svg` n'est pas encore affichée en icône (ticket 95fec2d9). */
function iconsWithoutFormat(name: string, model: RefModel): boolean {
  const svg = ((model.properties ?? {}) as Record<string, Record<string, unknown>>).svg
  return name === 'icones' && svg?.type === 'string' && svg.format !== 'svg-path'
}

function withSvgFormat(model: RefModel): RefModel {
  const props = (model.properties ?? {}) as Record<string, Record<string, unknown>>
  return { ...model, properties: { ...props, svg: { ...props.svg, format: 'svg-path' } } }
}

function ModelTab({
  spaceId,
  branchId,
  detail,
  readOnly,
  canInternal,
}: {
  spaceId: string
  branchId: string
  detail: ReferentielDetail
  readOnly: boolean
  canInternal: boolean
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const saved = detail.model as RefModel
  // Réglages par propriété du fichier d'extension (contrôle, ticket 2cdb871a) : enregistrés
  // avec le modèle. Le texte et les réglages modifiés sont gardés par-dessus la lecture.
  const savedSettings = useMemo(() => (detail.proprietes ?? {}) as Record<string, PropertySettings>, [detail.proprietes])
  const edits = useModelEdits(detail.model_yaml, saved, savedSettings)
  const { form, text, parsed, settings, modelDirty, settingsDirty, dirty } = edits
  const setText = (next: string) => form.set('text', next)
  const setSettings = (next: Record<string, PropertySettings>) => form.set('settings', next)
  const [violation, setViolation] = useState<KeyViolation | null>(null)
  const [preview, setPreview] = useState<ReferentielModelPreview | null>(null)
  // Inspecteur commun (ticket 2795a926) : le champ choisi dans l'éditeur visuel, et un
  // réglage refusé qui fait attendre l'enregistrement.
  const [picked, setPicked] = useState<string | null>(null)
  // Le champ choisi à toute profondeur (ticket f3363062) : la contrainte d'un champ des
  // éléments d'une liste (Clients › Subscriptions › Plan) se règle dans l'Inspecteur.
  const [pickedPath, setPickedPath] = useState<string[] | null>(null)
  const [inspectorInvalid, setInspectorInvalid] = useState(false)
  // Les référentiels que la contrainte d'un champ peut viser : la liste de la page (même
  // requête, déjà en cache).
  const referentiels = useQuery({
    queryKey: ['referentiels', spaceId, branchId],
    queryFn: () => api.listReferentiels(spaceId, branchId),
  })
  // « Personnaliser l'affichage » (ticket 1341837e) : les icônes du référentiel `icones`,
  // et de quoi le créer s'il manque.
  const icons = useQuery({
    queryKey: ['referentiel-display', spaceId, branchId, detail.name],
    queryFn: () => api.getReferentielDisplay(spaceId, branchId, detail.name),
  })
  const createIcons = useMutation({
    mutationFn: () => api.createCartoIcons(spaceId, branchId),
    onSuccess: () =>
      Promise.all(
        [['referentiel-display'], ['carto-display'], ['referentiels'], ['draft'], ['draftChanges']].map((queryKey) =>
          queryClient.invalidateQueries({ queryKey }),
        ),
      ),
  })
  // « Tester sur » d'une condition d'affichage (ticket 10b654fa) : les valeurs du
  // référentiel (même requête que l'onglet Valeurs), chargées dès qu'un champ est choisi.
  const values = useQuery({
    queryKey: ['referentielValues', spaceId, branchId, detail.name],
    queryFn: () => api.getReferentielValues(spaceId, branchId, detail.name),
    enabled: picked !== null,
  })
  const conditionTargets: ConditionTargets = {
    options: values.data?.values.map((value, i) => ({ id: String(i), label: keyLabel(value, modelKey(saved)) || String(i + 1) })),
    recordOf: (id) => Promise.resolve(values.data?.values[Number(id)] ?? {}),
  }
  const display: DisplaySource = {
    icons: icons.data ? icons.data.icons : undefined,
    error: icons.error ?? undefined,
    canCreateIcons: !readOnly,
    onCreateIcons: () => createIcons.mutate(),
    creatingIcons: createIcons.isPending,
    createError: createIcons.error ?? undefined,
  }

  // Aperçu de l'effet sur les valeurs existantes, à chaque modification lisible.
  useEffect(() => {
    if (!parsed.ok || !modelDirty || violation) {
      setPreview(null)
      return
    }
    const handle = setTimeout(() => {
      api
        .previewReferentielModel(spaceId, branchId, detail.name, parsed.model)
        .then(setPreview)
        .catch(() => setPreview(null))
    }, 400)
    return () => clearTimeout(handle)
  }, [parsed, modelDirty, violation, spaceId, branchId, detail.name])

  const apply = (next: RefModel, key: string[]) => {
    // La garde couvre la clé et le label (ticket 16802124) : même règle pour les deux.
    const found = modelViolation(next, key)
    setViolation(found)
    if (!found) setText(modelText(next))
  }
  const onVisual = (schema: Record<string, unknown>) => {
    if (!parsed.ok) return
    const next = fromVisual(parsed.model, schema)
    // La clé de `next` suit un renommage (fromVisual) : c'est elle que l'on garde.
    apply(next, modelKey(next))
  }
  const onYaml = (next: string) => {
    // La saisie n'est jamais perdue : un YAML illisible ou une clé violée est
    // signalé, et l'enregistrement attend.
    setText(next)
    const read = parseModel(next)
    setViolation(read.ok ? modelViolation(read.model, modelKey(read.model)) : null)
  }
  const save = useMutation({
    mutationFn: async (model: RefModel) => {
      // Ce qui part : une frappe faite pendant l'envoi reste après le retour (`settle`).
      const sent = form.sending()
      await api.saveReferentielModel(spaceId, branchId, detail.name, model, settingsDirty ? settings : undefined)
      return sent
    },
    onSuccess: async (sent) => {
      await Promise.all(
        ['referentiel', 'referentiels', 'draft', 'draftChanges'].map((k) =>
          queryClient.invalidateQueries({ queryKey: [k] }),
        ),
      )
      form.settle(sent)
    },
  })
  const model = parsed.ok ? parsed.model : saved
  // « Annuler », « Recharger », « Continuer sans enregistrer » : la version du serveur.
  const discard = () => {
    form.discard()
    setViolation(null)
  }
  useUnsaved(
    'model',
    { label: t('refTab_model'), dirty: !readOnly && dirty, saveable: parsed.ok && !violation },
    () => (parsed.ok ? save.mutateAsync(parsed.model) : Promise.reject(new Error('unreadable'))),
    discard,
  )
  return (
    <div className="stack">
      <KeyBar model={model} readOnly={readOnly || !parsed.ok} onKey={(key) => apply(withKey(model, key), key)} />
      <LabelBar model={model} readOnly={readOnly || !parsed.ok} onLabel={(label) => apply(withLabel(model, label), modelKey(model))} />
      <TagsBar model={model} readOnly={readOnly || !parsed.ok} onTags={(tags) => apply(withTags(model, tags), modelKey(model))} />
      <InternalBar
        model={model}
        readOnly={readOnly || !parsed.ok || !canInternal}
        onInternal={(internal) => apply(withInternal(model, internal), modelKey(model))}
      />
      {(detail.constraint_problems ?? []).length > 0 ? (
        // Ticket f3363062, critère 8 : un modèle venu de Git qui vise un référentiel absent ou
        // à clé composée est signalé ici ; l'enregistrement le refuse tant qu'il n'est pas corrigé.
        <div className="empty-note text-danger" role="alert">
          <p>{t('refConstraintBroken')}</p>
          <ul className="ref-model-problems">
            {(detail.constraint_problems ?? []).map((p, i) => (
              <li key={`${i}-${p.path}`}>
                <strong>{p.path}</strong> : {modelProblemText(t, p)}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {violation ? (
        <p className="empty-note text-danger" role="alert">
          {t(`refGuard_${violation.kind}`, { property: violation.property })}
        </p>
      ) : null}
      {!readOnly && parsed.ok && iconsWithoutFormat(detail.name, model) ? (
        // Ticket 95fec2d9 : un référentiel « Icônes » créé avant le genre « tracé SVG » ;
        // une proposition, rien n'est écrit sans « Enregistrer ».
        <div className="banner row ref-icons-proposal" role="note">
          <span>{t('refIconsProposal')}</span>
          <button type="button" className="btn btn-sm btn-primary" onClick={() => apply(withSvgFormat(model), modelKey(model))}>
            {t('refIconsProposalApply')}
          </button>
        </div>
      ) : null}
      <EditsChangedElsewhere show={edits.changedElsewhere && !save.isPending} onReload={discard} />
      <SchemaEditor
        path={detail.model_path}
        text={text}
        parsed={parsed.ok ? { ok: true, model: parsed.model } : parsed}
        readOnly={readOnly}
        onVisual={onVisual}
        onYaml={onYaml}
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
            onApply={(next) => apply(next, modelKey(next))}
            onInvalid={setInspectorInvalid}
            settings={settings}
            savedSettings={savedSettings}
            onSettings={setSettings}
            display={display}
            conditionTargets={conditionTargets}
            path={pickedPath}
            referentiels={referentiels.data?.referentiels}
          />
        }
      />
      {preview ? <PreviewNotice preview={preview} /> : null}
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      {!readOnly ? (
        <div className="row">
          <button
            type="button"
            className="btn"
            disabled={!dirty}
            onClick={discard}
          >
            {t('refCancel')}
          </button>
          <BusyButton
            type="button"
            className="btn btn-primary"
            busy={save.isPending}
            busyText={t('refSaveBusy')}
            disabled={!dirty || !parsed.ok || violation !== null || inspectorInvalid}
            onClick={() => parsed.ok && save.mutate(parsed.model)}
          >
            {t('refSave')}
          </BusyButton>
        </div>
      ) : null}
    </div>
  )
}

function HistoryTab({ spaceId, branchId, name }: { spaceId: string; branchId: string; name: string }) {
  const { t } = useTranslation()
  const history = useQuery({
    queryKey: ['referentielHistory', spaceId, branchId, name],
    queryFn: () => api.referentielHistory(spaceId, branchId, name),
  })
  const commits = history.data?.commits ?? []
  return (
    <div className="stack">
      <ErrorList messages={history.error ? errorMessages(t, history.error) : []} />
      {history.data && commits.length === 0 ? <p className="empty-note">{t('refHistoryEmpty')}</p> : null}
      {commits.length > 0 ? (
        <div className="panel table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>{t('refHistoryDate')}</th>
                <th>{t('refHistoryAuthor')}</th>
                <th>{t('refHistoryMessage')}</th>
                <th>{t('refHistoryCommit')}</th>
              </tr>
            </thead>
            <tbody>
              {commits.map((c) => (
                <tr key={c.sha}>
                  <td>{new Date(c.date).toLocaleString()}</td>
                  <td>{c.author}</td>
                  <td>{c.message}</td>
                  <td className="mono">{c.sha.slice(0, 12)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </div>
  )
}
