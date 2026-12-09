import { useState } from 'react'
import { useRawReadOnly } from './rawReadOnly'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { DomainChange, RawObjectItem } from '../apiClient'
import { BusyButton } from '../components/BusyButton'
import { DomainChangesNotice } from '../components/DomainChangesNotice'
import { ErrorList } from '../components/ErrorList'
import { errorMessages } from '../errors'
import { ASSET, CREATE, useKindRights } from '../kindRights'
import { refreshAfterDraftWrite } from '../draftRefresh'

// Retenir un schéma de base entier (Gael, 08/12/2026 : « il faudrait que l'on puisse
// ajouter un schéma dans la curation ») : dans le dossier d'un schéma (Snowflake, SQL…),
// les objets pas encore retenus deviennent des assets d'un coup, en un commit (`retain-many`,
// comme « créer un asset avec ses enfants »). Les objets exclus ne sont pas retenus.

export function retainableObjects(objects: RawObjectItem[]): RawObjectItem[] {
  return objects.filter((o) => !o.badges.includes('retained') && !o.badges.includes('excluded') && !o.excluded_by)
}

export function RetainFolderBar({
  spaceId,
  branchId,
  slug,
  folderName,
  objects,
}: {
  spaceId: string
  branchId: string
  slug: string
  folderName: string
  objects: RawObjectItem[]
}) {
  const { t } = useTranslation()
  const can = useKindRights(spaceId)
  // Retenir sur une source déclarée dans le brouillon d'un autre : fermé (ticket 490a4b3c).
  const readOnly = useRawReadOnly()
  const queryClient = useQueryClient()
  const [confirming, setConfirming] = useState(false)
  const [messages, setMessages] = useState<string[]>([])
  const [notice, setNotice] = useState('')
  const [domainChanges, setDomainChanges] = useState<DomainChange[]>([])
  const pending = retainableObjects(objects)
  const retain = useMutation({
    mutationFn: () => api.retainAssets(spaceId, branchId, slug, pending.map((o) => o.file)),
    onSuccess: async (result) => {
      setConfirming(false)
      setMessages([])
      setDomainChanges(result.domain_changes ?? [])
      setNotice(t('rawRetainFolderDone', { count: result.retained.length }))
      // Compteur du brouillon (ticket aa63e0f2) ; « curation » ne nommait aucune lecture.
      await refreshAfterDraftWrite(queryClient, [
        'rawObject', 'rawFolder', 'rawSearch', 'rawTree', 'curationAssets', 'curationAsset', 'domain', 'domains',
      ])
    },
    onError: (err) => setMessages(errorMessages(t, err)),
  })
  if (readOnly || !can(ASSET, CREATE)) return null
  if (pending.length === 0 && !notice) return null
  return (
    <div className="banner stack stack-tight raw-retain-folder" role="region" aria-label={t('rawRetainFolderLabel')}>
      <ErrorList messages={messages} />
      <DomainChangesNotice changes={domainChanges} />
      {notice ? <span role="status">{notice}</span> : null}
      {pending.length > 0 && !confirming ? (
        <div className="row">
          <span>{t('rawRetainFolderHint', { count: pending.length, folder: folderName })}</span>
          <button type="button" className="btn btn-sm btn-primary" onClick={() => setConfirming(true)}>
            {t('rawRetainFolder', { count: pending.length })}
          </button>
        </div>
      ) : null}
      {pending.length > 0 && confirming ? (
        <div className="row">
          <span>{t('rawRetainFolderConfirm', { count: pending.length, folder: folderName })}</span>
          <BusyButton
            type="button"
            className="btn btn-sm btn-primary"
            busy={retain.isPending}
            busyText={t('rawRetainFolderBusy')}
            onClick={() => {
              setNotice('')
              retain.mutate()
            }}
          >
            {t('rawRetainFolderGo', { count: pending.length })}
          </BusyButton>
          <button type="button" className="btn btn-sm" disabled={retain.isPending} onClick={() => setConfirming(false)}>
            {t('cancel')}
          </button>
        </div>
      ) : null}
    </div>
  )
}
