import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api, sessionCapabilities } from '../apiClient'
import type { DocumentationDocumentDetail } from '../apiClient'
import { ErrorList } from '../components/ErrorList'
import { errorMessages } from '../errors'
import { useSession } from '../hooks'
import { finalizeSlug, sanitizeSlugInput, slugify } from '../slug'
import { NatureIcon } from './NatureIcon'
import { DialogFoot, DialogForm, DirectorySelect, useDocumentationRefresh } from './dialogs'
import { DOCUMENTATION_QUERY, documentationDocPath } from './paths'
import { directoryChoices } from './tree'

// « Copier dans la documentation » (ticket b390e4c0), sur un document de l'Explorateur
// raw. Gael : la copie se crée par une action manuelle, avec le choix du répertoire de
// destination ; elle est en lecture seule et garde la liaison avec l'original. Un même
// document se copie autant de fois qu'on veut : chaque copie a son emplacement.

/** Le slug proposé : d'après le titre, à défaut d'après le nom du fichier. */
export function suggestedCopySlug(title: string, path: string): string {
  const file = path.slice(path.lastIndexOf('/') + 1).replace(/\.[^.]+$/, '')
  return slugify(title) || slugify(file)
}

export function CopyToDocumentation({
  spaceId,
  branchId,
  source,
  path,
  title,
}: {
  spaceId: string
  branchId: string
  source: string
  /** Chemin du Markdown dans le dépôt de la source. */
  path: string
  title: string
}) {
  const { t } = useTranslation()
  const allowed = sessionCapabilities(useSession().data).includes('documentation:write')
  const [open, setOpen] = useState(false)
  const [copies, setCopies] = useState<DocumentationDocumentDetail[]>([])
  if (!allowed) return null
  return (
    <div className="row exposure-panel">
      <button type="button" className="btn btn-sm" onClick={() => setOpen(true)}>
        {t('documentationCopyAction')}
      </button>
      {copies.map((copy) => (
        <span key={copy.id} className="row doc-copy-done" role="status">
          {t('documentationCopied')}
          <NatureIcon nature="raw_copy" />
          <Link to={documentationDocPath(copy.id)}>{copy.id}</Link>
        </span>
      ))}
      {open ? (
        <CopyDialog
          spaceId={spaceId}
          branchId={branchId}
          source={source}
          path={path}
          title={title}
          onClose={() => setOpen(false)}
          onCopied={(copy) => {
            setCopies((done) => [...done, copy])
            setOpen(false)
          }}
        />
      ) : null}
    </div>
  )
}

function CopyDialog({
  spaceId,
  branchId,
  source,
  path,
  title,
  onClose,
  onCopied,
}: {
  spaceId: string
  branchId: string
  source: string
  path: string
  title: string
  onClose: () => void
  onCopied: (copy: DocumentationDocumentDetail) => void
}) {
  const { t } = useTranslation()
  const refresh = useDocumentationRefresh()
  const [slug, setSlug] = useState(() => suggestedCopySlug(title, path))
  const [directory, setDirectory] = useState('')
  const tree = useQuery({
    queryKey: [DOCUMENTATION_QUERY, spaceId, branchId],
    queryFn: () => api.getDocumentationTree(spaceId, branchId),
  })
  const copy = useMutation({
    mutationFn: () => api.copyRawToDocumentation(spaceId, branchId, { source, path, directory, slug: finalizeSlug(slug) }),
    onSuccess: async (copied) => {
      await refresh()
      onCopied(copied)
    },
  })
  return (
    <DialogForm title={t('documentationCopyTitle', { title })} onClose={onClose} onSubmit={() => copy.mutate()}>
      <p className="muted">{t('documentationCopyIntro')}</p>
      <DirectorySelect
        id="doc-copy-directory"
        label={t('documentationFieldDirectory')}
        choices={directoryChoices(tree.data?.directories ?? [])}
        value={directory}
        onChange={setDirectory}
      />
      <div className="field">
        <label className="field-label" htmlFor="doc-copy-slug">
          {t('documentationFieldSlug')}
        </label>
        <input
          id="doc-copy-slug"
          className="input mono"
          value={slug}
          onChange={(e) => setSlug(sanitizeSlugInput(e.target.value))}
        />
      </div>
      <ErrorList
        messages={[tree.error, copy.error].flatMap((error) => (error ? errorMessages(t, error) : []))}
      />
      <DialogFoot
        busy={copy.isPending}
        busyText={t('documentationCopying')}
        submitText={t('documentationCopySubmit')}
        disabled={!finalizeSlug(slug)}
        onClose={onClose}
      />
    </DialogForm>
  )
}
