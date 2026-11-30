import { useCallback, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router-dom'
import { api, sessionCapabilities } from '../apiClient'
import { ApiRequestError, errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { NoBranchNote } from '../components/NoBranchNote'
import { useSession } from '../hooks'
import { useWorkspace } from '../workspace'
import { UnsavedProvider, useSaveShortcut, useUnsaved } from '../referentiels/unsaved'
import { ModelDiagram } from './ModelDiagram'
import { ModelInspector } from './ModelInspector'
import type { DiagramSelection, ObjectEdit, ObjectRefusal } from './ModelInspector'
import { SplitPane } from '../components/SplitPane'
import { MODELS_TAB_PATH } from './ModelsTab'
import type { ArchimateDelegates, ArchimateElement } from './urbanArchimate'

// Page d'un modèle de la cartographie (on y arrive par « Ouvrir », ticket 5a05c7bb) :
// le diagramme occupe la page (ticket f5421cc7). Ossie lit le modèle et le passe
// hydraté au composant urban-archimate ; la boîte à outils (objets et relations
// existants de l'espace), la pose et les relations permises lui viennent d'Ossie,
// qui reste la seule source. Sans le droit « Cartographie : modifier » : lecture seule.
// « Enregistrer » (ticket c3dd045c) écrit ce que rend le composant (modèle, graphique,
// nouvelles relations) en un seul enregistrement du brouillon, puis recharge le modèle.
// Ticket 5468fbed : à droite du diagramme, l'inspecteur de l'élément sélectionné ; les
// objets qu'on y modifie partent avec le modèle, dans le même enregistrement.

/** Le groupe des relations existantes de la boîte à outils (son libellé est traduit ici). */
const RELATIONS_GROUP = 'relations'
const EDITOR_ID = 'carto-model'

export function CartoModelPage() {
  const { t } = useTranslation()
  const ws = useWorkspace()
  const { slug = '' } = useParams()
  if (!ws.spaceId || !ws.branchId) {
    return (
      <main>
        {ws.spaceId ? <NoBranchNote spaceId={ws.spaceId} /> : <div className="empty-note">{t('noSpaceYet')}</div>}
      </main>
    )
  }
  return (
    <UnsavedProvider>
      <ModelScreen key={slug} spaceId={ws.spaceId} branchId={ws.branchId} slug={slug} />
    </UnsavedProvider>
  )
}

function ModelScreen({ spaceId, branchId, slug }: { spaceId: string; branchId: string; slug: string }) {
  const { t } = useTranslation()
  const session = useSession()
  const canWrite = sessionCapabilities(session.data).includes('cartographie:write')
  const queryClient = useQueryClient()
  const element = useRef<ArchimateElement | null>(null)
  const [dirty, setDirty] = useState(false)
  const [selection, setSelection] = useState<DiagramSelection | null>(null)
  // Les objets modifiés dans l'inspecteur (par `type/CLÉ`) et ceux dont la saisie est
  // invalide : ils attendent « Enregistrer ».
  const [edits, setEdits] = useState<Map<string, ObjectEdit>>(() => new Map())
  const [invalid, setInvalid] = useState<Set<string>>(() => new Set())
  // Le nombre d'éléments et de relations montré quand rien n'est sélectionné.
  const [counts, setCounts] = useState<{ elements: number; relationships: number } | null>(null)
  const onEdit = useCallback((ref: string, edit: ObjectEdit | null) => {
    setEdits((current) => {
      const next = new Map(current)
      if (edit) next.set(ref, edit)
      else next.delete(ref)
      return next
    })
  }, [])
  const onInvalid = useCallback((ref: string, bad: boolean) => {
    setInvalid((current) => {
      if (current.has(ref) === bad) return current
      const next = new Set(current)
      if (bad) next.add(ref)
      else next.delete(ref)
      return next
    })
  }, [])
  const model = useQuery({
    queryKey: ['carto-model', spaceId, branchId, slug],
    queryFn: () => api.getCartoModel(spaceId, branchId, slug),
  })
  const hydrated = useQuery({
    queryKey: ['carto-model-hydrated', spaceId, branchId, slug],
    queryFn: () => api.getCartoModelHydrated(spaceId, branchId, slug),
    // Le composant garde le dessin en cours : on ne le recharge pas dans son dos.
    refetchOnWindowFocus: false,
  })
  // Le composant désigne un objet par sa clé seule (celle des nœuds) ; l'API par
  // `type/CLÉ` (ticket 421832ee). Un modèle ne retient pas deux objets de même clé :
  // ses documents (et les objets posés depuis l'ouverture) donnent le type.
  const refs = useRef(new Map<string, string>())
  const documents = (hydrated.data?.documents ?? []) as { data?: { cle?: string; type?: string } }[]
  for (const d of documents) {
    if (d.data?.cle && d.data.type) refs.current.set(d.data.cle, `${d.data.type}/${d.data.cle}`)
  }
  const delegates = useMemo<ArchimateDelegates>(
    () => ({
      toolbox: async ({ pointDeVue }) => {
        const answer = await api.getCartoModelToolbox(spaceId, branchId, slug, pointDeVue ?? '')
        return answer.groupes.map((g) => (g.id === RELATIONS_GROUP ? { ...g, libelle: t('cartoToolboxRelations') } : g))
      },
      drop: async (cle) => {
        const dropped = await api.dropCartoModelObject(spaceId, branchId, slug, cle)
        const data = dropped.objet.data as { cle?: string; type?: string }
        if (data.cle && data.type) refs.current.set(data.cle, `${data.type}/${data.cle}`)
        return dropped
      },
      allowedRelations: async (source, target) => {
        const ref = (key: string) => refs.current.get(key) ?? key
        const answer = await api.listRelationTypes(spaceId, branchId, ref(source), ref(target))
        return answer.types.map((ty) => ({ type: ty.slug, archimate: ty.archimate, libelle: ty.title, schema: ty.type_schema }))
      },
    }),
    [spaceId, branchId, slug, t],
  )
  const save = useMutation({
    mutationFn: () => {
      if (!element.current) throw new Error('diagramme absent')
      const { modele, graphique, nouvellesRelations } = element.current.save()
      const objets = [...edits].map(([ref, edit]) => ({ ref, ...edit }))
      return api.saveCartoModel(spaceId, branchId, slug, { modele, graphique, nouvellesRelations, objets })
    },
    onSuccess: async () => {
      setDirty(false)
      setEdits(new Map())
      setInvalid(new Set())
      // Les nouvelles relations sont désormais des objets : le modèle est réhydraté.
      await Promise.all(
        ['carto-model', 'carto-model-hydrated', 'carto-models', 'carto-objects', 'carto-object', 'draft', 'draftChanges'].map(
          (k) => queryClient.invalidateQueries({ queryKey: [k] }),
        ),
      )
    },
  })
  const changed = dirty || edits.size > 0
  const saveable = invalid.size === 0
  useUnsaved(EDITOR_ID, { label: model.data?.name ?? slug, dirty: canWrite && changed, saveable }, () =>
    save.mutateAsync(),
  )
  useSaveShortcut(() => EDITOR_ID)
  const data = model.data
  // Un modèle incohérent ne s'ouvre pas : ses problèmes sont nommés.
  const refused = problemsOf(hydrated.error)
  const saveProblems = problemsOf(save.error)
  const refusal: ObjectRefusal | null =
    save.error instanceof ApiRequestError && save.error.body.error === 'carto_model_object_refused'
      ? { key: String(save.error.body.error_args?.key ?? ''), problems: saveProblems }
      : null
  const hydratedKeys = hydrated.data as { elements?: unknown[]; relationships?: unknown[] } | undefined
  const summary = {
    name: data?.name ?? slug,
    elements: counts?.elements ?? hydratedKeys?.elements?.length ?? 0,
    relationships: counts?.relationships ?? hydratedKeys?.relationships?.length ?? 0,
  }
  return (
    <main className="carto-model-page">
      <div className="breadcrumb">
        {t('cartoTitle')} › <Link to={MODELS_TAB_PATH}>{t('cartoTabModels')}</Link> › {data?.name ?? slug}
      </div>
      <div className="page-head">
        <div>
          <h1 className="page-title">{data?.name ?? slug}</h1>
          <div className="carto-type-head">
            {data?.id ? <span className="pill carto-key">{data.id}</span> : null}
            {data?.rules_name ? (
              <span className="carto-prop-chip">{t('cartoModelRules', { name: data.rules_name })}</span>
            ) : null}
            {data?.state === 'created' ? <span className="badge carto-badge-new">{t('cartoNew')}</span> : null}
            {data?.state === 'modified' ? <span className="badge badge-warn">{t('cartoUnpublished')}</span> : null}
            {!canWrite ? <span className="badge badge-muted">{t('cartoReadOnly')}</span> : null}
          </div>
          {data?.description ? <p className="page-sub">{data.description}</p> : null}
        </div>
        <div className="page-actions">
          {changed ? <span className="carto-changed">{t('cartoModelChanged')}</span> : null}
          <Link to={MODELS_TAB_PATH} className="btn">
            {t('cartoBackToModels')}
          </Link>
          {canWrite ? (
            <BusyButton
              type="button"
              className="btn btn-primary"
              busy={save.isPending}
              busyText={t('cartoModelSaveBusy')}
              disabled={!changed || !saveable}
              onClick={() => save.mutate()}
            >
              {t('cartoModelSave')}
            </BusyButton>
          ) : null}
        </div>
      </div>
      <ErrorList messages={model.error ? errorMessages(t, model.error) : []} />
      <ErrorList messages={hydrated.error && refused.length === 0 ? errorMessages(t, hydrated.error) : []} />
      {refused.length > 0 ? (
        <ErrorList
          messages={[
            t('errors.carto_model_invalid'),
            ...refused.map((p) => t('cartoFileProblem', { code: p.code, field: p.detail || p.field })),
          ]}
        />
      ) : null}
      <ErrorList
        messages={
          save.error
            ? [
                ...errorMessages(t, save.error),
                ...saveProblems.map((p) => t('cartoFileProblem', { code: p.code, field: p.field || p.detail })),
              ]
            : []
        }
      />
      {hydrated.isLoading ? <p className="muted">{t('loading')}</p> : null}
      {hydrated.data ? (
        // Ticket 98d1dddd (Gael : « la partie propertygrid est beaucoup trop large, étends
        // plus le diagramme ») : le diagramme prend 82 % au départ (reprise : « réduis la
        // propertyGrid de droite de 10 % », 80 % avant). Nouvel identifiant à chaque
        // changement : une largeur retenue avec l'ancien partage n'est pas reprise.
        <SplitPane
          id="carto-model-inspector-3"
          defaultRatio={0.82}
          left={
            <ModelDiagram
              hydrated={hydrated.data}
              delegates={delegates}
              readOnly={!canWrite}
              onChanged={() => setDirty(true)}
              onReady={(ready) => {
                element.current = ready
                setDirty(false)
                setSelection(null)
                setCounts(null)
              }}
              onSelection={(next) => {
                setSelection(next)
                // Rien de sélectionné : le modèle, compté tel qu'il est dessiné.
                if (!next.kind && element.current) {
                  const drawn = element.current.save().modele as { elements?: unknown[]; relationships?: unknown[] }
                  setCounts({ elements: drawn.elements?.length ?? 0, relationships: drawn.relationships?.length ?? 0 })
                }
              }}
            />
          }
          right={
            <aside className="carto-model-inspector" aria-label={t('pgInspDiagram')}>
              <ModelInspector
                spaceId={spaceId}
                branchId={branchId}
                selection={selection}
                objectRef={selection?.cle ? refs.current.get(selection.cle) : undefined}
                model={summary}
                edits={edits}
                readOnly={!canWrite}
                refusal={refusal}
                onEdit={onEdit}
                onInvalid={onInvalid}
              />
            </aside>
          }
        />
      ) : null}
    </main>
  )
}

type Problem = { code: string; detail: string; field: string }

/** Les problèmes nommés d'un refus de l'API (modèle incohérent, relation refusée). */
function problemsOf(error: unknown): Problem[] {
  return error instanceof ApiRequestError && Array.isArray(error.body.error_args?.problems)
    ? (error.body.error_args.problems as Problem[])
    : []
}
