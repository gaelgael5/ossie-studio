import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { SnapshotGenre, SnapshotItem, SnapshotList } from '../apiClient'
import { Dialog } from '../cartographie/DialogParts'
import { CopyButton } from '../components/CopyButton'
import { refreshAfterDraftWrite } from '../draftRefresh'
import { formatDateTime } from '../format'
import { Dialog as ConfirmDialog } from '../contrats/FilesDialogs'

// Les clichés d'un document (ticket 9ad67d49), lus du fichier d'extension (pointeurs) et de
// l'index du volume : aperçu, format, date de création, dernier chargement par le site tiers
// (« jamais » s'il n'a pas été chargé). Copier le lien est ouvert à qui lit le document ;
// recadrer et supprimer demandent « Diagrammes : exposer ». Un pointeur dont l'entrée d'index
// est perdue est listé « à recalculer », sans erreur : son lien ne marche plus, il se supprime.

export function SnapshotListDialog({
  spaceId,
  branchId,
  genre,
  docKey,
  name,
  list,
  onReframe,
  onClose,
}: {
  spaceId: string
  branchId: string
  genre: SnapshotGenre
  docKey: string
  name: string
  list: SnapshotList
  /** Rouvre le cadre sur les paramètres enregistrés du cliché. */
  onReframe: (item: SnapshotItem) => void
  onClose: () => void
}) {
  const { t, i18n } = useTranslation()
  const queryClient = useQueryClient()
  const [deleting, setDeleting] = useState<SnapshotItem | null>(null)
  const remove = useMutation({
    mutationFn: (item: SnapshotItem) => api.deleteSnapshot(spaceId, branchId, item.id, genre, docKey),
    onSuccess: async () => {
      setDeleting(null)
      // Le pointeur a quitté le fichier d'extension dans le brouillon.
      await refreshAfterDraftWrite(queryClient, ['snapshots', 'snapshot-sync'])
    },
  })
  const when = (value: string | null | undefined) => (value ? (formatDateTime(value, i18n.language) ?? value) : null)
  const linkOf = (item: SnapshotItem) => (item.path ? `${window.location.origin}${item.path}` : '')
  const canExpose = list.can_expose

  return (
    <Dialog title={t('snapshotListTitle', { name })} onClose={onClose}>
      <p className="muted small">{t('snapshotListHelp')}</p>
      {list.items.length === 0 ? <p className="muted">{t('snapshotListEmpty')}</p> : null}
      <ul className="list-plain stack snapshot-list">
        {list.items.map((item) =>
          item.state === 'lost' ? (
            <li key={item.id} className="snapshot-list-item">
              <div className="snapshot-list-preview snapshot-list-lost" aria-hidden="true">
                ?
              </div>
              <div className="stack stack-tight">
                <span className="text-warn">{t('snapshotListLost')}</span>
                <span className="mono small">{item.id}</span>
                {canExpose ? (
                  <div className="row">
                    <button type="button" className="btn btn-sm btn-danger" onClick={() => setDeleting(item)}>
                      {t('snapshotDelete')}
                    </button>
                  </div>
                ) : null}
              </div>
            </li>
          ) : (
            <li key={item.id} className="snapshot-list-item">
              <img
                className="snapshot-list-preview"
                src={api.snapshotImageUrl(spaceId, branchId, item.id, undefined, item.computed_at)}
                alt={t('snapshotListPreviewAlt', { format: (item.format ?? '').toUpperCase() })}
                loading="lazy"
              />
              <div className="stack stack-tight">
                <div className="row">
                  {/* Ticket f77ca91b : `.badge` seul a un texte blanc sans fond. */}
                  <span className="badge badge-ok">{(item.format ?? '').toUpperCase()}</span>
                  {item.view ? (
                    <span className="muted small">{t('snapshotListView', { view: item.view_name || item.view })}</span>
                  ) : null}
                </div>
                <span className="small">{t('snapshotListCreated', { date: when(item.created_at) ?? '—' })}</span>
                <span className="small">{t('snapshotListLoaded', { date: when(item.last_loaded_at) ?? t('snapshotListNever') })}</span>
                <div className="row">
                  <CopyButton text={linkOf(item)} button label={t('snapshotCopyLink')} />
                  <a className="btn btn-sm" href={linkOf(item)} target="_blank" rel="noreferrer">
                    {t('snapshotOpen')}
                  </a>
                  {canExpose ? (
                    <button
                      type="button"
                      className="btn btn-sm"
                      disabled={!list.published}
                      title={list.published ? undefined : t('snapshotUnpublished')}
                      onClick={() => onReframe(item)}
                    >
                      {t('snapshotReframe')}
                    </button>
                  ) : null}
                  {canExpose ? (
                    <button type="button" className="btn btn-sm btn-danger" onClick={() => setDeleting(item)}>
                      {t('snapshotDelete')}
                    </button>
                  ) : null}
                </div>
              </div>
            </li>
          ),
        )}
      </ul>
      {deleting ? (
        <ConfirmDialog
          title={t('snapshotDeleteTitle')}
          busy={remove.isPending}
          canSave
          error={remove.error}
          saveLabel={t('snapshotDelete')}
          onSave={() => remove.mutate(deleting)}
          onClose={() => {
            remove.reset()
            setDeleting(null)
          }}
        >
          <p>{deleting.state === 'lost' ? t('snapshotDeleteLostBody') : t('snapshotDeleteBody')}</p>
          {linkOf(deleting) ? <p className="mono small">{linkOf(deleting)}</p> : null}
        </ConfirmDialog>
      ) : null}
    </Dialog>
  )
}
