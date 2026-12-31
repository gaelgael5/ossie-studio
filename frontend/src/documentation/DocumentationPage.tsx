import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { DocumentationDocument, DocumentationNature } from '../apiClient'
import { ErrorList } from '../components/ErrorList'
import { NoBranchNote } from '../components/NoBranchNote'
import { NoSpaceNote } from '../components/NoSpaceNote'
import { SplitPane } from '../components/SplitPane'
import { errorMessages } from '../errors'
import { OriginBack } from '../navigation/origin'
import { UnsavedProvider, useSwitchGuard } from '../referentiels/unsaved'
import { useWorkspace } from '../workspace'
import { ContractDocumentPane } from './ContractDocumentPane'
import { DirectoryPane } from './DirectoryPane'
import { DocumentPane, problemText } from './DocumentPane'
import { DocumentationTree, rowKey } from './DocumentationTree'
import { NatureIcon } from './NatureIcon'
import {
  DeleteDirectoryDialog,
  DeleteDocumentDialog,
  EditLinkDialog,
  MoveDocumentDialog,
  NewDirectoryDialog,
  NewDocumentDialog,
  RenameDirectoryDialog,
} from './dialogs'
import { DOCUMENTATION_QUERY } from './paths'
import { ThemeEntryPane } from './ThemeEntryPane'
import { NATURES, ancestorsOf, buildTree, findDirectoryNode, hasFilter, matchesFilters, nearestDirectory, parentOf } from './tree'
import { useDocumentationView } from './view'
import { contractEntries, countsAsDocument, isVirtualId, referencedDocumentId, themeEntries } from './virtual'
import { useSpaceCapabilities } from '../spaceCapabilities'

// Espace « Documentation » (epic 7609b4d5, ticket ecd59686). Gael, 04/12/2026 : « Nous
// allons ajouter un espace documentation dans les menus principaux. Dedans on aura la
// possibilité sur la gauche de voir l'arborescence des répertoires et les documents. »
// À gauche, l'arborescence de `documentation/` et ses filtres (nature, texte) ; à droite,
// le document ouvert ou le contenu du répertoire choisi. La vue (sélection, filtres,
// répertoires repliés) est portée par l'URL : un lien partagé la retrouve.
// Les contrats documentés s'y ajoutent en répertoires virtuels (ticket cdebc9cc) : montrés,
// filtrés et ouverts comme le reste, sans qu'on puisse y créer, déplacer ni supprimer.
// Les thèmes de même, en répertoires thématiques (ticket 5c0bd047), avec tous leurs
// éléments : un document s'affiche ici, un autre élément s'ouvre dans son propre écran —
// d'où l'on revient ici, la vue étant dans l'adresse.

/** Ce que la garde des modifications non enregistrées surveille sur cet écran. */
const UNSAVED_PREFIXES = ['documentation.']

type Dialog =
  | { kind: 'newDocument' | 'newLink' | 'newDirectory' }
  | { kind: 'editLink' | 'move' | 'deleteDocument'; document: DocumentationDocument }
  | { kind: 'renameDirectory' | 'deleteDirectory'; directory: string }

export function DocumentationPage() {
  const { t } = useTranslation()
  const ws = useWorkspace()
  if (!ws.spaceId || !ws.branchId) {
    return (
      <main>
        <h1 className="page-title">{t('documentationTitle')}</h1>
        {ws.spaceId ? <NoBranchNote spaceId={ws.spaceId} /> : <NoSpaceNote />}
      </main>
    )
  }
  return (
    <UnsavedProvider>
      <DocumentationScreen spaceId={ws.spaceId} branchId={ws.branchId} />
    </UnsavedProvider>
  )
}

function DocumentationScreen({ spaceId, branchId }: { spaceId: string; branchId: string }) {
  const { t } = useTranslation()
  const editable = useSpaceCapabilities(spaceId).can('documentation:write')
  const [view, setView] = useDocumentationView()
  const [dialog, setDialog] = useState<Dialog | null>(null)
  // Un document local tout juste créé s'ouvre dans l'éditeur.
  const [justCreated, setJustCreated] = useState('')
  const { guard, dialog: unsavedDialog } = useSwitchGuard()
  const guarded = (go: () => void) => guard(UNSAVED_PREFIXES, go)

  const tree = useQuery({
    queryKey: [DOCUMENTATION_QUERY, spaceId, branchId],
    queryFn: () => api.getDocumentationTree(spaceId, branchId),
  })
  // Les vrais répertoires et documents : ce qu'on peut créer, ranger, supprimer.
  const realDirectories = useMemo(() => tree.data?.directories ?? [], [tree.data])
  const realDocuments = useMemo(() => tree.data?.documents ?? [], [tree.data])
  const virtual = useMemo(() => {
    const contracts = contractEntries(tree.data?.contracts ?? [], t('documentationContractsDirectory'))
    const themes = themeEntries(tree.data?.themes ?? [], realDocuments, {
      root: t('documentationThemesDirectory'),
      type: (type) => t(`themeTypeDirectory.${type}`),
    })
    return {
      directories: [...contracts.directories, ...themes.directories],
      documents: [...contracts.documents, ...themes.documents],
    }
  }, [tree.data, realDocuments, t])
  const directories = useMemo(() => [...realDirectories, ...virtual.directories], [realDirectories, virtual])
  const documents = useMemo(() => [...realDocuments, ...virtual.documents], [realDocuments, virtual])
  const filters = useMemo(() => ({ natures: view.natures, text: view.text }), [view.natures, view.text])
  const filtered = hasFilter(filters)
  const nodes = useMemo(() => buildTree(directories, documents, filters), [directories, documents, filters])
  const closed = useMemo(() => new Set(view.closed), [view.closed])
  // Le compte des documents : une référence d'un thème n'en est pas un de plus.
  const counted = useMemo(() => documents.filter(countsAsDocument), [documents])
  const shown = useMemo(() => counted.filter((d) => matchesFilters(d, filters)).length, [counted, filters])

  const document = view.doc ? documents.find((d) => d.id === view.doc) : undefined
  // Un document de la Documentation qu'un thème référence : c'est lui qu'on ouvre, la
  // ligne du thème restant choisie.
  const referenced = document ? referencedDocumentId(document) : null
  const original = referenced === null ? undefined : realDocuments.find((d) => d.id === referenced)
  // Un document qui n'existe plus (supprimé entre-temps, lien périmé) : on montre le
  // répertoire le plus proche encore là, avec un mot pour le dire.
  const gone = Boolean(view.doc) && tree.isSuccess && !tree.isFetching && !document
  const directoryId = document ? document.directory : nearestDirectory(view.doc ? parentOf(view.doc) : view.dir, directories)
  const directory = directories.find((d) => d.id === directoryId) ?? null
  const selected = document ? rowKey('document', document.id) : rowKey('directory', directoryId)
  // Où ranger ce qu'on crée : le répertoire regardé, sauf s'il est virtuel (la racine alors).
  const targetDirectory = isVirtualId(directoryId) ? '' : directoryId

  /** Ouvrir un nœud déplie ses parents : on le voit dans l'arborescence. */
  const opened = (id: string) => view.closed.filter((dir) => !ancestorsOf(id).includes(dir))
  const openDocument = (id: string, edit = false) => {
    setJustCreated(edit ? id : '')
    setView({ doc: id, dir: '', closed: opened(id) }, true)
  }
  const openDirectory = (id: string) => {
    setJustCreated('')
    setView({ doc: '', dir: id, closed: opened(id) }, true)
  }
  const toggleNature = (nature: DocumentationNature) =>
    setView({ natures: view.natures.includes(nature) ? view.natures.filter((n) => n !== nature) : [...view.natures, nature] })

  const where = { spaceId, branchId }
  const close = () => setDialog(null)
  const empty = tree.isSuccess && directories.length === 0 && documents.length === 0
  const creation = editable ? (
    <div className="row page-actions">
      <button type="button" className="btn btn-primary" onClick={() => guarded(() => setDialog({ kind: 'newDocument' }))}>
        {t('documentationNewDocument')}
      </button>
      <button type="button" className="btn" onClick={() => guarded(() => setDialog({ kind: 'newLink' }))}>
        {t('documentationNewLink')}
      </button>
      <button type="button" className="btn" onClick={() => guarded(() => setDialog({ kind: 'newDirectory' }))}>
        {t('documentationNewDirectory')}
      </button>
    </div>
  ) : null

  return (
    <main className="doc-space">
      <OriginBack />
      <div className="row page-head">
        <h1 className="page-title">{t('documentationTitle')}</h1>
        {empty ? null : creation}
      </div>
      <p className="muted">{t('documentationIntro')}</p>
      <ErrorList messages={tree.error ? errorMessages(t, tree.error) : []} />
      {(tree.data?.problems ?? []).length > 0 ? (
        <ul className="carto-model-warn" aria-label={t('documentationProblems')}>
          {tree.data!.problems.map((p) => (
            <li key={`${p.path}-${p.code}`}>
              <span className="mono">{p.path}</span> — {problemText(t, p)}
            </li>
          ))}
        </ul>
      ) : null}
      {tree.isLoading ? <p className="muted">{t('loading')}</p> : null}
      {empty ? (
        <div className="empty-note doc-empty">
          <p>{t(editable ? 'documentationEmpty' : 'documentationEmptyReadOnly')}</p>
          {creation}
        </div>
      ) : null}
      {tree.isSuccess && !empty ? (
        <SplitPane
          id="documentation"
          defaultRatio={0.32}
          className="doc-split"
          left={
            <aside className="panel doc-side" aria-label={t('documentationTree')}>
              <div className="stack doc-filters">
                <input
                  type="search"
                  className="input"
                  aria-label={t('documentationSearch')}
                  placeholder={t('documentationSearch')}
                  value={view.text}
                  onChange={(e) => setView({ text: e.target.value })}
                />
                <div className="row doc-nature-filters" role="group" aria-label={t('documentationFilterNature')}>
                  {NATURES.map((nature) => {
                    const on = view.natures.includes(nature)
                    return (
                      <button
                        key={nature}
                        type="button"
                        className={`btn btn-sm doc-nature-filter${on ? ' active' : ''}`}
                        aria-pressed={on}
                        onClick={() => toggleNature(nature)}
                      >
                        <NatureIcon nature={nature} decorative />
                        {t(`documentationNatureFilter.${nature}`)}
                      </button>
                    )
                  })}
                </div>
                <span className="muted small" role="status">
                  {filtered
                    ? t('documentationCountFiltered', { count: counted.length, shown })
                    : t('documentationCountDocuments', { count: counted.length })}
                </span>
              </div>
              {/* Rien à montrer : aucune ligne retenue, document ou élément d'un thème. */}
              {filtered && nodes.length === 0 ? (
                <div className="empty-note doc-no-match">
                  <p>{t('documentationNoMatch')}</p>
                  <button type="button" className="btn btn-sm" onClick={() => setView({ text: '', natures: [] })}>
                    {t('documentationClearFilters')}
                  </button>
                </div>
              ) : (
                <DocumentationTree
                  rootTitle={t('documentationTitle')}
                  nodes={nodes}
                  selected={selected}
                  closed={closed}
                  onToggle={(id, open) =>
                    setView({ closed: open ? view.closed.filter((dir) => dir !== id) : [...view.closed, id] })
                  }
                  onOpenDocument={(doc) => guarded(() => openDocument(doc.id))}
                  onOpenDirectory={(id) => guarded(() => openDirectory(id))}
                />
              )}
            </aside>
          }
          right={
            <div className="panel doc-main">
              {gone ? <p className="info-note">{t('documentationDocumentGone', { id: view.doc })}</p> : null}
              {document?.contract ? (
                <ContractDocumentPane
                  key={document.id}
                  spaceId={spaceId}
                  branchId={branchId}
                  document={document}
                  directories={directories}
                  onOpenDirectory={openDirectory}
                />
              ) : document && original ? (
                // Un document référencé par un thème : le vrai document, avec ses actions ;
                // son emplacement affiché est celui de la ligne choisie, dans le thème.
                <DocumentPane
                  key={document.id}
                  spaceId={spaceId}
                  branchId={branchId}
                  document={{ ...original, directory: document.directory }}
                  directories={directories}
                  editable={editable}
                  startEditing={false}
                  onOpenDirectory={(id) => guarded(() => openDirectory(id))}
                  onEditLink={() => setDialog({ kind: 'editLink', document: original })}
                  onMove={() => setDialog({ kind: 'move', document: original })}
                  onDelete={() => setDialog({ kind: 'deleteDocument', document: original })}
                />
              ) : document?.theme ? (
                <ThemeEntryPane
                  key={document.id}
                  spaceId={spaceId}
                  branchId={branchId}
                  document={document}
                  directories={directories}
                  onOpenDirectory={openDirectory}
                />
              ) : document ? (
                <DocumentPane
                  key={document.id}
                  spaceId={spaceId}
                  branchId={branchId}
                  document={document}
                  directories={directories}
                  editable={editable}
                  startEditing={justCreated === document.id}
                  onOpenDirectory={(id) => guarded(() => openDirectory(id))}
                  onEditLink={() => setDialog({ kind: 'editLink', document })}
                  onMove={() => setDialog({ kind: 'move', document })}
                  onDelete={() => setDialog({ kind: 'deleteDocument', document })}
                />
              ) : (
                <DirectoryPane
                  directory={directory}
                  directories={directories}
                  content={directoryId ? (findDirectoryNode(nodes, directoryId)?.children ?? []) : nodes}
                  filtered={filtered}
                  editable={editable}
                  onOpenDirectory={openDirectory}
                  onOpenDocument={(doc) => openDocument(doc.id)}
                  onRename={() => setDialog({ kind: 'renameDirectory', directory: directoryId })}
                  onDelete={() => setDialog({ kind: 'deleteDirectory', directory: directoryId })}
                />
              )}
            </div>
          }
        />
      ) : null}
      {dialog?.kind === 'newDocument' || dialog?.kind === 'newLink' ? (
        <NewDocumentDialog
          {...where}
          nature={dialog.kind === 'newLink' ? 'link' : 'local'}
          directories={realDirectories}
          directory={targetDirectory}
          onClose={close}
          onCreated={(created) => {
            close()
            openDocument(created.id, created.nature === 'local')
          }}
        />
      ) : null}
      {dialog?.kind === 'newDirectory' ? (
        <NewDirectoryDialog
          {...where}
          directories={realDirectories}
          parent={targetDirectory}
          onClose={close}
          onCreated={(created) => {
            close()
            openDirectory(created.id)
          }}
        />
      ) : null}
      {dialog?.kind === 'editLink' ? <EditLinkDialog {...where} document={dialog.document} onClose={close} /> : null}
      {dialog?.kind === 'move' ? (
        <MoveDocumentDialog
          {...where}
          document={dialog.document}
          directories={realDirectories}
          onClose={close}
          onMoved={(moved) => {
            close()
            openDocument(moved.id)
          }}
        />
      ) : null}
      {dialog?.kind === 'deleteDocument' ? (
        <DeleteDocumentDialog
          {...where}
          document={dialog.document}
          onClose={close}
          onDeleted={() => {
            close()
            // Le répertoire d'où on l'a supprimé : le sien, ou celui du thème qui le référençait.
            openDirectory(directoryId)
          }}
        />
      ) : null}
      {dialog?.kind === 'renameDirectory' && directory ? (
        <RenameDirectoryDialog {...where} directory={directory} onClose={close} />
      ) : null}
      {dialog?.kind === 'deleteDirectory' && directory ? (
        <DeleteDirectoryDialog
          {...where}
          directory={directory}
          directories={realDirectories}
          documents={realDocuments}
          onClose={close}
          onDeleted={() => {
            close()
            openDirectory(directory.parent)
          }}
        />
      ) : null}
      {unsavedDialog}
    </main>
  )
}
