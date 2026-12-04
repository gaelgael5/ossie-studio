import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api, sessionCapabilities } from '../apiClient'
import type { DocumentationDocumentDetail } from '../apiClient'
import { ErrorList } from '../components/ErrorList'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'
import { errorMessages } from '../errors'
import { useSession } from '../hooks'
import { slugify } from '../slug'
import { NatureIcon } from './NatureIcon'
import { DialogFoot, DialogForm, DirectorySelect, useDocumentationRefresh } from './dialogs'
import { DOCUMENTATION_QUERY, documentationDocPath } from './paths'
import { directoryChoices } from './tree'

// « Copier dans la documentation » (ticket b390e4c0), sur un document de l'Explorateur
// raw. Gael : la copie se crée par une action manuelle, avec le choix du répertoire de
// destination ; elle est en lecture seule et garde la liaison avec l'original. Un même
// document se copie autant de fois qu'on veut : chaque copie a son emplacement.

/** Le nom du fichier d'un chemin, sans son extension. */
function fileName(path: string): string {
  return path.slice(path.lastIndexOf('/') + 1).replace(/\.[^.]+$/, '')
}

/** Le slug proposé : d'après le titre, à défaut d'après le nom du fichier. */
export function suggestedCopySlug(title: string, path: string): string {
  return slugify(title) || slugify(fileName(path))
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
  // Le titre est celui de l'original : il ne se change pas ici ; le nom de la copie dans
  // le dépôt s'en déduit et reste corrigeable (deux copies au même endroit, par exemple).
  const names = useLabelSlug({ label: slugify(title) ? title : fileName(path) })
  const [directory, setDirectory] = useState('')
  const tree = useQuery({
    queryKey: [DOCUMENTATION_QUERY, spaceId, branchId],
    queryFn: () => api.getDocumentationTree(spaceId, branchId),
  })
  const copy = useMutation({
    mutationFn: () => api.copyRawToDocumentation(spaceId, branchId, { source, path, directory, slug: names.finalSlug }),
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
      <LabelSlugFields
        idPrefix="doc-copy"
        state={names}
        labelText={t('documentationFieldTitle')}
        slugText={t('documentationFieldSlug')}
        labelLocked
      />
      <ErrorList
        messages={[tree.error, copy.error].flatMap((error) => (error ? errorMessages(t, error) : []))}
      />
      <DialogFoot
        busy={copy.isPending}
        busyText={t('documentationCopying')}
        submitText={t('documentationCopySubmit')}
        disabled={!names.finalSlug}
        onClose={onClose}
      />
    </DialogForm>
  )
}
