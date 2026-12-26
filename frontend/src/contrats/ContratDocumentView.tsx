import { Suspense, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import { BranchDownloadLink } from '../components/BranchDownloadLink'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { IconButton } from '../components/IconButton'
import { downloadText } from '../components/downloadText'
import { formatSize } from '../components/formatSize'
import type { MarkdownEditorHandle } from '../components/MarkdownEditor'
import { MarkdownView } from '../components/MarkdownView'
import { DOCUMENTATION_QUERY } from '../documentation/paths'
import { errorMessages } from '../errors'
import { lazyChunk } from '../lazyChunk'
import { UnsavedCloseDialog, useUnsaved } from '../referentiels/unsaved'
import { INHERITED_TAGS_KEY } from './ContractTagsSection'

const MarkdownEditor = lazyChunk(() => import('../components/MarkdownEditor'))

// Un document d'un contrat (ticket 872a2cd7) : son texte, à télécharger, et — pour un
// document rédigé — à rédiger avec l'éditeur BlockNote ; un document marqué depuis raw se
// lit seulement. Un fichier joint (Gael, 24/12/2026) ne s'affiche pas : il se télécharge
// tel quel et se remplace. Montré sur la fiche du contrat et, tel quel, dans l'espace
// Documentation (répertoire virtuel « Contrats », ticket cdebc9cc).

/** La taille la plus grande d'un fichier joint, vérifiée aussi par le serveur : un fichier
 * trop gros est refusé avant d'être envoyé. */
export const ATTACHMENT_MAX_BYTES = 10 * 1024 * 1024

// Les lectures qu'une écriture de l'espace Contrats périme ; l'arborescence de la
// Documentation en fait partie : elle montre les contrats documentés.
// Les tags hérités des versions (ticket c4377242) suivent les versions du contrat.
// Le contenu d'une version de schéma aussi (ticket 41590598) : 'contrat-version' ne couvre
// pas 'contrat-schema-version' (clés comparées élément par élément), et la version affichée
// gardait l'ancien contenu après un « Remplacer ».
const INVALIDATED = [
  'contrats',
  'contrat',
  'contrat-version',
  'contrat-schema-version',
  'contrat-document',
  INHERITED_TAGS_KEY,
  'draft',
  'draftChanges',
  DOCUMENTATION_QUERY,
]

export function useInvalidateContrats() {
  const queryClient = useQueryClient()
  return () => Promise.all(INVALIDATED.map((k) => queryClient.invalidateQueries({ queryKey: [k] })))
}

type DocumentViewProps = {
  spaceId: string
  branchId: string
  contractKey: string
  documentKey: string
  editable: boolean
}

/** Un document affiché ne montre que ses propres erreurs (ticket E8) : un autre document,
 * même dans le même emplacement de la page, repart d'un état neuf (refus du serveur,
 * fichier trop gros) ; revenir au premier ne remontre pas non plus l'ancien message. */
export function ContratDocumentView(props: DocumentViewProps) {
  return <DocumentView key={`${props.spaceId}/${props.branchId}/${props.contractKey}/${props.documentKey}`} {...props} />
}

function DocumentView({ spaceId, branchId, contractKey, documentKey, editable }: DocumentViewProps) {
  const { t } = useTranslation()
  const invalidate = useInvalidateContrats()
  const [writing, setWriting] = useState(false)
  const document = useQuery({
    queryKey: ['contrat-document', spaceId, branchId, contractKey, documentKey],
    queryFn: () => api.getContratDocument(spaceId, branchId, contractKey, documentKey),
  })
  // Le texte rédigé a changé (signal `onChange` de l'éditeur) : fermer la fenêtre, quitter
  // la page ou l'onglet du navigateur demande d'abord (ticket C12).
  const [dirty, setDirty] = useState(false)
  const editor = useRef<MarkdownEditorHandle | null>(null)
  const save = useMutation({
    mutationFn: (text: string) => api.writeContratDocument(spaceId, branchId, contractKey, documentKey, text),
    onSuccess: async () => {
      setWriting(false)
      setDirty(false)
      editor.current = null
      await invalidate()
    },
  })
  const stopWriting = () => {
    setWriting(false)
    setDirty(false)
    save.reset()
    editor.current = null
  }
  const replace = useMutation({
    mutationFn: (file: File) => api.replaceContratAttachment(spaceId, branchId, contractKey, documentKey, file),
    onSuccess: invalidate,
  })
  const [tooLarge, setTooLarge] = useState('')
  const picker = useRef<HTMLInputElement | null>(null)
  const data = document.data
  const attached = data?.origin === 'file'
  const written = () => editor.current?.getMarkdown() ?? data?.text ?? ''
  useUnsaved(
    `contrat-document:${contractKey}:${documentKey}`,
    { label: data?.subject ?? documentKey, dirty: writing && dirty, saveable: true },
    () => save.mutateAsync(written()),
    stopWriting,
  )
  return (
    <section className="panel stack stack-tight" aria-label={data?.subject ?? documentKey}>
      <div className="row">
        <p className="panel-label">{data?.subject ?? documentKey}</p>
        {attached ? <span className="badge">{t('contratAttachmentBadge')}</span> : null}
        {data && !data.editable && !attached ? <span className="badge">{t('contratReadOnlyFromRaw')}</span> : null}
        {attached && data.available && data.file ? (
          // Servi tel quel, en pièce jointe : rien de ce qui a été déposé ne s'ouvre dans Ossie.
          <BranchDownloadLink
            className="btn btn-sm"
            path={api.contratAttachmentUrl(spaceId, branchId, contractKey, documentKey)}
            filename={data.file}
            aria-label={t('contratAttachmentDownloadLabel', { file: data.file })}
          >
            {t('contratDownload')}
          </BranchDownloadLink>
        ) : null}
        {editable && attached ? (
          <>
            <BusyButton
              type="button"
              className="btn btn-sm"
              busy={replace.isPending}
              busyText={t('contratAttachmentReplacing')}
              onClick={() => picker.current?.click()}
            >
              {t('contratAttachmentReplace')}
            </BusyButton>
            <input
              ref={picker}
              type="file"
              className="sr-only"
              tabIndex={-1}
              aria-label={t('contratAttachmentFile')}
              onChange={(e) => {
                const file = e.target.files?.[0]
                e.target.value = ''
                if (!file) return
                if (file.size > ATTACHMENT_MAX_BYTES) {
                  setTooLarge(file.name)
                  return
                }
                setTooLarge('')
                replace.mutate(file)
              }}
            />
          </>
        ) : null}
        {data?.text ? (
          <button type="button" className="btn btn-sm" onClick={() => downloadText(`${documentKey}.md`, data.text ?? '', 'text/markdown;charset=utf-8')}>
            {t('contratDownload')}
          </button>
        ) : null}
        {data?.available && !attached ? (
          // Le document seul en PDF (Gael, 24/12/2026), mis en pages par le serveur : un
          // en-tête, « Brouillon » sur chaque page s'il est lu dans un brouillon.
          <BranchDownloadLink
            className="btn btn-sm"
            path={api.contratDocumentPdfUrl(spaceId, branchId, contractKey, documentKey)}
            aria-label={t('contratDocumentPdfLabel', { subject: data.subject })}
          >
            {t('contratVersionPdf')}
          </BranchDownloadLink>
        ) : null}
        {editable && data?.editable ? (
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => {
              save.reset()
              setWriting(true)
            }}
          >
            {t('contratWriteDocument')}
          </button>
        ) : null}
      </div>
      <ErrorList
        messages={[
          ...(document.error ? errorMessages(t, document.error) : []),
          ...(replace.error ? errorMessages(t, replace.error) : []),
          ...(tooLarge ? [t('contratAttachmentTooLarge', { name: tooLarge })] : []),
        ]}
      />
      {data ? (
        attached ? (
          data.available && data.file ? (
            <p>
              <span className="mono">{t('contratAttachmentSummary', { file: data.file, size: formatSize(data.size ?? 0) })}</span>
              <br />
              <span className="muted small">{t('contratAttachmentNoPreview')}</span>
            </p>
          ) : (
            <p className="muted">{t('contratDocumentUnavailable')}</p>
          )
        ) : data.text ? (
          <MarkdownView markdown={data.text} label={data.subject} />
        ) : (
          <p className="muted">{data.available ? t('contratDocumentEmpty') : t('contratDocumentUnavailable')}</p>
        )
      ) : null}
      {writing && data ? (
        <WriteDialog
          initial={data.text ?? ''}
          title={data.subject}
          editor={editor}
          dirty={dirty}
          onChange={() => setDirty(true)}
          saving={save.isPending}
          // L'échec d'un enregistrement se lit dans la fenêtre, qui reste ouverte avec le texte.
          errors={save.error ? errorMessages(t, save.error) : []}
          onApply={() => save.mutate(written())}
          onClose={stopWriting}
        />
      ) : null}
    </section>
  )
}

function WriteDialog({
  initial,
  title,
  editor,
  dirty,
  onChange,
  saving,
  errors,
  onApply,
  onClose,
}: {
  initial: string
  title: string
  editor: React.MutableRefObject<MarkdownEditorHandle | null>
  dirty: boolean
  onChange: () => void
  saving: boolean
  errors: string[]
  onApply: () => void
  onClose: () => void
}) {
  const { t } = useTranslation()
  const [confirming, setConfirming] = useState(false)
  // La croix et « Annuler » : tout de suite si rien n'a changé, sinon la confirmation.
  const requestClose = () => (dirty ? setConfirming(true) : onClose())
  return (
    <>
      <div className="modal-backdrop">
        <div role="dialog" aria-modal="true" aria-label={title} className="panel modal-panel modal-editor modal-editor-document">
          <div className="row modal-head">
            <h2>{title}</h2>
            <IconButton icon="close" label={t('close')} onClick={requestClose} />
          </div>
          <Suspense fallback={<p className="muted">{t('loading')}</p>}>
            <MarkdownEditor
              initial={initial}
              label={title}
              fill
              onReady={(h) => {
                editor.current = h
              }}
              onChange={onChange}
            />
          </Suspense>
          <ErrorList messages={errors} />
          <div className="row modal-foot">
            <button type="button" className="btn" onClick={requestClose}>
              {t('cancelEdit')}
            </button>
            <BusyButton type="button" className="btn btn-primary" busy={saving} busyText={t('contratSaving')} onClick={onApply}>
              {t('save')}
            </BusyButton>
          </div>
        </div>
      </div>
      {confirming ? (
        <UnsavedCloseDialog
          label={title}
          saving={saving}
          onStay={() => setConfirming(false)}
          onDiscard={onClose}
          onSave={() => {
            // Un échec garde la fenêtre de rédaction ouverte, avec son message.
            setConfirming(false)
            onApply()
          }}
        />
      ) : null}
    </>
  )
}
