import { type ReactNode, useEffect, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { DocumentationDirectory, DocumentationDocument, DocumentationDocumentDetail } from '../apiClient'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'
import { errorMessages } from '../errors'
import { DOCUMENTATION_QUERY } from './paths'
import { type DirectoryChoice, directoryChoices, directoryContent, directoryTitle } from './tree'

// Fenêtres de l'espace Documentation (ticket ecd59686) : créer un document local, un lien
// externe ou un répertoire, renommer un répertoire, déplacer un document, confirmer une
// suppression. Chaque écriture va dans le brouillon ; un refus du serveur s'affiche dans
// la fenêtre, qui reste ouverte.

/** Ce qu'une écriture de la Documentation fait relire : l'arborescence et le brouillon. */
const INVALIDATED = [DOCUMENTATION_QUERY, 'draft', 'draftChanges']

export function useDocumentationRefresh(): () => Promise<unknown> {
  const queryClient = useQueryClient()
  return () => Promise.all(INVALIDATED.map((key) => queryClient.invalidateQueries({ queryKey: [key] })))
}

interface Where {
  spaceId: string
  branchId: string
}

export function DialogForm({
  title,
  onClose,
  onSubmit,
  children,
}: {
  title: string
  onClose: () => void
  onSubmit: () => void
  children: ReactNode
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation()
        onClose()
      }
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [onClose])
  return (
    <div className="modal-backdrop">
      <form
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className="panel modal-panel doc-dialog stack"
        onSubmit={(e) => {
          e.preventDefault()
          onSubmit()
        }}
      >
        <h2>{title}</h2>
        {children}
      </form>
    </div>
  )
}

export function DialogFoot({
  busy,
  busyText,
  submitText,
  disabled = false,
  danger = false,
  onClose,
}: {
  busy: boolean
  busyText: string
  submitText: string
  disabled?: boolean
  danger?: boolean
  onClose: () => void
}) {
  const { t } = useTranslation()
  return (
    <div className="row modal-foot">
      <button type="button" className="btn" onClick={onClose}>
        {t('cancelEdit')}
      </button>
      <BusyButton
        type="submit"
        className={danger ? 'btn btn-danger' : 'btn btn-primary'}
        busy={busy}
        busyText={busyText}
        disabled={disabled}
      >
        {submitText}
      </BusyButton>
    </div>
  )
}

/** Le choix d'un répertoire : la racine en tête, puis les répertoires par chemin lisible. */
export function DirectorySelect({
  id,
  label,
  choices,
  value,
  onChange,
}: {
  id: string
  label: string
  choices: DirectoryChoice[]
  value: string
  onChange: (value: string) => void
}) {
  const { t } = useTranslation()
  return (
    <div className="field">
      <label className="field-label" htmlFor={id}>
        {label}
      </label>
      <select id={id} className="select" value={value} onChange={(e) => onChange(e.target.value)}>
        {choices.map((choice) => (
          <option key={choice.id} value={choice.id}>
            {choice.id ? choice.label : t('documentationRoot')}
          </option>
        ))}
      </select>
    </div>
  )
}

/** Un document local (il s'ouvre ensuite dans l'éditeur) ou un lien externe (titre et URL). */
export function NewDocumentDialog({
  spaceId,
  branchId,
  nature,
  directories,
  directory,
  onClose,
  onCreated,
}: Where & {
  nature: 'local' | 'link'
  directories: DocumentationDirectory[]
  /** Le répertoire proposé : celui qu'on regarde. */
  directory: string
  onClose: () => void
  onCreated: (document: DocumentationDocumentDetail) => void
}) {
  const { t } = useTranslation()
  const refresh = useDocumentationRefresh()
  const names = useLabelSlug()
  const [where, setWhere] = useState(directory)
  const [url, setUrl] = useState('')
  const isLink = nature === 'link'
  const create = useMutation({
    mutationFn: () =>
      api.createDocumentationDocument(spaceId, branchId, {
        directory: where,
        slug: names.finalSlug,
        nature,
        title: names.label.trim(),
        ...(isLink ? { url: url.trim() } : {}),
      }),
    onSuccess: async (created) => {
      await refresh()
      onCreated(created)
    },
  })
  const title = t(isLink ? 'documentationNewLinkTitle' : 'documentationNewDocumentTitle')
  return (
    <DialogForm title={title} onClose={onClose} onSubmit={() => create.mutate()}>
      <LabelSlugFields
        idPrefix="doc-new"
        state={names}
        labelText={t('documentationFieldTitle')}
        slugText={t('documentationFieldSlug')}
      />
      {isLink ? (
        <div className="field">
          <label className="field-label" htmlFor="doc-new-url">
            {t('documentationFieldUrl')}
          </label>
          <input
            id="doc-new-url"
            className="input"
            type="text"
            inputMode="url"
            placeholder="https://"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
          />
          <span className="field-hint">{t('documentationLinkHint')}</span>
        </div>
      ) : null}
      <DirectorySelect
        id="doc-new-directory"
        label={t('documentationFieldDirectory')}
        choices={directoryChoices(directories)}
        value={where}
        onChange={setWhere}
      />
      <ErrorList messages={create.error ? errorMessages(t, create.error) : []} />
      <DialogFoot
        busy={create.isPending}
        busyText={t('documentationCreating')}
        submitText={t('documentationCreate')}
        disabled={!names.label.trim() || !names.finalSlug}
        onClose={onClose}
      />
    </DialogForm>
  )
}

/** Le titre et l'adresse d'un lien externe existant. */
export function EditLinkDialog({
  spaceId,
  branchId,
  document,
  onClose,
}: Where & { document: DocumentationDocument; onClose: () => void }) {
  const { t } = useTranslation()
  const refresh = useDocumentationRefresh()
  const [title, setTitle] = useState(document.title)
  const [url, setUrl] = useState(document.url ?? '')
  const save = useMutation({
    mutationFn: () => api.updateDocumentationDocument(spaceId, branchId, document.id, { title: title.trim(), url: url.trim() }),
    onSuccess: async () => {
      await refresh()
      onClose()
    },
  })
  return (
    <DialogForm title={t('documentationEditLinkTitle')} onClose={onClose} onSubmit={() => save.mutate()}>
      <div className="field">
        <label className="field-label" htmlFor="doc-link-title">
          {t('documentationFieldTitle')}
        </label>
        <input id="doc-link-title" className="input" value={title} onChange={(e) => setTitle(e.target.value)} autoFocus />
      </div>
      <div className="field">
        <label className="field-label" htmlFor="doc-link-url">
          {t('documentationFieldUrl')}
        </label>
        <input
          id="doc-link-url"
          className="input"
          type="text"
          inputMode="url"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
        />
      </div>
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      <DialogFoot busy={save.isPending} busyText={t('documentationSaving')} submitText={t('save')} onClose={onClose} />
    </DialogForm>
  )
}

/** Un nouveau répertoire : son nom affiché, son slug (son nom sur le disque) et son parent. */
export function NewDirectoryDialog({
  spaceId,
  branchId,
  directories,
  parent,
  onClose,
  onCreated,
}: Where & {
  directories: DocumentationDirectory[]
  parent: string
  onClose: () => void
  onCreated: (directory: DocumentationDirectory) => void
}) {
  const { t } = useTranslation()
  const refresh = useDocumentationRefresh()
  const names = useLabelSlug()
  const [where, setWhere] = useState(parent)
  const create = useMutation({
    mutationFn: () =>
      api.createDocumentationDirectory(spaceId, branchId, { parent: where, slug: names.finalSlug, title: names.label.trim() }),
    onSuccess: async (created) => {
      await refresh()
      onCreated(created)
    },
  })
  return (
    <DialogForm title={t('documentationNewDirectoryTitle')} onClose={onClose} onSubmit={() => create.mutate()}>
      <LabelSlugFields
        idPrefix="doc-dir"
        state={names}
        labelText={t('documentationFieldName')}
        slugText={t('documentationFieldSlug')}
      />
      <DirectorySelect
        id="doc-dir-parent"
        label={t('documentationFieldParent')}
        choices={directoryChoices(directories)}
        value={where}
        onChange={setWhere}
      />
      <ErrorList messages={create.error ? errorMessages(t, create.error) : []} />
      <DialogFoot
        busy={create.isPending}
        busyText={t('documentationCreating')}
        submitText={t('documentationCreate')}
        disabled={!names.label.trim() || !names.finalSlug}
        onClose={onClose}
      />
    </DialogForm>
  )
}

/** Renommer change le nom affiché ; le slug, donc le chemin des documents, ne bouge pas. */
export function RenameDirectoryDialog({
  spaceId,
  branchId,
  directory,
  onClose,
}: Where & { directory: DocumentationDirectory; onClose: () => void }) {
  const { t } = useTranslation()
  const refresh = useDocumentationRefresh()
  const [title, setTitle] = useState(directoryTitle(directory))
  const rename = useMutation({
    mutationFn: () => api.renameDocumentationDirectory(spaceId, branchId, directory.id, title.trim()),
    onSuccess: async () => {
      await refresh()
      onClose()
    },
  })
  return (
    <DialogForm title={t('documentationRenameDirectoryTitle')} onClose={onClose} onSubmit={() => rename.mutate()}>
      <div className="field">
        <label className="field-label" htmlFor="doc-rename-title">
          {t('documentationFieldName')}
        </label>
        <input id="doc-rename-title" className="input" value={title} onChange={(e) => setTitle(e.target.value)} autoFocus />
        <span className="field-hint">{t('documentationRenameHint', { slug: directory.id })}</span>
      </div>
      <ErrorList messages={rename.error ? errorMessages(t, rename.error) : []} />
      <DialogFoot
        busy={rename.isPending}
        busyText={t('documentationSaving')}
        submitText={t('documentationRename')}
        disabled={!title.trim()}
        onClose={onClose}
      />
    </DialogForm>
  )
}

/** Ranger un document ailleurs : même slug, même nature, même liaison. */
export function MoveDocumentDialog({
  spaceId,
  branchId,
  document,
  directories,
  onClose,
  onMoved,
}: Where & {
  document: DocumentationDocument
  directories: DocumentationDirectory[]
  onClose: () => void
  onMoved: (document: DocumentationDocumentDetail) => void
}) {
  const { t } = useTranslation()
  const refresh = useDocumentationRefresh()
  const choices = directoryChoices(directories).filter((choice) => choice.id !== document.directory)
  const [where, setWhere] = useState(choices[0]?.id ?? '')
  const move = useMutation({
    mutationFn: () => api.moveDocumentationDocument(spaceId, branchId, document.id, where),
    onSuccess: async (moved) => {
      await refresh()
      onMoved(moved)
    },
  })
  return (
    <DialogForm title={t('documentationMoveTitle', { title: document.title })} onClose={onClose} onSubmit={() => move.mutate()}>
      {choices.length === 0 ? (
        <p className="info-note">{t('documentationMoveNowhere')}</p>
      ) : (
        <DirectorySelect
          id="doc-move-directory"
          label={t('documentationMoveTo')}
          choices={choices}
          value={where}
          onChange={setWhere}
        />
      )}
      <ErrorList messages={move.error ? errorMessages(t, move.error) : []} />
      <DialogFoot
        busy={move.isPending}
        busyText={t('documentationMoving')}
        submitText={t('documentationMove')}
        disabled={choices.length === 0}
        onClose={onClose}
      />
    </DialogForm>
  )
}

export function DeleteDocumentDialog({
  spaceId,
  branchId,
  document,
  onClose,
  onDeleted,
}: Where & { document: DocumentationDocument; onClose: () => void; onDeleted: () => void }) {
  const { t } = useTranslation()
  const refresh = useDocumentationRefresh()
  const remove = useMutation({
    mutationFn: () => api.deleteDocumentationDocument(spaceId, branchId, document.id),
    onSuccess: async () => {
      // La sélection quitte le document avant la relecture : on ne relit pas un absent.
      onDeleted()
      await refresh()
    },
  })
  return (
    <DialogForm title={t('documentationDeleteDocumentTitle')} onClose={onClose} onSubmit={() => remove.mutate()}>
      <p>{t(`documentationDeleteDocumentText.${document.nature}`, { title: document.title })}</p>
      <ErrorList messages={remove.error ? errorMessages(t, remove.error) : []} />
      <DialogFoot busy={remove.isPending} busyText={t('documentationDeleting')} submitText={t('delete')} danger onClose={onClose} />
    </DialogForm>
  )
}

/** Un répertoire vide se supprime sur une simple confirmation ; un répertoire non vide dit
 *  ce qu'il emporte avant de le demander. */
export function DeleteDirectoryDialog({
  spaceId,
  branchId,
  directory,
  directories,
  documents,
  onClose,
  onDeleted,
}: Where & {
  directory: DocumentationDirectory
  directories: DocumentationDirectory[]
  documents: DocumentationDocument[]
  onClose: () => void
  onDeleted: () => void
}) {
  const { t } = useTranslation()
  const refresh = useDocumentationRefresh()
  const content = directoryContent(directory.id, directories, documents)
  const empty = content.documents === 0 && content.directories === 0
  const remove = useMutation({
    mutationFn: () => api.deleteDocumentationDirectory(spaceId, branchId, directory.id, !empty),
    onSuccess: async () => {
      onDeleted()
      await refresh()
    },
  })
  const title = directoryTitle(directory)
  return (
    <DialogForm title={t('documentationDeleteDirectoryTitle')} onClose={onClose} onSubmit={() => remove.mutate()}>
      {empty ? (
        <p>{t('documentationDeleteDirectoryEmpty', { title })}</p>
      ) : (
        <>
          <p className="info-note">{t('documentationDeleteDirectoryFull', { title })}</p>
          <ul>
            {content.documents > 0 ? <li>{t('documentationCountDocuments', { count: content.documents })}</li> : null}
            {content.directories > 0 ? <li>{t('documentationCountDirectories', { count: content.directories })}</li> : null}
          </ul>
        </>
      )}
      <ErrorList messages={remove.error ? errorMessages(t, remove.error) : []} />
      <DialogFoot
        busy={remove.isPending}
        busyText={t('documentationDeleting')}
        submitText={t(empty ? 'delete' : 'documentationDeleteWithContent')}
        danger
        onClose={onClose}
      />
    </DialogForm>
  )
}
