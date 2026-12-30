import { type ReactNode, Suspense, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { DocumentationDirectory, DocumentationDocument, DocumentationProblem } from '../apiClient'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import type { MarkdownEditorHandle } from '../components/MarkdownEditor'
import { MarkdownView } from '../components/MarkdownView'
import { errorMessages, translateError } from '../errors'
import { lazyChunk } from '../lazyChunk'
import { useSaveShortcut, useUnsaved } from '../referentiels/unsaved'
import { AddToThemesEntry } from '../themes/AddToThemesDialog'
import { DocumentStateBadges, linkUrl } from './DocumentationTree'
import { NatureIcon } from './NatureIcon'
import { useDocumentationRefresh } from './dialogs'
import { DOCUMENTATION_QUERY, DOC_PARAM, documentationDocPath } from './paths'
import { useOpenedDocument } from '../search/recents'
import { useRemarkTarget } from '../remarks/RemarksProvider'
import { RemarksBadge } from '../remarks/RemarksBadge'
import { ancestorsOf, directoryTitle } from './tree'
import { isVirtualId } from './virtual'
import { CitingDocumentObjects } from '../cartographie/ObjectLinks'

// Le document ouvert, à droite de l'arborescence (ticket ecd59686). Un document local se
// lit et se rédige avec l'éditeur visuel des descriptions (BlockNote, Mermaid compris) ;
// une copie de raw se lit seulement ; un lien externe montre son titre et son adresse,
// qui s'ouvre dans un nouvel onglet — Ossie n'en récupère pas le contenu.

const MarkdownEditor = lazyChunk(() => import('../components/MarkdownEditor'))

/** L'identifiant du texte en cours de rédaction, pour la garde des modifications non enregistrées. */
export const DOCUMENT_EDITOR_ID = 'documentation.document'
// Le document ouvert est dans le paramètre `doc` d'une adresse qui garde le même chemin :
// déclaré à la garde de sortie, « Précédent » vers un autre document pose la question au
// lieu d'abandonner la rédaction (ticket 0820f4ac).
const LEAVE_PARAMS = [DOC_PARAM]

export function problemText(t: ReturnType<typeof useTranslation>['t'], problem: DocumentationProblem): string {
  return translateError(t, { error: problem.code, error_args: problem.args })
}

/** Le chemin d'un répertoire, de la racine jusqu'à lui ; chaque étape s'ouvre. */
export function DirectoryTrail({
  directory,
  directories,
  onOpen,
  last,
}: {
  /** Vide : la racine seule. */
  directory: string
  directories: DocumentationDirectory[]
  onOpen: (id: string) => void
  /** Ce qui suit le chemin (le titre du document ouvert). */
  last?: ReactNode
}) {
  const { t } = useTranslation()
  const titles = new Map(directories.map((d) => [d.id, directoryTitle(d)]))
  const steps = directory ? [...ancestorsOf(directory), directory] : []
  return (
    <nav className="breadcrumb doc-trail" aria-label={t('documentationTrail')}>
      <button type="button" className="btn-link" onClick={() => onOpen('')}>
        {t('documentationTitle')}
      </button>
      {steps.map((id) => (
        <span key={id}>
          {' › '}
          <button type="button" className="btn-link" onClick={() => onOpen(id)}>
            {titles.get(id) ?? id.slice(id.lastIndexOf('/') + 1)}
          </button>
        </span>
      ))}
      {last ? <span> › {last}</span> : null}
    </nav>
  )
}

export function DocumentPane({
  spaceId,
  branchId,
  document,
  directories,
  editable,
  startEditing,
  onOpenDirectory,
  onEditLink,
  onMove,
  onDelete,
}: {
  spaceId: string
  branchId: string
  /** Le document tel que l'arborescence le connaît : nature, titre, état. */
  document: DocumentationDocument
  directories: DocumentationDirectory[]
  editable: boolean
  /** Un document tout juste créé s'ouvre dans l'éditeur. */
  startEditing: boolean
  onOpenDirectory: (id: string) => void
  onEditLink: () => void
  onMove: () => void
  onDelete: () => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const refresh = useDocumentationRefresh()
  const isLocal = document.nature === 'local'
  const isLink = document.nature === 'link'
  const detailKey = [DOCUMENTATION_QUERY, 'document', spaceId, branchId, document.id]
  // Le document est la cible de l'onglet « Remarques » (epic « Remarques », ticket 1) : son
  // fichier principal. Un lien externe et une ligne de thème n'ont pas de fichier à eux.
  useRemarkTarget(
    !isLink && !document.theme && document.path
      ? { spaceId, branchId, path: document.path, title: document.title, properties: [] }
      : null,
  )
  const detail = useQuery({
    queryKey: detailKey,
    queryFn: () => api.getDocumentationDocument(spaceId, branchId, document.id),
    enabled: !isLink,
  })
  // L'arborescence connaît déjà le document : pas de lecture à attendre (un lien n'en a pas).
  useOpenedDocument(spaceId, {
    documentType: 'documentation',
    name: document.title || document.id,
    url: documentationDocPath(document.id),
  })
  const text = detail.data?.text ?? ''
  const [editing, setEditing] = useState(startEditing && isLocal && editable)
  const [dirty, setDirty] = useState(false)
  const handle = useRef<MarkdownEditorHandle | null>(null)
  const save = useMutation({
    mutationFn: () => api.updateDocumentationDocument(spaceId, branchId, document.id, { text: handle.current?.getMarkdown() ?? text }),
    onSuccess: async (saved) => {
      queryClient.setQueryData(detailKey, saved)
      setDirty(false)
      setEditing(false)
      await refresh()
    },
  })
  // Copie de raw (ticket b390e4c0) : quand l'original a changé, la personne décide de
  // reprendre son contenu ; rien ne se rafraîchit seul.
  const refreshCopy = useMutation({
    mutationFn: () => api.refreshDocumentationCopy(spaceId, branchId, document.id),
    onSuccess: async (refreshed) => {
      queryClient.setQueryData(detailKey, refreshed)
      await refresh()
    },
  })
  const stopEditing = () => {
    setDirty(false)
    setEditing(false)
    save.reset()
  }
  useUnsaved(
    DOCUMENT_EDITOR_ID,
    { label: document.title, dirty: editing && dirty, saveable: true, leaveParams: LEAVE_PARAMS },
    () => save.mutateAsync(),
    stopEditing,
  )
  useSaveShortcut(() => DOCUMENT_EDITOR_ID)
  const url = linkUrl(document)
  const canEdit = editable && isLocal && detail.isSuccess
  return (
    <section className="doc-pane" aria-label={document.title}>
      <DirectoryTrail directory={document.directory} directories={directories} onOpen={onOpenDirectory} />
      <div className="row doc-pane-head">
        <NatureIcon nature={document.nature} />
        <h2 className="doc-pane-title">{document.title}</h2>
        <DocumentStateBadges document={document} />
        {/* Les remarques ouvertes du document (epic « Remarques », ticket 2). */}
        {!isLink && !document.theme ? <RemarksBadge path={document.path} /> : null}
        <div className="row doc-pane-actions">
          {editing ? (
            <>
              <button type="button" className="btn" onClick={stopEditing}>
                {t('cancelEdit')}
              </button>
              <BusyButton
                type="button"
                className="btn btn-primary"
                busy={save.isPending}
                busyText={t('documentationSaving')}
                onClick={() => save.mutate()}
              >
                {t('save')}
              </BusyButton>
            </>
          ) : (
            <>
              {url ? (
                <a className="btn btn-primary" href={url} target="_blank" rel="noopener noreferrer">
                  {t('documentationOpenSite')}
                </a>
              ) : null}
              {canEdit ? (
                <button type="button" className="btn btn-primary" onClick={() => setEditing(true)}>
                  {t('documentationEdit')}
                </button>
              ) : null}
              {editable && isLink ? (
                <button type="button" className="btn" onClick={onEditLink}>
                  {t('documentationEdit')}
                </button>
              ) : null}
              {/* « Ajouter dans un thème » (ticket c3b4d25d) : un document de la Documentation,
                  quelle que soit sa nature — pas celui d'un répertoire virtuel (un contrat). Le
                  bouton dépend de `themes:write`, pas du droit d'écrire la Documentation. */}
              {isVirtualId(document.id) ? null : (
                <AddToThemesEntry
                  spaceId={spaceId}
                  branchId={branchId}
                  reference={{ type: 'documentation', id: document.id }}
                  title={document.title}
                />
              )}
              {editable ? (
                <>
                  <button type="button" className="btn" onClick={onMove}>
                    {t('documentationMove')}
                  </button>
                  <button type="button" className="btn btn-danger" onClick={onDelete}>
                    {t('delete')}
                  </button>
                </>
              ) : null}
            </>
          )}
        </div>
      </div>
      <p className="muted small doc-pane-meta">
        {t(`documentationNature.${document.nature}`)} · <span className="mono">{document.path}</span>
      </p>
      {document.problems.length > 0 ? (
        <ul className="carto-model-warn">
          {document.problems.map((p) => (
            <li key={`${p.path}-${p.code}`}>{problemText(t, p)}</li>
          ))}
        </ul>
      ) : null}
      {/* Les objets de la cartographie liés à ce document (ticket 0318d40d). */}
      {isVirtualId(document.id) ? null : <CitingDocumentObjects spaceId={spaceId} branchId={branchId} document={document.id} />}
      <ErrorList
        messages={[detail.error, save.error, refreshCopy.error].flatMap((error) => (error ? errorMessages(t, error) : []))}
      />
      {document.nature === 'raw_copy' ? (
        <p className="info-note">
          {t('documentationRawCopyNote', { source: document.origin?.source ?? '', path: document.origin?.path ?? '' })}
        </p>
      ) : null}
      {document.origin?.state === 'changed' ? (
        <div className="row doc-origin-note doc-origin-changed" role="status">
          <span>{t('documentationOriginChanged')}</span>
          {editable ? (
            <BusyButton
              type="button"
              className="btn btn-sm btn-primary"
              busy={refreshCopy.isPending}
              busyText={t('documentationRefreshing')}
              onClick={() => refreshCopy.mutate()}
            >
              {t('documentationRefresh')}
            </BusyButton>
          ) : null}
        </div>
      ) : null}
      {document.origin?.state === 'missing' ? (
        <div className="row doc-origin-note doc-origin-missing" role="status">
          {t('documentationOriginMissing', { source: document.origin.source })}
        </div>
      ) : null}
      {isLink ? (
        <div className="panel doc-link-card stack">
          <div className="field">
            <span className="field-label">{t('documentationFieldUrl')}</span>
            {url ? (
              <a href={url} target="_blank" rel="noopener noreferrer" className="mono doc-link-url">
                {url}
              </a>
            ) : (
              <span className="mono text-danger">{document.url || t('documentationLinkNoUrl')}</span>
            )}
          </div>
          <p className="muted small">{t('documentationLinkNote')}</p>
        </div>
      ) : null}
      {!isLink && detail.isLoading ? <p className="muted">{t('loading')}</p> : null}
      {!isLink && detail.isSuccess ? (
        editing ? (
          <div className="doc-pane-editor">
            <Suspense fallback={<p className="muted">{t('loading')}</p>}>
              <MarkdownEditor
                initial={text}
                editable
                label={t('documentationEditorLabel', { title: document.title })}
                fill
                onReady={(h) => {
                  handle.current = h
                }}
                onChange={() => setDirty(true)}
              />
            </Suspense>
          </div>
        ) : text.trim() === '' ? (
          <p className="empty-note">{t('documentationEmptyDocument')}</p>
        ) : (
          <div className="doc-pane-reading">
            <MarkdownView markdown={text} label={document.title} />
          </div>
        )
      ) : null}
    </section>
  )
}
