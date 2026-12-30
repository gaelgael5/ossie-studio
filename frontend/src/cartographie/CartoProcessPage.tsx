import { useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { fileProblemLine } from './problemLine'
import { Link, useNavigate, useParams } from 'react-router'
import { BackLink, useOrigin } from '../navigation/origin'
import { api } from '../apiClient'
import type { CartoAttachAdmitted, CartoBpmnObject, CartoObjectSummary } from '../apiClient'
import { ApiRequestError, errorMessages } from '../errors'
import { IconButton } from '../components/IconButton'
import { ShortcutsDialog } from '../components/ShortcutsDialog'
import { SHORTCUTS, modText, useShortcutText, useShortcuts, withShortcut } from '../components/shortcuts'
import type { ExposeControls } from '../snapshots/ExposeButton'
import { STRETCHED_CLASS, SaveIconButton, StretchButton, useWorkStretch } from './workStretch'
import { ErrorList } from '../components/ErrorList'
import { NoBranchNote } from '../components/NoBranchNote'
import { NoSpaceNote } from '../components/NoSpaceNote'
import { DIAGRAM_BPMN, UPDATE, diagramKind, useKindRights } from '../kindRights'
import { DomainChip, useCanPlace, useDomainBackPath } from './PlaceInDomain'
import { useWorkspace } from '../workspace'
import { useOpenedDocument } from '../search/recents'
import { UnsavedProvider, useSaveShortcut, useUnsaved } from '../referentiels/unsaved'
import { cartoObjectPath } from './ObjectsTab'
import { AttachProcessDialog, AttachPrompt } from './ProcessDialogs'
import { AttachDialog } from './AttachDialog'
import { ProcessEditor } from './ProcessEditor'
import { PROCESSES_TAB_PATH, cartoProcessPath } from './ProcessesTab'
import { AttachableTypes, detailChoices, useTypesAccepting } from './detailStandards'
import { RelateDialog } from './RelateDialog'
import { DiagramExportDialog } from './DiagramExport'
import { ExposeButton } from '../snapshots/ExposeButton'
import { cartoProcessContentQuery } from './diagramQueries'
import { useEditorContent, useEditorDirty } from './editorContent'
import { ChangedElsewhereNotice } from './ChangedElsewhereNotice'
import { useRelatedNames } from './relatedNames'
import { refreshCanvasSize } from './urbanBpmn'
import type { BpmnDelegates, BpmnElement } from './urbanBpmn'
import { WikiHelp, wikiUrl } from '../components/WikiHelp'
import { DiagramPropertiesDialog, useDiagramDescription } from './DiagramProperties'
import { DiagramTagsSection } from './DiagramTagsSection'

// Page d'un processus BPMN de la cartographie (on y arrive par « Ouvrir », par l'import
// ou par la fiche d'un processus métier ; ticket 7e061c3e) : l'éditeur urban-bpmn y
// occupe la page (ticket 48335b93). Ossie lit le fichier et le passe tel quel, avec les
// objets référencés et leur nom à jour ; la boîte à outils (« Liés au processus »
// d'abord), la pose et ses avertissements, le rattachement d'un élément lui viennent
// d'Ossie, qui reste la seule source. Un processus non rattaché demande d'abord son
// processus métier (« Continuer sans » reste possible). « Créer la relation » ouvre la
// création de relation pré-remplie, sans quitter l'éditeur. Sans le droit
// « Cartographie : modifier » : lecture seule.

const EDITOR_ID = 'carto-process'
/** Les groupes de la boîte à outils, dont l'écran traduit les libellés. */
const GROUP_LABELS: Record<string, string> = {
  lies: 'cartoBpmnLinked',
  autres: 'cartoBpmnOthers',
  objets: 'cartoBpmnSpace',
}
const RELATION_ACTION = 'relation'
const KNOWN_RELATIONS = ['Assignment', 'Access', 'Serving', 'Aggregation']

export function CartoProcessPage() {
  const ws = useWorkspace()
  const { key = '' } = useParams()
  if (!ws.spaceId || !ws.branchId) {
    return (
      <main>
        {ws.spaceId ? <NoBranchNote spaceId={ws.spaceId} /> : <NoSpaceNote />}
      </main>
    )
  }
  return (
    <UnsavedProvider>
      <ProcessScreen key={key} spaceId={ws.spaceId} branchId={ws.branchId} processKey={key} />
    </UnsavedProvider>
  )
}

type Relating = { source: CartoObjectSummary; target: CartoObjectSummary; archimate: string }
type Picking = {
  choices: CartoBpmnObject[]
  admitted: CartoAttachAdmitted
  element: string
  current?: { cle: string; type?: string }
  resolve: (chosen: CartoBpmnObject | null) => void
}

function ProcessScreen({ spaceId, branchId, processKey }: { spaceId: string; branchId: string; processKey: string }) {
  const { t } = useTranslation()
  // La recherche du diagramme trouve aussi un objet par le nom d'un objet relié.
  const related = useRelatedNames(spaceId, branchId)
  // « Modifier » sur Processus BPMN (ticket 6aee9bd6) ; sans réglage, `cartographie:write`.
  const canWrite = useKindRights(spaceId)(diagramKind(DIAGRAM_BPMN), UPDATE)
  // Ranger dans un domaine (ticket 6de133fd) : en plus, `cartographie:write`, comme au serveur.
  const canPlace = useCanPlace(spaceId, DIAGRAM_BPMN)
  // Le retour mène au domaine où l'élément est rangé (Gael, 18/12/2026).
  const backPath = useDomainBackPath(spaceId, branchId, { type: 'processus', id: processKey }, PROCESSES_TAB_PATH)
  const queryClient = useQueryClient()
  const element = useRef<BpmnElement | null>(null)
  // La collaboration que le dessin désigne, si une a été posée depuis l'ouverture.
  const collaboration = useRef('')
  const { dirty, touch, mark, settle, reset } = useEditorDirty()
  const [continued, setContinued] = useState(false)
  const [attaching, setAttaching] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [editingProperties, setEditingProperties] = useState(false)
  // Plein écran de travail et raccourcis, comme la page d'un modèle (Gael, 18/12/2026) ; le
  // dessin bpmn-js se recalcule à l'entrée et à la sortie.
  const { stretched, toggle: toggleStretch } = useWorkStretch(() => {
    if (element.current) refreshCanvasSize(element.current)
  })
  const [showKeys, setShowKeys] = useState(false)
  const exposeControls = useRef<ExposeControls | null>(null)
  const navigate = useNavigate()
  const origin = useOrigin()
  const [relating, setRelating] = useState<Relating | null>(null)
  const [picking, setPicking] = useState<Picking | null>(null)
  const process = useQuery({
    queryKey: ['carto-process', spaceId, branchId, processKey],
    queryFn: () => api.getCartoProcess(spaceId, branchId, processKey),
  })
  useOpenedDocument(
    spaceId,
    process.data ? { documentType: 'processus', name: process.data.name || processKey, url: cartoProcessPath(processKey) } : null,
  )
  // La `bpmn:documentation` du processus (ticket 000d3a27) : le panneau du composant ne la
  // montre pas (il montre celle de l'élément sélectionné).
  const description = useDiagramDescription(process.data?.description)
  // L'éditeur garde le dessin en cours : on ne le recharge pas dans son dos (lecture
  // partagée avec le volet de la Documentation, ticket 47ee3580). Il reçoit
  // `content.opened`, jamais la lecture elle-même : une relecture de l'écran ne le recrée
  // pas tant qu'il porte des modifications non enregistrées (ticket 8e1b1bc0).
  const content = useEditorContent(cartoProcessContentQuery(spaceId, branchId, processKey), dirty)
  const objects = useQuery({
    queryKey: ['carto-objects', spaceId, branchId],
    queryFn: () => api.listCartoObjects(spaceId, branchId),
    enabled: canWrite,
  })
  const catalog = useQuery({
    queryKey: ['carto-catalog'],
    queryFn: () => api.getCartoCatalog(spaceId, branchId),
    staleTime: Infinity,
    enabled: canWrite,
  })
  const summaries = objects.data?.objects
  // Un processus ne détaille qu'un objet dont le type accepte le BPMN (ticket 2e089666).
  const choices = detailChoices(summaries ?? [], 'bpmn')
  const accepting = useTypesAccepting(spaceId, branchId, 'bpmn')

  // Le processus métier détaillé, lu à chaque rendu : la liste des objets peut être en cache
  // avant que le processus soit lu (arrivée depuis la page Cartographie, ticket G9). Le
  // recalcul des délégués ne recharge pas le dessin (l'éditeur les lit par une référence).
  const detailName = process.data?.detail_of?.name ?? process.data?.detail_of?.key
  const delegates = useMemo<BpmnDelegates>(
    () => ({
      toolbox: async () => {
        const answer = await api.getCartoProcessToolbox(spaceId, branchId, processKey)
        // Rattaché, mais rien n'est relié au processus métier : le groupe « Liés au
        // processus » ne vient pas (le composant tait un groupe vide) et l'on croyait que
        // rien n'était trouvé (Gael, 19/12/2026). Le titre des autres objets le dit.
        const noneLinked = Boolean(detailName) && !answer.groupes.some((g) => g.id === 'lies')
        return answer.groupes.map((g) => {
          if (g.id === 'autres' && noneLinked) return { ...g, libelle: t('cartoBpmnOthersNoneLinked', { name: detailName }) }
          return GROUP_LABELS[g.id] ? { ...g, libelle: t(GROUP_LABELS[g.id]) } : g
        })
      },
      drop: async (cle) => {
        const dropped = await api.dropCartoProcessObject(spaceId, branchId, processKey, cle, collaboration.current)
        if (dropped.genre === 'collaboration') collaboration.current = cle
        const missing = dropped.avertissement
        if (!missing) return { ...dropped, avertissement: undefined }
        const relation = KNOWN_RELATIONS.includes(missing.relation) ? missing.relation : 'other'
        return {
          ...dropped,
          avertissement: {
            message: t(`cartoBpmnMissing_${relation}`, { source: missing.source_name, target: missing.target_name }),
            action: {
              id: [RELATION_ACTION, missing.relation, missing.source, missing.target].join('|'),
              libelle: t('cartoBpmnCreateRelation'),
            },
          },
        }
      },
      action: (_cle, action) => {
        const [kind, archimate, source, target] = action.split('|')
        // La relation qui manque désigne ses extrémités par `type/CLÉ` (ticket 421832ee).
        const found = (ref: string) => summaries?.find((o) => o.ref === ref)
        const from = found(source)
        const to = found(target)
        if (kind === RELATION_ACTION && from && to) setRelating({ source: from, target: to, archimate })
      },
      attach: async (context) => {
        const answer = await api.listCartoProcessAttachable(spaceId, branchId, processKey, context.type)
        return new Promise<CartoBpmnObject | null>((resolve) =>
          setPicking({ choices: answer.objets, admitted: { archimate: answer.archimate ?? [], types: answer.types ?? [] },
          element: context.type, current: context.cle ? { cle: context.cle } : undefined, resolve }),
        )
      },
    }),
    [spaceId, branchId, processKey, summaries, detailName, t],
  )
  const save = useMutation({
    // Avant de lire le dessin : ce qui est modifié ensuite n'est pas dans l'envoi, et
    // l'écran reste « modifié » au retour (ticket 8ec42b4f).
    onMutate: () => mark(),
    mutationFn: async () => {
      if (!element.current) throw new Error('éditeur absent')
      const sentDescription = description.pending
      const { xml } = await element.current.save()
      await api.saveCartoProcess(spaceId, branchId, processKey, xml, sentDescription)
      return sentDescription
    },
    onSuccess: async (sentDescription, _variables, sentAt) => {
      settle(sentAt)
      // Le contenu est relu sans recharger l'éditeur, qui garde le dessin enregistré
      // (`content.saved`, ticket 8e1b1bc0) : laissé à sa valeur d'avant, le cache faisait
      // recréer l'éditeur à la première relecture de l'écran, dessin en cours perdu.
      await Promise.all([
        content.saved(),
        queryClient.invalidateQueries({ queryKey: ['carto-process', spaceId, branchId, processKey], exact: true }),
        ...['carto-processes', 'carto-object', 'draft', 'draftChanges'].map((k) =>
          queryClient.invalidateQueries({ queryKey: [k] }),
        ),
      ])
      description.sent(sentDescription)
    },
  })
  const data = process.data
  // `saving` : un envoi lancé par le bouton est connu du raccourci et des gardes (ticket G8).
  useUnsaved(EDITOR_ID, { label: data?.name ?? processKey, dirty: canWrite && dirty, saveable: true, saving: save.isPending }, () =>
    save.mutateAsync(),
  )
  useSaveShortcut(() => EDITOR_ID)
  const detail = data?.detail_of
  const asking = canWrite && data !== undefined && !detail && !continued
  const saveProblems = problemsOf(save.error)
  // Un raccourci par bouton, comme la page d'un modèle ; un bouton grisé garde le sien, qui ne
  // fait rien, un bouton absent n'en a pas.
  const attachable = canWrite && data !== undefined && !asking
  useShortcuts([
    { shortcut: SHORTCUTS.properties, enabled: Boolean(data), run: () => setEditingProperties(true) },
    { shortcut: SHORTCUTS.export, run: () => setExporting(true) },
    { shortcut: SHORTCUTS.expose, run: () => exposeControls.current?.expose() },
    { shortcut: SHORTCUTS.snapshots, run: () => exposeControls.current?.openList() },
    { shortcut: SHORTCUTS.help, run: () => window.open(wikiUrl('bpmn'), '_blank', 'noopener,noreferrer') },
    { shortcut: SHORTCUTS.keys, run: () => setShowKeys(true) },
    { shortcut: SHORTCUTS.stretch, run: toggleStretch },
    { shortcut: SHORTCUTS.back, run: () => navigate(origin?.to ?? backPath) },
    ...(attachable ? [{ shortcut: SHORTCUTS.attach, enabled: !dirty, run: () => setAttaching(true) }] : []),
  ])
  const keyText = useShortcutText()
  const shortcutRows = [
    { name: t('cartoModelSave'), keys: modText('S') },
    { name: t('cartoModelProperties'), keys: keyText(SHORTCUTS.properties) },
    { name: t('exportMenu'), keys: keyText(SHORTCUTS.export) },
    { name: t('snapshotExpose'), keys: keyText(SHORTCUTS.expose) },
    { name: t('snapshotListName'), keys: keyText(SHORTCUTS.snapshots) },
    { name: t('wikiHelp'), keys: keyText(SHORTCUTS.help) },
    { name: t('cartoModelStretch'), keys: keyText(SHORTCUTS.stretch) },
    { name: t('cartoBackToProcesses'), keys: keyText(SHORTCUTS.back) },
    ...(attachable ? [{ name: t('cartoProcessAttach'), keys: keyText(SHORTCUTS.attach) }] : []),
    { name: t('shortcutsTitle'), keys: keyText(SHORTCUTS.keys) },
  ]
  return (
    <main className={stretched ? `carto-model-page ${STRETCHED_CLASS}` : 'carto-model-page'}>
      <div className="breadcrumb">
        {t('cartoTitle')} › <Link to={PROCESSES_TAB_PATH}>{t('cartoTabProcesses')}</Link> › {data?.name ?? processKey}
      </div>
      <div className="page-head">
        <div className="carto-work-head">
          <h1 className="page-title">{data?.name ?? processKey}</h1>
          <div className="carto-type-head">
            <span className="pill carto-key">{processKey}</span>
            {data?.state === 'created' ? <span className="badge carto-badge-new">{t('cartoNew')}</span> : null}
            {data?.state === 'modified' ? <span className="badge badge-warn">{t('cartoUnpublished')}</span> : null}
            {!canWrite ? <span className="badge badge-muted">{t('cartoReadOnly')}</span> : null}
            {/* Le domaine de la cartographie où il est rangé (ticket 6de133fd). */}
            <DomainChip spaceId={spaceId} branchId={branchId} member={{ type: 'processus', id: processKey }} title={data?.name ?? processKey} canPlace={canPlace} />
            {data ? (
              detail ? (
                <span className="carto-process-detail">
                  {t('cartoProcessDetailOf')} <Link to={cartoObjectPath(detail.ref)}>{detail.name ?? detail.key}</Link>
                </span>
              ) : (
                <span className="carto-model-warn carto-process-unattached">{t('cartoProcessUnattached')}</span>
              )
            ) : null}
            {/* Changer le processus métier détaillé là où on le lit : le seul bouton en
                icône de la barre passait inaperçu (Gael, 19/12/2026). */}
            {attachable ? (
              <button
                type="button"
                className="btn-link carto-process-change-detail"
                disabled={dirty}
                title={dirty ? t('cartoProcessSaveFirst') : undefined}
                onClick={() => setAttaching(true)}
              >
                {detail ? t('cartoProcessChangeDetail') : t('cartoProcessAttach')}
              </button>
            ) : null}
          </div>
          <AttachableTypes standard="bpmn" types={accepting} />
        </div>
        {/* Les boutons en icônes, comme la page d'un modèle (Gael, 18/12/2026) : le nom
            accessible reste celui des boutons texte, l'infobulle y ajoute le raccourci. */}
        <div className="page-actions" role="toolbar" aria-label={t('cartoProcessActions')}>
          {dirty ? <span className="carto-changed">{t('cartoModelChanged')}</span> : null}
          <WikiHelp topic="bpmn" icon shortcut={keyText(SHORTCUTS.help)} />
          {data ? (
            <IconButton
              icon="properties"
              label={t('cartoModelProperties')}
              tooltip={withShortcut(t('cartoModelProperties'), keyText(SHORTCUTS.properties))}
              onClick={() => setEditingProperties(true)}
            />
          ) : null}
          {/* Export (ticket 9a7e6794) : ce qui est enregistré, pas les modifications en cours. */}
          <IconButton
            icon="export"
            label={t('exportMenu')}
            tooltip={withShortcut(dirty ? `${t('exportMenu')} — ${t('exportSavedOnly')}` : t('exportMenu'), keyText(SHORTCUTS.export))}
            onClick={() => setExporting(true)}
          />
          {/* Exposer sur un site tiers (ticket 59ac0d8d) : un cliché de la version publiée. */}
          {data ? (
            <ExposeButton
              spaceId={spaceId}
              branchId={branchId}
              genre="processus"
              docKey={processKey}
              name={data.name ?? processKey}
              icons
              controls={exposeControls}
              exposeShortcut={keyText(SHORTCUTS.expose)}
              listShortcut={keyText(SHORTCUTS.snapshots)}
            />
          ) : null}
          <IconButton
            icon="keyboard"
            label={t('shortcutsTitle')}
            tooltip={withShortcut(t('shortcutsTitle'), keyText(SHORTCUTS.keys))}
            onClick={() => setShowKeys(true)}
          />
          <StretchButton stretched={stretched} onToggle={toggleStretch} shortcut={keyText(SHORTCUTS.stretch)} />
          {/* Ouvert depuis un autre écran (thème, Documentation) : le retour y ramène. */}
          <BackLink to={backPath} icon={{ label: t('cartoBackToProcesses') }} shortcut={keyText(SHORTCUTS.back)}>
            {t('cartoBackToProcesses')}
          </BackLink>
          {attachable ? (
            <IconButton
              icon="attach"
              label={t('cartoProcessAttach')}
              disabled={dirty}
              tooltip={dirty ? t('cartoProcessSaveFirst') : withShortcut(t('cartoProcessAttach'), keyText(SHORTCUTS.attach))}
              onClick={() => setAttaching(true)}
            />
          ) : null}
          {canWrite && !asking ? <SaveIconButton busy={save.isPending} disabled={!dirty} onClick={() => save.mutate()} /> : null}
        </div>
      </div>
      {showKeys ? <ShortcutsDialog rows={shortcutRows} onClose={() => setShowKeys(false)} /> : null}
      <ErrorList messages={process.error ? errorMessages(t, process.error) : []} />
      <ErrorList messages={content.query.error ? errorMessages(t, content.query.error) : []} />
      {/* Décision de Gael, ticket 8e1b1bc0 : dessin gardé, changement venu d'ailleurs signalé. */}
      <ChangedElsewhereNotice show={content.changedElsewhere} onReload={content.reload} />
      {data && data.problems.length > 0 ? (
        <ErrorList messages={data.problems.map((p) => fileProblemLine(t, p))} />
      ) : null}
      <ErrorList
        messages={
          save.error
            ? [
                ...errorMessages(t, save.error),
                ...saveProblems.map((p) => fileProblemLine(t, p)),
              ]
            : []
        }
      />
      {process.isLoading || content.query.isLoading ? <p className="muted">{t('loading')}</p> : null}
      {asking && data ? (
        <AttachPrompt
          spaceId={spaceId}
          branchId={branchId}
          process={data}
          choices={choices}
          onContinue={() => setContinued(true)}
        />
      ) : null}
      {!asking && data && content.opened ? (
        <ProcessEditor
          xml={content.opened.content}
          references={content.opened.references}
          delegates={delegates}
          readOnly={!canWrite}
          related={related}
          onChanged={touch}
          onReady={(ready) => {
            element.current = ready
            reset()
          }}
        />
      ) : null}
      {attaching && data ? (
        <AttachProcessDialog
          spaceId={spaceId}
          branchId={branchId}
          process={data}
          choices={choices}
          onClose={() => setAttaching(false)}
        />
      ) : null}
      {relating && catalog.data && summaries ? (
        <RelateDialog
          spaceId={spaceId}
          branchId={branchId}
          catalog={catalog.data}
          source={relating.source}
          objects={summaries}
          initialTarget={relating.target}
          initialArchimate={relating.archimate}
          onCreated={() => undefined}
          onClose={() => setRelating(null)}
        />
      ) : null}
      {picking ? (
        <AttachDialog
          spaceId={spaceId}
          branchId={branchId}
          choices={picking.choices}
          admitted={picking.admitted}
          current={picking.current}
          canCreate={canWrite}
          reload={async () => (await api.listCartoProcessAttachable(spaceId, branchId, processKey, picking.element)).objets}
          onChoose={(chosen) => {
            picking.resolve(chosen)
            setPicking(null)
          }}
          onCancel={() => {
            picking.resolve(null)
            setPicking(null)
          }}
        />
      ) : null}
      {editingProperties ? (
        <DiagramPropertiesDialog
          title={t('cartoProcessPropertiesTitle')}
          description={description.value}
          // Sans éditeur ouvert (processus métier demandé d'abord), rien ne l'enregistrerait.
          readOnly={!canWrite || asking}
          onApply={(value) => {
            description.apply(value)
            touch()
            setEditingProperties(false)
          }}
          onClose={() => setEditingProperties(false)}
        >
          {/* Ticket 7658c23f : enregistrés tout de suite, même sans éditeur ouvert. */}
          <DiagramTagsSection spaceId={spaceId} branchId={branchId} diagram={{ kind: 'processus', key: processKey }} readOnly={!canWrite} />
        </DiagramPropertiesDialog>
      ) : null}
      {exporting ? (
        <DiagramExportDialog
          spaceId={spaceId}
          branchId={branchId}
          kind="processus"
          diagramKey={processKey}
          name={data?.name ?? processKey}
          onClose={() => setExporting(false)}
        />
      ) : null}
    </main>
  )
}

type Problem = { code: string; detail: string; field: string }

/** Les problèmes nommés d'un refus de l'API (référence inconnue…). */
function problemsOf(error: unknown): Problem[] {
  return error instanceof ApiRequestError && Array.isArray(error.body.error_args?.problems)
    ? (error.body.error_args.problems as Problem[])
    : []
}
