import { useCallback, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { BackLink, useOrigin } from '../navigation/origin'
import { ShortcutsDialog } from '../components/ShortcutsDialog'
import { SHORTCUTS, modText, useShortcutText, useShortcuts, withShortcut } from '../components/shortcuts'
import type { ExposeControls } from '../snapshots/ExposeButton'
import { STRETCHED_CLASS, SaveIconButton, StretchButton, useWorkStretch } from './workStretch'
import { api } from '../apiClient'
import type { CartoAttachAdmitted, CartoDmnMissing, CartoDmnTool, CartoObjectSummary, CartoProblem } from '../apiClient'
import { ApiRequestError, errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { IconButton } from '../components/IconButton'
import { NoBranchNote } from '../components/NoBranchNote'
import { NoSpaceNote } from '../components/NoSpaceNote'
import { useSession } from '../hooks'
import { DIAGRAM_DMN, UPDATE, diagramKind, useKindRights, useKindRightsReady } from '../kindRights'
import { DomainChip, useCanPlace, useDomainBackPath } from './PlaceInDomain'
import { useWorkspace } from '../workspace'
import { useOpenedDocument } from '../search/recents'
import { UnsavedProvider, useSaveShortcut, useUnsaved } from '../referentiels/unsaved'
import { AttachDecisionDialog, AttachDecisionPrompt } from './DecisionDialogs'
import { AttachDialog } from './AttachDialog'
import { DecisionEditor } from './DecisionEditor'
import { DecisionInspector } from './DecisionInspector'
import type { GridCommit } from './decisionWriter'
import { DiagramExportDialog } from './DiagramExport'
import { ExposeButton } from '../snapshots/ExposeButton'
import { cartoDecisionContentQuery } from './diagramQueries'
import { useEditorContent, useEditorDirty } from './editorContent'
import { ChangedElsewhereNotice } from './ChangedElsewhereNotice'
import { useRelatedNames } from './relatedNames'
import type { DecisionView } from './DecisionEditor'
import { DecisionToolbox } from './DecisionToolbox'
import { CollapsibleSide, useCollapsed } from '../components/CollapsibleSide'
import { DECISIONS_TAB_PATH, cartoDecisionPath } from './DecisionsTab'
import { AttachableTypes, detailChoices, useTypesAccepting } from './detailStandards'
import { cartoObjectPath } from './ObjectsTab'
import { RelateDialog } from './RelateDialog'
import type { DmnAttachContext, DmnElement, DmnHostObject, DmnSelectedElement } from './urbanDmn'
import { WikiHelp, wikiUrl } from '../components/WikiHelp'

// Page d'une décision DMN (on y arrive par « Ouvrir », par l'import ou par « Ouvrir le
// détail DMN » de la fiche d'un objet ; ticket c5a78542). L'éditeur urban-dmn s'y installe
// (ticket 370d1409), sur le modèle de celui des processus : Ossie lit le fichier et le
// passe tel quel, avec les objets référencés et leur nom à jour ; la boîte à outils
// (« Liés à la décision » d'abord) est affichée par Ossie à côté de l'éditeur, un clic pose
// l'objet ; un objet non relié à l'objet détaillé est posé quand même, avec un
// avertissement et « Créer la relation » pré-remplie. Une décision non rattachée demande
// d'abord son objet détaillé (« Continuer sans » reste possible). Enregistrer contrôle le
// XML rendu par le composant (comme tout fichier DMN) avant de l'écrire ; Ctrl+S, et une
// garde en quittant l'écran. Sans le droit « Cartographie : modifier » : le même éditeur,
// en lecture seule (ticket 9bdd5298), sans boîte à outils, sans
// enregistrement ni rattachement ; le sélecteur « Schéma / Table » reste. La commande
// « Rattacher » de l'éditeur (une donnée d'entrée ou une source de connaissance déjà dans
// le dessin, ticket 1112c0c0) ouvre la fenêtre de choix d'Ossie ; un objet non relié à
// l'objet détaillé amène le même avertissement qu'à la pose. Rien n'est créé d'office.

const EDITOR_ID = 'carto-decision'
const KNOWN_RELATIONS = ['Access', 'Association']

export function CartoDecisionPage() {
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
      <DecisionScreen key={key} spaceId={ws.spaceId} branchId={ws.branchId} decisionKey={key} />
    </UnsavedProvider>
  )
}

/** Un objet posé qui n'est pas relié à l'objet détaillé. */
type Warning = { ref: string; missing: CartoDmnMissing }
type Relating = { ref: string; source: CartoObjectSummary; target: CartoObjectSummary; archimate: string }
type Picking = {
  choices: CartoDmnTool[]
  admitted: CartoAttachAdmitted
  element: string
  current?: { cle: string; type?: string }
  resolve: (chosen: CartoDmnTool | null) => void
}

function DecisionScreen({ spaceId, branchId, decisionKey }: { spaceId: string; branchId: string; decisionKey: string }) {
  const { t } = useTranslation()
  // La recherche du diagramme trouve aussi un objet par le nom d'un objet relié.
  const related = useRelatedNames(spaceId, branchId)
  const session = useSession()
  // « Modifier » sur Décision DMN (ticket 6aee9bd6) ; sans réglage, `cartographie:write`.
  const canWrite = useKindRights(spaceId)(diagramKind(DIAGRAM_DMN), UPDATE)
  // Ranger dans un domaine (ticket 6de133fd) : en plus, `cartographie:write`, comme au serveur.
  const canPlace = useCanPlace(spaceId, DIAGRAM_DMN)
  // Le retour mène au domaine où l'élément est rangé (Gael, 18/12/2026).
  const backPath = useDomainBackPath(spaceId, branchId, { type: 'decision', id: decisionKey }, DECISIONS_TAB_PATH)
  const rightsReady = useKindRightsReady(spaceId)
  const queryClient = useQueryClient()
  const element = useRef<DmnElement | null>(null)
  const { dirty, touch, mark, settle, reset } = useEditorDirty()
  const [continued, setContinued] = useState(false)
  const [attaching, setAttaching] = useState(false)
  const [exporting, setExporting] = useState(false)
  // Plein écran de travail et raccourcis, comme la page d'un modèle (Gael, 18/12/2026). Le
  // composant urban-dmn suit seul la taille de sa zone : rien à recalculer.
  const { stretched, toggle: toggleStretch } = useWorkStretch()
  const [showKeys, setShowKeys] = useState(false)
  const exposeControls = useRef<ExposeControls | null>(null)
  const navigate = useNavigate()
  const origin = useOrigin()
  const [view, setView] = useState<DecisionView>('schema')
  // « Table » (ticket a82fa90f) : sans décision dans le modèle, le bouton est désactivé ;
  // `null` = nombre inconnu, le bouton reste actif.
  const [decisionCount, setDecisionCount] = useState<number | null>(null)
  const [warnings, setWarnings] = useState<Warning[]>([])
  const [relating, setRelating] = useState<Relating | null>(null)
  const [picking, setPicking] = useState<Picking | null>(null)
  // L'éditeur est ouvert (la boîte à outils pose dedans).
  const [ready, setReady] = useState(false)
  // La grille de propriétés d'Ossie (ticket dd4e4967) : la sélection du schéma, et un compteur
  // de modifications du modèle qui lui fait relire le composant (Ctrl+Z compris).
  const [selection, setSelection] = useState<DmnSelectedElement[]>([])
  // Côtés repliables (Gael, 08/12/2026), retenus par le navigateur.
  const [toolboxCollapsed, setToolboxCollapsed] = useCollapsed('carto-dmn-toolbox')
  const [propsCollapsed, setPropsCollapsed] = useCollapsed('carto-dmn-props')
  const [revision, setRevision] = useState(0)
  const gridCommit = useRef<GridCommit | null>(null)
  const summaryKey = ['carto-decision', spaceId, branchId, decisionKey]
  const decision = useQuery({
    queryKey: summaryKey,
    queryFn: () => api.getCartoDecision(spaceId, branchId, decisionKey),
  })
  const data = decision.data
  useOpenedDocument(
    spaceId,
    data ? { documentType: 'decision', name: data.name || decisionKey, url: cartoDecisionPath(decisionKey) } : null,
  )
  const detail = data?.detail_of ?? null
  const asking = canWrite && data !== undefined && !detail && !continued
  // L'éditeur s'ouvre pour tous ; il ne modifie que pour qui a le droit d'écrire. Le droit
  // n'est connu qu'avec la session et les droits par genre : sans les attendre, l'éditeur
  // serait monté en lecture seule, puis recréé.
  const showEditor = session.data !== undefined && rightsReady && data !== undefined && !asking
  const editing = canWrite && showEditor
  // L'éditeur garde le modèle en cours : on ne le recharge pas dans son dos (lecture
  // partagée avec le volet de la Documentation, ticket 47ee3580). Il reçoit
  // `content.opened`, jamais la lecture elle-même : une relecture de l'écran ne le recrée
  // pas tant qu'il porte des modifications non enregistrées (ticket 8e1b1bc0).
  const content = useEditorContent(
    { ...cartoDecisionContentQuery(spaceId, branchId, decisionKey), enabled: showEditor },
    dirty,
  )
  const toolbox = useQuery({
    queryKey: [...summaryKey, 'outils'],
    queryFn: () => api.getCartoDecisionToolbox(spaceId, branchId, decisionKey),
    enabled: editing,
  })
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
  // Une décision ne détaille qu'un objet dont le type accepte le DMN (ticket 2e089666).
  const choices = detailChoices(summaries ?? [], 'dmn')
  const accepting = useTypesAccepting(spaceId, branchId, 'dmn')

  const save = useMutation({
    // Avant de lire le modèle : ce qui est modifié ensuite n'est pas dans l'envoi, et
    // l'écran reste « modifié » au retour (ticket 8ec42b4f).
    onMutate: () => mark(),
    mutationFn: () => {
      if (!element.current) throw new Error('éditeur absent')
      return api.saveCartoDecision(spaceId, branchId, decisionKey, element.current.getXml())
    },
    onSuccess: async (_saved, _variables, sentAt) => {
      settle(sentAt)
      // Le contenu est relu sans recharger l'éditeur, qui garde le modèle enregistré
      // (`content.saved`, ticket 8e1b1bc0) : laissé à sa valeur d'avant, le cache faisait
      // recréer l'éditeur à la première relecture de l'écran, modèle en cours perdu.
      await Promise.all([
        content.saved(),
        queryClient.invalidateQueries({ queryKey: summaryKey, exact: true }),
        queryClient.invalidateQueries({ queryKey: [...summaryKey, 'outils'] }),
        ...['carto-decisions', 'carto-object', 'draft', 'draftChanges'].map((k) =>
          queryClient.invalidateQueries({ queryKey: [k] }),
        ),
      ])
    },
  })
  // Ticket a4ca4e9f : tout enregistrement (bouton, Ctrl+S, fenêtre « quitter ») écrit
  // d'abord la saisie retenue de la grille, avant `mark()` : elle fait partie de l'envoi.
  // Refusée par le composant, rien ne part (le refus est dans la grille, l'écran reste
  // « modifié ») plutôt qu'un enregistrement sans la saisie.
  const commitGrid = () => gridCommit.current?.() ?? true
  // `saving` : un envoi lancé par le bouton est connu du raccourci et des gardes (ticket G8).
  useUnsaved(EDITOR_ID, { label: data?.name ?? decisionKey, dirty: canWrite && dirty, saveable: true, saving: save.isPending }, () =>
    commitGrid() ? save.mutateAsync() : Promise.reject(new Error('saisie refusée par le composant')),
  )
  useSaveShortcut(() => EDITOR_ID)

  const place = (tool: CartoDmnTool) => {
    const editor = element.current
    if (!editor) return
    setView('schema')
    // Sans `position`, le composant pose au centre de la partie visible du schéma (1.0.0,
    // ticket b1b519cc) ; table ouverte, il n'y a pas de partie visible et il replie sur
    // (80, 80). On referme donc la table ici, avant la pose : `setView` ne la referme qu'au
    // rendu suivant, trop tard. Écarté : chercher une place libre côté Ossie (l'ancien calcul
    // sous le dessin), qui lisait le XML DMN — l'hôte n'analyse pas le DMN.
    if (editor.openedDecisionId !== undefined) editor.closeDecisionTable()
    const id = editor.addReferencedNode({ cle: tool.cle, type: tool.type, kind: tool.element, nom: tool.nom })
    // L'élément posé est mis en évidence, prêt à être déplacé s'il en recouvre un autre ;
    // `select` l'amène aussi à l'écran si le centre calculé était approximatif.
    editor.select(id)
    touch()
    warnIfMissing(tool)
  }
  // Un objet choisi (posé ou rattaché après coup) qui n'est pas relié à l'objet détaillé.
  const warnIfMissing = (tool: CartoDmnTool) => {
    const missing = tool.relation_manquante
    if (missing) setWarnings((current) => [...current.filter((w) => w.ref !== tool.ref), { ref: tool.ref, missing }])
  }
  // Délégué « attach » du composant : il pose la référence et le nom de l'objet rendu.
  const attach = useCallback(
    async (context: DmnAttachContext): Promise<DmnHostObject | null> => {
      const answer = await api.listCartoDecisionAttachable(spaceId, branchId, decisionKey, context.kind)
      const chosen = await new Promise<CartoDmnTool | null>((resolve) =>
        setPicking({ choices: answer.objets, admitted: { archimate: answer.archimate ?? [], types: answer.types ?? [], tous: answer.tous },
          element: context.kind, current: context.reference, resolve }),
      )
      if (!chosen) return null
      touch()
      warnIfMissing(chosen)
      return { cle: chosen.cle, type: chosen.type, nom: chosen.nom }
    },
    [spaceId, branchId, decisionKey, touch],
  )
  const relate = (warning: Warning) => {
    // La relation qui manque désigne ses extrémités par `type/CLÉ` (ticket 421832ee).
    const found = (ref: string) => summaries?.find((o) => o.ref === ref)
    const source = found(warning.missing.source)
    const target = found(warning.missing.target)
    if (source && target) setRelating({ ref: warning.ref, source, target, archimate: warning.missing.relation })
  }
  const saveProblems = problemsOf(save.error)
  // Un raccourci par bouton, comme la page d'un modèle ; un bouton grisé garde le sien, qui ne
  // fait rien, un bouton absent n'en a pas. Une décision n'a pas de fenêtre « Propriétés ».
  const attachable = canWrite && data !== undefined && !asking
  const attachLabel = detail ? t('cartoDecisionChangeDetail') : t('cartoProcessAttach')
  useShortcuts([
    { shortcut: SHORTCUTS.export, run: () => setExporting(true) },
    { shortcut: SHORTCUTS.expose, run: () => exposeControls.current?.expose() },
    { shortcut: SHORTCUTS.snapshots, run: () => exposeControls.current?.openList() },
    { shortcut: SHORTCUTS.help, run: () => window.open(wikiUrl('dmn'), '_blank', 'noopener,noreferrer') },
    { shortcut: SHORTCUTS.keys, run: () => setShowKeys(true) },
    { shortcut: SHORTCUTS.stretch, run: toggleStretch },
    { shortcut: SHORTCUTS.back, run: () => navigate(origin?.to ?? backPath) },
    ...(attachable ? [{ shortcut: SHORTCUTS.attach, enabled: !dirty, run: () => setAttaching(true) }] : []),
  ])
  const keyText = useShortcutText()
  const shortcutRows = [
    { name: t('cartoModelSave'), keys: modText('S') },
    { name: t('exportMenu'), keys: keyText(SHORTCUTS.export) },
    { name: t('snapshotExpose'), keys: keyText(SHORTCUTS.expose) },
    { name: t('snapshotListName'), keys: keyText(SHORTCUTS.snapshots) },
    { name: t('wikiHelp'), keys: keyText(SHORTCUTS.help) },
    { name: t('cartoModelStretch'), keys: keyText(SHORTCUTS.stretch) },
    { name: t('cartoBackToDecisions'), keys: keyText(SHORTCUTS.back) },
    ...(attachable ? [{ name: attachLabel, keys: keyText(SHORTCUTS.attach) }] : []),
    { name: t('shortcutsTitle'), keys: keyText(SHORTCUTS.keys) },
  ]
  return (
    <main className={stretched ? `carto-model-page carto-decision-page ${STRETCHED_CLASS}` : 'carto-model-page carto-decision-page'}>
      <div className="breadcrumb">
        {t('cartoTitle')} › <Link to={DECISIONS_TAB_PATH}>{t('cartoTabDecisions')}</Link> › {data?.name ?? decisionKey}
      </div>
      <div className="page-head">
        <div className="carto-work-head">
          <h1 className="page-title">{data?.name ?? decisionKey}</h1>
          <div className="carto-type-head">
            <span className="pill carto-key">{decisionKey}</span>
            {data?.version ? <span className="muted small">{`DMN ${data.version}`}</span> : null}
            {data?.state === 'created' ? <span className="badge carto-badge-new">{t('cartoNew')}</span> : null}
            {data?.state === 'modified' ? <span className="badge badge-warn">{t('cartoUnpublished')}</span> : null}
            {!canWrite ? <span className="badge badge-muted">{t('cartoReadOnly')}</span> : null}
            {/* Le domaine de la cartographie où elle est rangée (ticket 6de133fd). */}
            <DomainChip spaceId={spaceId} branchId={branchId} member={{ type: 'decision', id: decisionKey }} title={data?.name ?? decisionKey} canPlace={canPlace} />
            {data ? (
              detail ? (
                <span className="carto-process-detail">
                  {t('cartoDecisionDetailOf')} <Link to={cartoObjectPath(detail.ref)}>{detail.name ?? detail.key}</Link>
                </span>
              ) : (
                <span className="carto-model-warn carto-process-unattached">{t('cartoDecisionUnattached')}</span>
              )
            ) : null}
          </div>
          <AttachableTypes standard="dmn" types={accepting} />
        </div>
        {/* Les boutons en icônes, comme la page d'un modèle (Gael, 18/12/2026) : le nom
            accessible reste celui des boutons texte, l'infobulle y ajoute le raccourci. */}
        <div className="page-actions" role="toolbar" aria-label={t('cartoDecisionActions')}>
          {dirty ? <span className="carto-changed">{t('cartoModelChanged')}</span> : null}
          <WikiHelp topic="dmn" icon shortcut={keyText(SHORTCUTS.help)} />
          {/* Export (ticket 13c856d1 ; Gael, 05/12/2026 : « ok ») : ce qui est enregistré, pas les
              modifications en cours ; produit par le composant urban-dmn. La lecture suffit. */}
          <IconButton
            icon="export"
            label={t('exportMenu')}
            tooltip={withShortcut(dirty ? `${t('exportMenu')} — ${t('exportSavedOnly')}` : t('exportMenu'), keyText(SHORTCUTS.export))}
            onClick={() => setExporting(true)}
          />
          {/* Exposer sur un site tiers (ticket acbc47fe) : un cliché du graphe des décisions,
              sur la version publiée. */}
          {data ? (
            <ExposeButton
              spaceId={spaceId}
              branchId={branchId}
              genre="decisions"
              docKey={decisionKey}
              name={data.name ?? decisionKey}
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
          <BackLink to={backPath} icon={{ label: t('cartoBackToDecisions') }} shortcut={keyText(SHORTCUTS.back)}>
            {t('cartoBackToDecisions')}
          </BackLink>
          {attachable ? (
            <IconButton
              icon="attach"
              label={attachLabel}
              disabled={dirty}
              tooltip={dirty ? t('cartoProcessSaveFirst') : withShortcut(attachLabel, keyText(SHORTCUTS.attach))}
              onClick={() => setAttaching(true)}
            />
          ) : null}
          {editing ? (
            <SaveIconButton
              busy={save.isPending}
              disabled={!dirty}
              onClick={() => {
                if (commitGrid()) save.mutate()
              }}
            />
          ) : null}
        </div>
      </div>
      {showKeys ? <ShortcutsDialog rows={shortcutRows} onClose={() => setShowKeys(false)} /> : null}
      <ErrorList messages={decision.error ? errorMessages(t, decision.error) : []} />
      <ErrorList messages={content.query.error ? errorMessages(t, content.query.error) : []} />
      {/* Décision de Gael, ticket 8e1b1bc0 : dessin gardé, changement venu d'ailleurs signalé. */}
      <ChangedElsewhereNotice show={content.changedElsewhere} onReload={content.reload} />
      <ErrorList
        messages={
          save.error
            ? [
                ...errorMessages(t, save.error),
                ...saveProblems.map((p) => t(`cartoProblem_${p.code}`, { detail: p.detail, defaultValue: p.code })),
              ]
            : []
        }
      />
      {decision.isLoading ? <p className="muted">{t('loading')}</p> : null}
      {data && data.problems.length > 0 ? <Problems problems={data.problems} /> : null}
      {asking && data ? (
        <AttachDecisionPrompt
          spaceId={spaceId}
          branchId={branchId}
          decision={data}
          choices={choices}
          onContinue={() => setContinued(true)}
        />
      ) : null}
      {showEditor ? (
        <>
          <div className="carto-dmn-bar">
            <div className="curation-filters" role="group" aria-label={t('cartoDmnView')}>
              {(['schema', 'table'] as const).map((v) => {
                const noDecision = v === 'table' && decisionCount === 0
                return (
                  <button
                    key={v}
                    type="button"
                    className={`curation-chip${view === v ? ' active' : ''}`}
                    aria-pressed={view === v}
                    disabled={noDecision}
                    title={noDecision ? t('cartoDmnTableNoDecision') : undefined}
                    onClick={() => setView(v)}
                  >
                    {t(`cartoDmnView_${v}`)}
                  </button>
                )
              })}
            </div>
            {editing && data?.version && data.version !== '1.6' ? (
              <span className="muted small">{t('cartoDmnSavedAs16', { version: data.version })}</span>
            ) : null}
          </div>
          {warnings.map((w) => (
            <div key={w.ref} className="carto-model-warn carto-dmn-warning" role="status">
              <span>{missingMessage(t, w.missing)}</span>
              <button type="button" className="btn btn-sm" disabled={!summaries || !catalog.data} onClick={() => relate(w)}>
                {t('cartoBpmnCreateRelation')}
              </button>
              <IconButton
                icon="close"
                plain
                label={t('cartoDmnDismiss')}
                onClick={() => setWarnings((current) => current.filter((x) => x.ref !== w.ref))}
              />
            </div>
          ))}
          <div
            className={`carto-dmn-layout${editing ? '' : ' carto-dmn-layout-readonly'}${
              editing && toolboxCollapsed ? ' carto-dmn-toolbox-collapsed' : ''
            }${propsCollapsed ? ' carto-dmn-props-collapsed' : ''}`}
          >
            {editing ? (
              <CollapsibleSide
                side="left"
                label={t('dslToolbox')}
                collapsed={toolboxCollapsed}
                onCollapsed={setToolboxCollapsed}
              >
                <DecisionToolbox groups={toolbox.data?.groupes ?? []} disabled={!ready} onPick={place} />
              </CollapsibleSide>
            ) : null}
            {content.query.isLoading ? <p className="muted">{t('loading')}</p> : null}
            {content.opened ? (
              <DecisionEditor
                xml={content.opened.content}
                references={content.opened.references}
                styles={content.opened.styles}
                view={view}
                readOnly={!editing}
                related={related}
                onChanged={() => {
                  if (editing) touch()
                  setRevision((n) => n + 1)
                }}
                onSelection={setSelection}
                onViewChange={setView}
                onDecisionCount={setDecisionCount}
                attach={editing ? attach : undefined}
                onReady={(opened) => {
                  element.current = opened
                  setSelection([])
                  setRevision((n) => n + 1)
                  setReady(true)
                  reset()
                  setWarnings([])
                }}
              />
            ) : null}
            <CollapsibleSide
              side="right"
              label={t('dslProperties')}
              collapsed={propsCollapsed}
              onCollapsed={setPropsCollapsed}
            >
              <aside className="carto-dmn-inspector" aria-label={t('cartoDmnProps')}>
                {ready ? (
                  <DecisionInspector
                    element={element.current}
                    selection={selection}
                    revision={revision}
                    readOnly={!editing}
                    spaceId={spaceId}
                    branchId={branchId}
                    decisionKey={decisionKey}
                    commitRef={gridCommit}
                    canTag={canWrite}
                    onAttached={(tool) => {
                      touch()
                      warnIfMissing(tool)
                    }}
                  />
                ) : null}
              </aside>
            </CollapsibleSide>
          </div>
        </>
      ) : null}
      {exporting ? (
        <DiagramExportDialog
          spaceId={spaceId}
          branchId={branchId}
          kind="decisions"
          diagramKey={decisionKey}
          name={data?.name ?? decisionKey}
          onClose={() => setExporting(false)}
        />
      ) : null}
      {attaching && data ? (
        <AttachDecisionDialog
          spaceId={spaceId}
          branchId={branchId}
          decision={data}
          choices={choices}
          onClose={() => setAttaching(false)}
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
          reload={async () => (await api.listCartoDecisionAttachable(spaceId, branchId, decisionKey, picking.element)).objets}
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
      {relating && catalog.data && summaries ? (
        <RelateDialog
          spaceId={spaceId}
          branchId={branchId}
          catalog={catalog.data}
          source={relating.source}
          objects={summaries}
          initialTarget={relating.target}
          initialArchimate={relating.archimate}
          onCreated={() => {
            setWarnings((current) => current.filter((w) => w.ref !== relating.ref))
            void queryClient.invalidateQueries({ queryKey: [...summaryKey, 'outils'] })
          }}
          onClose={() => setRelating(null)}
        />
      ) : null}
    </main>
  )
}

function missingMessage(t: TFunction, missing: CartoDmnMissing) {
  const relation = KNOWN_RELATIONS.includes(missing.relation) ? missing.relation : 'other'
  return t(`cartoDmnMissing_${relation}`, { source: missing.source_name, target: missing.target_name })
}

function Problems({ problems }: { problems: CartoProblem[] }) {
  const { t } = useTranslation()
  return (
    <section className="panel carto-section" aria-label={t('cartoDecisionProblems')}>
      <h2 className="carto-detail-title">{t('cartoDecisionProblems')}</h2>
      <ul className="carto-problems">
        {problems.map((p) => (
          <li key={`${p.code}-${p.field}-${p.detail}`}>
            {t(`cartoProblem_${p.code}`, { detail: p.detail, defaultValue: p.code })}
            {p.field ? <span className="mono muted small">{` · ${p.field}`}</span> : null}
          </li>
        ))}
      </ul>
    </section>
  )
}

type Problem = { code: string; detail: string; field: string }

/** Les problèmes nommés d'un refus de l'API (référence inconnue…). */
function problemsOf(error: unknown): Problem[] {
  return error instanceof ApiRequestError && Array.isArray(error.body.error_args?.problems)
    ? (error.body.error_args.problems as Problem[])
    : []
}
