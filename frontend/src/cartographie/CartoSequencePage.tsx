import { useCallback, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { BackLink, useOrigin } from '../navigation/origin'
import { IconButton } from '../components/IconButton'
import { ShortcutsDialog } from '../components/ShortcutsDialog'
import { SHORTCUTS, modText, useShortcutText, useShortcuts, withShortcut } from '../components/shortcuts'
import type { ExposeControls } from '../snapshots/ExposeButton'
import { STRETCHED_CLASS, SaveIconButton, StretchButton, useWorkStretch } from './workStretch'
import { api } from '../apiClient'
import type { CartoProblem, CartoSequenceDetail, CartoSequenceObjectTool, CartoSequenceOrigin } from '../apiClient'
import { ApiRequestError, errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { NoBranchNote } from '../components/NoBranchNote'
import { NoSpaceNote } from '../components/NoSpaceNote'
import { WikiHelp, wikiUrl } from '../components/WikiHelp'
import { useSession } from '../hooks'
import { DIAGRAM_SEQUENCE, UPDATE, diagramKind, useKindRights, useKindRightsReady } from '../kindRights'
import { DomainChip, useCanPlace, useDomainBackPath } from './PlaceInDomain'
import { useWorkspace } from '../workspace'
import { useOpenedDocument } from '../search/recents'
import { UnsavedProvider, useSaveShortcut, useUnsaved } from '../referentiels/unsaved'
import { longDate } from './dates'
import { cartoObjectPath } from './ObjectsTab'
import { AttachSequenceDialog } from './SequenceDialogs'
import { AttachableTypes, detailChoices, useTypesAccepting } from './detailStandards'
import { SplitPane } from '../components/SplitPane'
import { SequenceEditor } from './SequenceEditor'
import type { SequenceView } from './SequenceEditor'
import { SequenceInspector } from './SequenceInspector'
import {
  SequenceLinkedObjects,
  asReference,
  foundReferences,
  referencesOf,
  targetOf,
  withReference,
} from './SequenceLinks'
import { SequenceToolbox } from './SequenceToolbox'
import { SequenceAutonumber } from './SequenceAutonumber'
import { DiagramExportDialog } from './DiagramExport'
import { DiagramPropertiesDialog, useDiagramDescription } from './DiagramProperties'
import { DiagramTagsSection } from './DiagramTagsSection'
import { ExposeButton } from '../snapshots/ExposeButton'
import { cartoSequenceContentQuery, sequenceOpening, sequenceServerReferences } from './diagramQueries'
import { useEditorContent, useEditorDirty } from './editorContent'
import { ChangedElsewhereNotice } from './ChangedElsewhereNotice'
import { useRelatedNames } from './relatedNames'
import { relationStylesOf } from './relationStyles'
import { SEQUENCES_TAB_PATH, SEQUENCE_INVALIDATED, cartoSequencePath } from './SequencesTab'
import { SEQUENCE_GAP_KEY, participantAlias, sequenceErrorOf } from './urbanSequence'
import { SequenceGapField } from './SequenceGap'
import type { IconChoice } from './SequenceIconField'
import type {
  SequenceAutonumber as Autonumber,
  SequenceBlockType,
  SequenceElement,
  SequenceItem,
  SequenceModel,
  SequenceObjectReference,
  SequencePatch,
} from './urbanSequence'
import { useSpaceCapabilities } from '../spaceCapabilities'

// Page d'un diagramme de séquence (on y arrive par « Ouvrir », par la création, par
// l'import ou par « Ouvrir le détail séquence » de la fiche d'un objet ; epic
// « Cartographie — diagrammes de séquence »), sur le modèle de celle d'une décision :
// en-tête (nom, clé, objet détaillé, état), rattacher / détacher, supprimer, problèmes
// trouvés à la lecture, puis l'éditeur `urban-sequence` en pleine fenêtre. À gauche la
// boîte à outils d'Ossie (celle du composant est masquée) : participants, messages, notes,
// blocs autour de la sélection, et tous les objets de l'espace (un clic ajoute un
// participant qui représente l'objet, sa `reference` posée). Un message tracé au dessin
// (d'un participant à un autre) est sélectionné aussitôt par le composant : la grille le
// montre. À droite le panneau de propriétés d'Ossie (la fenêtre intégrée du composant est
// empêchée) : l'élément sélectionné dans la property grid, ses modifications renvoyées au
// composant ; le lien d'un participant (objet) ou d'un message (relation Flux) s'y pose et
// s'y retire comme `reference` de son entrée d'annexe (ticket 481c0dc1), le composant en
// dessine le marqueur ; sans sélection, la séquence, ses
// fichiers et ses objets liés (`diagram.references`, ticket d5c307a2 : ajoutés et retirés
// par `updateDiagram`). « Enregistrer » (et Ctrl+S) envoie ce que rend le composant (`getSource()`) ;
// le serveur contrôle la séquence avant de l'écrire ; une garde en quittant l'écran. Sans
// le droit « Cartographie : modifier » : le même éditeur en lecture seule, sans boîte à
// outils, sans enregistrement ni action d'écriture.
// Icônes et écart entre participants (epic 35d47731) : le catalogue d'icônes de l'espace et
// l'écart effectif arrivent avec le contenu ; l'éditeur, la section « Icône » du panneau, les
// exports et les clichés les reçoivent de la même lecture. L'écart propre à la séquence se
// règle dans ses propriétés (rien de sélectionné) : il est tenu par la page, comme la
// description, et n'est écrit dans l'annexe (clé `participant_gap` à sa racine) qu'à
// « Enregistrer », s'il a été changé.

const EDITOR_ID = 'carto-sequence'
// Clés de la racine de l'annexe propres à Ossie, écrites par la création, l'import et le
// rattachement : elles ne partent pas avec l'enregistrement de l'éditeur, le serveur garde
// celles de l'annexe actuelle (un rattachement fait pendant l'édition n'est pas défait).
// `origine` : le diagramme de raw d'une séquence importée depuis raw (ticket 4ddec033).
// `diagram` (les objets liés, ticket d5c307a2) n'en est pas : il part avec l'annexe.
// `cliches` : les pointeurs des clichés exposés (ticket f67dbc4b), écrits par les clichés seuls.
// `description` (ticket 000d3a27) : envoyée à part, seulement quand elle a été changée ici.
const SERVER_KEYS = ['nom', 'description', 'detaille', 'origine', 'cliches']

/** La vue d'un diagramme collecté dans l'explorateur raw (page Sources, onglet raw). */
function rawDiagramHref(origin: CartoSequenceOrigin): string {
  return `/sources?${new URLSearchParams({ tab: 'raw', source: origin.source, open: origin.path }).toString()}`
}

export function CartoSequencePage() {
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
      <SequenceScreen key={key} spaceId={ws.spaceId} branchId={ws.branchId} sequenceKey={key} />
    </UnsavedProvider>
  )
}

const EMPTY_MODEL: SequenceModel = { autonumber: false, participants: [], items: [], extend: {} }

function SequenceScreen({ spaceId, branchId, sequenceKey }: { spaceId: string; branchId: string; sequenceKey: string }) {
  const { t } = useTranslation()
  // La recherche du diagramme trouve aussi un objet par le nom d'un objet relié.
  const related = useRelatedNames(spaceId, branchId)
  // Le style du trait des messages liés à une relation, par type (ticket e64d1d6b) : la même
  // table que pour les modèles ArchiMate, tirée de la liste des types (même requête, même
  // cache ; la fiche d'un type l'invalide à l'enregistrement).
  const types = useQuery({
    queryKey: ['carto-types', spaceId, branchId],
    queryFn: () => api.listCartoTypes(spaceId, branchId),
  })
  const referenceStyles = useMemo(() => relationStylesOf(types.data?.types), [types.data])
  const session = useSession()
  // « Modifier » sur Diagramme de séquence (ticket 6aee9bd6) ; sans réglage,
  // `cartographie:write`.
  const canWrite = useKindRights(spaceId)(diagramKind(DIAGRAM_SEQUENCE), UPDATE)
  // Ranger dans un domaine (ticket 6de133fd) : en plus, `cartographie:write`, comme au serveur.
  const canPlace = useCanPlace(spaceId, DIAGRAM_SEQUENCE)
  // Le retour mène au domaine où l'élément est rangé (Gael, 18/12/2026).
  const backPath = useDomainBackPath(spaceId, branchId, { type: 'sequence', id: sequenceKey }, SEQUENCES_TAB_PATH)
  const rightsReady = useKindRightsReady(spaceId)
  const canReadRaw = useSpaceCapabilities(spaceId).can('sources:read')
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const origin = useOrigin()
  const element = useRef<SequenceElement | null>(null)
  // La modification renvoyée au composant : `apply` de la dernière sélection.
  const applyRef = useRef<((id: string, patch: SequencePatch) => void) | null>(null)
  const [attaching, setAttaching] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [editingProperties, setEditingProperties] = useState(false)
  // Plein écran de travail et raccourcis, comme la page d'un modèle (Gael, 18/12/2026). Le
  // composant urban-sequence suit seul la taille de sa zone : rien à recalculer.
  const { stretched, toggle: toggleStretch } = useWorkStretch()
  const [showKeys, setShowKeys] = useState(false)
  const exposeControls = useRef<ExposeControls | null>(null)
  const { dirty, touch, mark, settle, reset } = useEditorDirty()
  const [view, setView] = useState<SequenceView>('diagram')
  const [selection, setSelection] = useState<SequenceItem[]>([])
  const [model, setModel] = useState<SequenceModel>(EMPTY_MODEL)
  const [actionError, setActionError] = useState<string | null>(null)
  // L'éditeur est ouvert (la boîte à outils agit dedans).
  const [ready, setReady] = useState(false)
  const summaryKey = ['carto-sequence', spaceId, branchId, sequenceKey]
  const sequence = useQuery({
    queryKey: summaryKey,
    queryFn: () => api.getCartoSequence(spaceId, branchId, sequenceKey),
  })
  const data = sequence.data
  useOpenedDocument(
    spaceId,
    data ? { documentType: 'sequence', name: data.name || sequenceKey, url: cartoSequencePath(sequenceKey) } : null,
  )
  const detail = data?.detail_of ?? null
  const description = useDiagramDescription(data?.description)
  // L'éditeur s'ouvre pour tous ; il ne modifie que pour qui a le droit d'écrire. Le droit
  // n'est connu qu'avec la session et les droits par genre : sans les attendre, l'éditeur
  // serait monté en lecture seule, puis recréé.
  const showEditor = session.data !== undefined && rightsReady && data !== undefined
  const editing = canWrite && showEditor
  // Hors de la clé de la séquence : un rattachement ne relit pas le contenu (lecture
  // partagée avec le volet de la Documentation, ticket 47ee3580). L'éditeur reçoit
  // `opened`, jamais la lecture elle-même : une relecture de l'écran ne le recrée pas tant
  // qu'il porte des modifications non enregistrées (ticket 8e1b1bc0).
  const content = useEditorContent(
    { ...cartoSequenceContentQuery(spaceId, branchId, sequenceKey), enabled: showEditor },
    dirty,
  )
  const opened = content.opened
  // Les références trouvées par le serveur (noms à jour, introuvables) : objets liés au
  // diagramme et liens des participants et des messages (ticket 481c0dc1). L'annexe ouverte
  // avec ces noms : l'éditeur les applique (la source du nom est l'objet Ossie), le marqueur
  // du composant les montre.
  const current = useMemo(() => sequenceServerReferences(opened), [opened])
  const found = useMemo(() => foundReferences(current), [current])
  const opening = useMemo(() => sequenceOpening(opened, current), [opened, current])
  const icons = opened?.icons
  const iconChoices = useMemo<IconChoice[]>(
    () => Object.entries(icons ?? {}).map(([name, svg]) => ({ name, svg })).sort((a, b) => a.name.localeCompare(b.name)),
    [icons],
  )
  // L'écart propre à la séquence, changé ici et pas encore enregistré (undefined : pas
  // touché ; null : retiré). Il vaut pour le contenu ouvert : un autre contenu passé à
  // l'éditeur (rechargement) le remet à zéro.
  const [gapEdit, setGapEdit] = useState<{ opened: unknown; value: number | null } | null>(null)
  const gapDraft = gapEdit && gapEdit.opened === opened ? gapEdit.value : undefined
  const gap = opened?.participant_gap
  const spaceGap = gap ? (gap.space ?? gap.default) : undefined
  const participantGap = gapDraft === undefined ? gap?.value : (gapDraft ?? spaceGap)
  const tools = useQuery({
    queryKey: [...summaryKey, 'outils'],
    queryFn: () => api.getCartoSequenceToolbox(spaceId, branchId, sequenceKey),
    enabled: editing,
  })
  const objects = useQuery({
    queryKey: ['carto-objects', spaceId, branchId],
    queryFn: () => api.listCartoObjects(spaceId, branchId),
    enabled: canWrite,
  })
  // Une séquence ne détaille qu'un objet dont le type se détaille en séquence.
  const choices = detailChoices(objects.data?.objects ?? [], 'sequence')
  // Les types auxquels une séquence peut se rattacher, en tête (ticket 2e089666).
  const accepting = useTypesAccepting(spaceId, branchId, 'sequence')
  const invalidate = () =>
    Promise.all(SEQUENCE_INVALIDATED.map((k) => queryClient.invalidateQueries({ queryKey: [k] })))
  const detach = useMutation({
    mutationFn: () => api.attachCartoSequence(spaceId, branchId, sequenceKey, null),
    onSuccess: () => invalidate(),
  })
  const save = useMutation({
    // Avant de lire le diagramme : ce qui est modifié ensuite n'est pas dans l'envoi, et
    // l'écran reste « modifié » au retour (ticket 8ec42b4f).
    onMutate: () => mark(),
    mutationFn: async () => {
      if (!element.current) throw new Error('éditeur absent')
      const source = element.current.getSource()
      const extend: Record<string, unknown> = { ...source.extend }
      for (const kept of SERVER_KEYS) delete extend[kept]
      // L'écart changé dans les propriétés de la séquence ; vide : la clé disparaît.
      if (gapDraft === null) delete extend[SEQUENCE_GAP_KEY]
      else if (gapDraft !== undefined) extend[SEQUENCE_GAP_KEY] = gapDraft
      const sentDescription = description.pending
      await api.saveCartoSequence(spaceId, branchId, sequenceKey, { mermaid: source.mermaid, extend, description: sentDescription })
      return sentDescription
    },
    onSuccess: async (sentDescription, _variables, sentAt) => {
      settle(sentAt)
      // Le contenu est relu sans recharger l'éditeur, qui garde le modèle enregistré
      // (`content.saved`, ticket 8e1b1bc0) : laissé à sa valeur d'avant, le cache faisait
      // recréer l'éditeur à la première relecture de l'écran, modèle en cours perdu.
      await Promise.all([
        content.saved(),
        queryClient.invalidateQueries({ queryKey: summaryKey, exact: true }),
        ...['carto-sequences', 'carto-object', 'draft', 'draftChanges'].map((k) =>
          queryClient.invalidateQueries({ queryKey: [k] }),
        ),
      ])
      description.sent(sentDescription)
    },
  })
  const name =data?.name ?? sequenceKey
  const release = useUnsaved(EDITOR_ID, { label: name, dirty: editing && dirty, saveable: true }, () => save.mutateAsync())
  useSaveShortcut(() => EDITOR_ID)
  const remove = useMutation({
    mutationFn: () => api.deleteCartoSequence(spaceId, branchId, sequenceKey),
    onSuccess: async () => {
      // La séquence n'existe plus : on ne la relit pas, on revient à la liste.
      reset()
      release()
      queryClient.removeQueries({ queryKey: summaryKey })
      await Promise.all(
        ['carto-sequences', 'carto-object', 'draft', 'draftChanges'].map((k) =>
          queryClient.invalidateQueries({ queryKey: [k] }),
        ),
      )
      navigate(SEQUENCES_TAB_PATH)
    },
  })

  // Le modèle et la sélection relus dans le composant (après une modification, quelle
  // qu'en soit l'origine : boîte à outils, panneau, dessin, texte Mermaid).
  const refresh = useCallback(() => {
    const editor = element.current
    if (!editor) return
    setModel(editor.getModel())
    setSelection(editor.getSelection())
  }, [])
  const apply = useCallback(
    (id: string, patch: SequencePatch) => {
      setActionError(null)
      try {
        if (applyRef.current) applyRef.current(id, patch)
        else element.current?.update(id, patch)
      } catch (e) {
        setActionError(actionMessage(t, e))
      }
    },
    [t],
  )
  /** Une action de la boîte à outils ou du panneau, sur le dessin. */
  const act = (run: (editor: SequenceElement) => void) => {
    const editor = element.current
    if (!editor) return
    setActionError(null)
    try {
      // Le dessin d'abord : un texte Mermaid en cours de saisie est pris en compte avant.
      if (editor.view !== 'diagram') editor.view = 'diagram'
      setView('diagram')
      run(editor)
    } catch (e) {
      setActionError(actionMessage(t, e))
    }
    refresh()
  }
  const taken = (editor: SequenceElement) => {
    const current = editor.getModel()
    return new Set([...current.participants.map((p) => p.id), ...current.items.map((i) => i.id)])
  }
  // Le participant d'un objet porte sa référence dès sa création (marqueur du composant), et
  // l'icône associée au type de l'objet s'il en a une (feature 23c300db).
  const addObject = (tool: CartoSequenceObjectTool) =>
    act((editor) => {
      const alias = participantAlias(tool.key, taken(editor))
      editor.insertParticipant({ id: alias, label: tool.name, type: 'participant' })
      const reference = { cle: tool.key, type: tool.type, nom: tool.name }
      editor.update(alias, { extend: tool.sequence_icon ? { reference, icon: tool.sequence_icon } : { reference } })
    })
  const addParticipant = (type: 'participant' | 'actor') =>
    act((editor) => {
      const used = taken(editor)
      let n = 1
      while (used.has(`P${n}`)) n += 1
      const label = t(type === 'actor' ? 'cartoSeqNewActor' : 'cartoSeqNewParticipant', { n })
      editor.insertParticipant({ id: `P${n}`, label, type })
    })
  // Un message ou une note se place après l'élément sélectionné (sinon à la fin).
  const after = (editor: SequenceElement) => {
    const ids = new Set(editor.getModel().items.map((i) => i.id))
    return [...selection].reverse().find((i) => i.kind !== 'participant' && ids.has(i.id))?.id
  }
  const addMessage = (from: string, to: string) =>
    act((editor) =>
      editor.insertMessage({ from, to, label: t('cartoSeqNewMessage'), arrow: 'solid-arrow', after: after(editor) }),
    )
  const addNote = () =>
    act((editor) => {
      const current = editor.getModel()
      const picked = selection.filter((i) => i.kind === 'participant').map((i) => i.id).slice(0, 2)
      const message = selection.find((i) => i.kind === 'message')
      const over = picked.length > 0 ? picked : message?.kind === 'message' ? [message.from] : [current.participants[0]?.id]
      const participants = over.filter((id): id is string => Boolean(id))
      if (participants.length === 0) return
      editor.insertNote({
        position: participants.length > 1 ? 'over' : 'right',
        participants,
        text: t('cartoSeqNewNote'),
        after: after(editor),
      })
    })
  /** Un changement des objets liés au diagramme entier (`updateDiagram`) : le composant
   *  émet `urban-sequence-change`, la page est marquée « modifiée ». Le Mermaid ne change
   *  pas : la vue reste celle choisie. */
  const changeDiagram = (change: (entries: unknown[]) => unknown[] | null) => {
    const editor = element.current
    if (!editor) return
    const next = change(referencesOf(editor.getModel().extend))
    if (next === null) return // rien ne change (objet déjà lié)
    setActionError(null)
    try {
      // La liste vide disparaît : `null` retire la clé, l'entrée `diagram` vide aussi.
      editor.updateDiagram({ extend: { references: next.length > 0 ? next : null } })
    } catch (e) {
      setActionError(actionMessage(t, e))
    }
    refresh()
  }
  // Le Mermaid change (ligne `autonumber`) : par `act`, qui revient d'abord au dessin.
  const setAutonumber = (value: Autonumber) => act((editor) => editor.setAutonumber(value))
  const linkObject = (tool: CartoSequenceObjectTool) =>
    changeDiagram((entries) => withReference(entries, { cle: tool.key, type: tool.type, nom: tool.name }, found))
  const unlinkObject = (index: number) => changeDiagram((entries) => entries.filter((_, i) => i !== index))
  const wrap = (type: SequenceBlockType) =>
    act((editor) => {
      // Dans l'ordre du diagramme : le composant n'encadre qu'une suite continue.
      const order = editor.getModel().items.map((i) => i.id)
      const ids = selection
        .filter((i) => i.kind !== 'participant')
        .map((i) => i.id)
        .sort((a, b) => order.indexOf(a) - order.indexOf(b))
      if (ids.length > 0) editor.wrap(ids, type, '')
    })

  const saveProblems = problemsOf(save.error)
  // Les objets déjà représentés par un participant (`reference`).
  const placed = new Set(
    model.participants
      .map((p) => asReference(p.extend?.reference))
      .filter((r): r is SequenceObjectReference => r !== null)
      .map((r) => targetOf(r, found)),
  )
  const messagesCount = model.items.filter((i) => i.kind === 'message').length
  // Un raccourci par bouton, comme la page d'un modèle (un seul écouteur, retiré au démontage) ;
  // un bouton absent n'a pas de liaison.
  const attachable = canWrite && data !== undefined
  useShortcuts([
    { shortcut: SHORTCUTS.properties, enabled: Boolean(data), run: () => setEditingProperties(true) },
    { shortcut: SHORTCUTS.export, enabled: Boolean(data), run: () => setExporting(true) },
    { shortcut: SHORTCUTS.expose, run: () => exposeControls.current?.expose() },
    { shortcut: SHORTCUTS.snapshots, run: () => exposeControls.current?.openList() },
    { shortcut: SHORTCUTS.help, run: () => window.open(wikiUrl('cartoSequences'), '_blank', 'noopener,noreferrer') },
    { shortcut: SHORTCUTS.keys, run: () => setShowKeys(true) },
    { shortcut: SHORTCUTS.stretch, run: toggleStretch },
    { shortcut: SHORTCUTS.back, run: () => navigate(origin?.to ?? backPath) },
    ...(attachable ? [{ shortcut: SHORTCUTS.attach, run: () => setAttaching(true) }] : []),
  ])
  const keyText = useShortcutText()
  const attachLabel = detail ? t('cartoDecisionChangeDetail') : t('cartoProcessAttach')
  const shortcutRows = [
    { name: t('cartoModelSave'), keys: modText('S') },
    { name: t('cartoModelProperties'), keys: keyText(SHORTCUTS.properties) },
    { name: t('exportMenu'), keys: keyText(SHORTCUTS.export) },
    { name: t('snapshotExpose'), keys: keyText(SHORTCUTS.expose) },
    { name: t('snapshotListName'), keys: keyText(SHORTCUTS.snapshots) },
    { name: t('wikiHelp'), keys: keyText(SHORTCUTS.help) },
    { name: t('cartoModelStretch'), keys: keyText(SHORTCUTS.stretch) },
    { name: t('cartoBackToSequences'), keys: keyText(SHORTCUTS.back) },
    ...(attachable ? [{ name: attachLabel, keys: keyText(SHORTCUTS.attach) }] : []),
    { name: t('shortcutsTitle'), keys: keyText(SHORTCUTS.keys) },
  ]
  return (
    <main className={stretched ? `carto-model-page carto-sequence-page ${STRETCHED_CLASS}` : 'carto-model-page carto-sequence-page'}>
      <div className="breadcrumb">
        {t('cartoTitle')} › <Link to={SEQUENCES_TAB_PATH}>{t('cartoTabSequences')}</Link> › {name}
      </div>
      <div className="page-head">
        <div className="carto-work-head">
          <h1 className="page-title">{name}</h1>
          <div className="carto-type-head">
            <span className="pill carto-key">{sequenceKey}</span>
            {data?.state === 'created' ? <span className="badge carto-badge-new">{t('cartoNew')}</span> : null}
            {data?.state === 'modified' ? <span className="badge badge-warn">{t('cartoUnpublished')}</span> : null}
            {!canWrite ? <span className="badge badge-muted">{t('cartoReadOnly')}</span> : null}
            {/* Le domaine de la cartographie où elle est rangée (ticket 6de133fd). */}
            <DomainChip spaceId={spaceId} branchId={branchId} member={{ type: 'sequence', id: sequenceKey }} title={name} canPlace={canPlace} />
            {data ? (
              detail ? (
                <span className="carto-process-detail">
                  {t('cartoDecisionDetailOf')} <Link to={cartoObjectPath(detail.ref)}>{detail.name ?? detail.key}</Link>
                </span>
              ) : (
                <span className="carto-model-warn carto-process-unattached">{t('cartoSequenceUnattached')}</span>
              )
            ) : null}
          </div>
          {/* Une copie d'un diagramme de raw : son origine, à titre d'information. */}
          {data?.origin ? (
            <p className="muted small carto-seq-origin">
              {t('cartoSequenceOrigin', { source: data.origin.source, path: data.origin.path })}
              {canReadRaw ? (
                <>
                  {' · '}
                  <Link to={rawDiagramHref(data.origin)}>{t('cartoSequenceOriginOpen')}</Link>
                </>
              ) : null}
            </p>
          ) : null}
          <AttachableTypes standard="sequence" types={accepting} />
        </div>
        {/* Les boutons en icônes, comme la page d'un modèle (Gael, 18/12/2026) : le nom
            accessible reste celui des boutons texte, l'infobulle y ajoute le raccourci. */}
        <div className="page-actions" role="toolbar" aria-label={t('cartoSequenceActions')}>
          {editing && dirty ? <span className="carto-changed">{t('cartoModelChanged')}</span> : null}
          <WikiHelp topic="cartoSequences" icon shortcut={keyText(SHORTCUTS.help)} />
          {data ? (
            <IconButton
              icon="properties"
              label={t('cartoModelProperties')}
              tooltip={withShortcut(t('cartoModelProperties'), keyText(SHORTCUTS.properties))}
              onClick={() => setEditingProperties(true)}
            />
          ) : null}
          {/* Export (ticket d4cf683f) : ce qui est enregistré, pas les modifications en cours. */}
          {data ? (
            <IconButton
              icon="export"
              label={t('exportMenu')}
              tooltip={withShortcut(editing && dirty ? `${t('exportMenu')} — ${t('exportSavedOnly')}` : t('exportMenu'), keyText(SHORTCUTS.export))}
              onClick={() => setExporting(true)}
            />
          ) : null}
          {/* Exposer sur un site tiers (ticket f67dbc4b) : un cliché de la version publiée. */}
          {data ? (
            <ExposeButton
              spaceId={spaceId}
              branchId={branchId}
              genre="sequences"
              docKey={sequenceKey}
              name={name}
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
          <BackLink to={backPath} icon={{ label: t('cartoBackToSequences') }} shortcut={keyText(SHORTCUTS.back)}>
            {t('cartoBackToSequences')}
          </BackLink>
          {attachable ? (
            <>
              <IconButton
                icon="attach"
                label={attachLabel}
                tooltip={withShortcut(attachLabel, keyText(SHORTCUTS.attach))}
                onClick={() => setAttaching(true)}
              />
              {detail ? (
                <IconButton
                  icon="detach"
                  label={detach.isPending ? t('cartoSequenceDetachBusy') : t('cartoSequenceDetach')}
                  aria-busy={detach.isPending}
                  disabled={detach.isPending}
                  onClick={() => detach.mutate()}
                />
              ) : null}
              <DeleteSequence busy={remove.isPending} onDelete={() => remove.mutate()} />
            </>
          ) : null}
          {editing ? <SaveIconButton busy={save.isPending} disabled={!dirty} onClick={() => save.mutate()} /> : null}
        </div>
      </div>
      {showKeys ? <ShortcutsDialog rows={shortcutRows} onClose={() => setShowKeys(false)} /> : null}
      <ErrorList
        messages={[sequence.error, content.query.error, detach.error, remove.error].flatMap((e) => (e ? errorMessages(t, e) : []))}
      />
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
      <ErrorList messages={actionError ? [actionError] : []} />
      {sequence.isLoading ? <p className="muted">{t('loading')}</p> : null}
      {data && data.problems.length > 0 ? <Problems problems={data.problems} /> : null}
      {showEditor ? (
        <>
          <div className="carto-dmn-bar">
            <div className="curation-filters" role="group" aria-label={t('cartoSeqView')}>
              {(['diagram', 'source'] as const).map((v) => (
                <button
                  key={v}
                  type="button"
                  className={`curation-chip${view === v ? ' active' : ''}`}
                  aria-pressed={view === v}
                  onClick={() => setView(v)}
                >
                  {t(`cartoSeqView_${v}`)}
                </button>
              ))}
            </div>
          </div>
          {/* Barres de séparation (Gael : « le diagramme juste séparé de la boîte à outils
              de gauche avec une splitbar pour resizer, et une autre sur la séparation avec la
              propertyGrid ») : deux SplitPane imbriqués, largeurs retenues par personne. */}
          {(() => {
            const centre = (
              <SplitPane
                id="carto-sequence-inspector"
                defaultRatio={0.78}
                collapsible="right"
                collapseLabel={t('dslProperties')}
                className="carto-seq-split"
                left={
                  <div className="carto-seq-main">
                    {content.query.isLoading ? <p className="muted">{t('loading')}</p> : null}
                    {opened ? (
                      <SequenceEditor
                        mermaid={opened.mermaid}
                        extend={opening}
                        view={view}
                        readOnly={!editing}
                        related={related}
                        referenceStyles={referenceStyles}
                        icons={icons}
                        participantGap={participantGap}
                        onChanged={() => {
                          if (editing) touch()
                          refresh()
                        }}
                        onSelect={(selected) => {
                          applyRef.current = selected.apply
                          setSelection(selected.items)
                          if (element.current) setModel(element.current.getModel())
                        }}
                        onReady={(opened) => {
                          element.current = opened
                          applyRef.current = null
                          setReady(true)
                          reset()
                          setSelection([])
                          setModel(opened.getModel())
                        }}
                      />
                    ) : null}
                  </div>
                }
                right={
                  <aside className="carto-seq-inspector" aria-label={t('cartoSeqInspector')}>
                    <SequenceInspector
                      selection={selection}
                      participants={model.participants}
                      tools={tools.data}
                      references={opened?.references ?? []}
                      found={found}
                      icons={iconChoices}
                      readOnly={!editing}
                      summary={
                        data ? (
                          <SequenceSummary
                            sequence={data}
                            participants={model.participants.length}
                            messages={messagesCount}
                            settings={
                              <>
                                <SequenceAutonumber
                                  value={model.autonumber}
                                  readOnly={!editing}
                                  disabled={!ready}
                                  onChange={setAutonumber}
                                />
                                {gap ? (
                                  <SequenceGapField
                                    value={gapDraft === undefined ? gap.own : gapDraft}
                                    placeholder={spaceGap ?? gap.default}
                                    max={gap.max}
                                    readOnly={!editing}
                                    disabled={!ready}
                                    hint={t(gap.space === null ? 'cartoSeqGapHintDefault' : 'cartoSeqGapHintSpace', {
                                      value: spaceGap,
                                    })}
                                    onChange={(value) => {
                                      setGapEdit({ opened, value })
                                      touch()
                                    }}
                                  />
                                ) : null}
                              </>
                            }
                          >
                            <SequenceLinkedObjects
                              entries={referencesOf(model.extend)}
                              found={found}
                              objects={tools.data?.objets}
                              readOnly={!editing}
                              disabled={!ready}
                              onAdd={linkObject}
                              onRemove={unlinkObject}
                            />
                          </SequenceSummary>
                        ) : null
                      }
                      onApply={apply}
                      onAddBranch={(id) => act((editor) => editor.addBranch(id, ''))}
                      onUnwrap={(id) => act((editor) => editor.unwrap(id))}
                      onRemove={(id) => act((editor) => editor.remove([id]))}
                    />
                  </aside>
                }
              />
            )
            if (!editing) return centre
            return (
              <SplitPane
                id="carto-sequence-toolbox"
                defaultRatio={0.17}
                collapsible="left"
                collapseLabel={t('dslToolbox')}
                className="carto-seq-split"
                left={
                  <SequenceToolbox
                    objects={tools.data?.objets ?? []}
                    participants={model.participants}
                    selection={selection}
                    placed={placed}
                    disabled={!ready}
                    onAddObject={addObject}
                    onAddParticipant={addParticipant}
                    onAddMessage={addMessage}
                    onAddNote={addNote}
                    onWrap={wrap}
                  />
                }
                right={centre}
              />
            )
          })()}
        </>
      ) : null}
      {attaching && data ? (
        <AttachSequenceDialog
          spaceId={spaceId}
          branchId={branchId}
          sequence={data}
          choices={choices}
          onClose={() => setAttaching(false)}
        />
      ) : null}
      {editingProperties ? (
        <DiagramPropertiesDialog
          title={t('cartoSequencePropertiesTitle')}
          description={description.value}
          readOnly={!editing}
          onApply={(value) => {
            description.apply(value)
            touch()
            setEditingProperties(false)
          }}
          onClose={() => setEditingProperties(false)}
        >
          <DiagramTagsSection spaceId={spaceId} branchId={branchId} diagram={{ kind: 'sequences', key: sequenceKey }} readOnly={!canWrite} />
        </DiagramPropertiesDialog>
      ) : null}
      {exporting ? (
        <DiagramExportDialog
          spaceId={spaceId}
          branchId={branchId}
          kind="sequences"
          diagramKey={sequenceKey}
          name={name}
          onClose={() => setExporting(false)}
        />
      ) : null}
    </main>
  )
}

/** Le message d'une action refusée par le composant (sélection non continue…). */
function actionMessage(t: TFunction, error: unknown): string {
  const { code, message } = sequenceErrorOf(error)
  return t(`cartoSeqActionError_${code || 'other'}`, { defaultValue: t('cartoSeqActionError', { message }) })
}

function DeleteSequence({ busy, onDelete }: { busy: boolean; onDelete: () => void }) {
  const { t } = useTranslation()
  const [confirming, setConfirming] = useState(false)
  if (confirming) {
    return (
      <>
        <BusyButton type="button" className="btn btn-danger" busy={busy} busyText={t('cartoDeleteBusy')} onClick={onDelete}>
          {t('cartoDeleteModelYes')}
        </BusyButton>
        <button type="button" className="btn" onClick={() => setConfirming(false)}>
          {t('cancelEdit')}
        </button>
      </>
    )
  }
  // En icône, comme les autres boutons de l'en-tête ; la confirmation reste en toutes lettres.
  return <IconButton icon="delete" label={t('cartoDeleteSequence')} onClick={() => setConfirming(true)} />
}

/** Sans sélection, le panneau montre la séquence : ce qu'elle compte, ses réglages
 * (`settings`), ses deux fichiers, les dates de publication, puis ses objets liés (`children`). */
function SequenceSummary({
  sequence,
  participants,
  messages,
  settings,
  children,
}: {
  sequence: CartoSequenceDetail
  participants: number
  messages: number
  settings?: ReactNode
  children?: ReactNode
}) {
  const { t, i18n } = useTranslation()
  const dates = sequence.dates
  return (
    <section className="stack pg-inspector-panel" aria-label={t('cartoSeqSummary')}>
      <div className="pg-head">
        <h3 className="pg-head-title">{t('cartoSeqSummary')}</h3>
        <p className="pg-head-doc">{t('cartoSeqNothing')}</p>
      </div>
      <div className="carto-chips">
        <span className="carto-prop-chip">{t('cartoSequenceParticipantsCount', { count: participants })}</span>
        <span className="carto-prop-chip">{t('cartoSequenceMessagesCount', { count: messages })}</span>
      </div>
      {settings}
      <dl className="carto-file-list">
        <dt>{t('cartoFile')}</dt>
        <dd className="mono">{sequence.path}</dd>
        <dt>{t('cartoSequenceAnnex')}</dt>
        <dd className="mono">
          {sequence.annex_path}
          {sequence.annex === null ? <span className="muted small">{` · ${t('cartoSequenceAnnexNone')}`}</span> : null}
        </dd>
        {dates ? (
          <>
            <dt>{t('cartoCreated')}</dt>
            <dd>{t('cartoDateBy', { date: longDate(dates.created_at, i18n.resolvedLanguage), author: dates.created_by })}</dd>
            <dt>{t('cartoModified')}</dt>
            <dd>{t('cartoDateBy', { date: longDate(dates.updated_at, i18n.resolvedLanguage), author: dates.updated_by })}</dd>
          </>
        ) : (
          <>
            <dt>{t('cartoCreated')}</dt>
            <dd className="muted">{t('cartoNotPublished')}</dd>
          </>
        )}
      </dl>
      {children}
    </section>
  )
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
