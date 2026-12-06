import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { DomainImpact } from '../apiClient'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { IconButton } from '../components/IconButton'
import { ApiRequestError, errorMessages } from '../errors'
import { confirmable, DatasetImpacts, impactsOfError } from './DatasetImpacts'

// Renommer un dataset dérivé dans un domaine (ticket docflow a35376b9). Gael : « garder
// la liaison dans le modèle qui est dans le domaine », « uniquement dans le dataset ».
// Seul le nom est envoyé : l'asset, son lien et les champs ne changent pas. Les liens
// qui désignent le dataset suivent côté serveur, avec la même confirmation que pour un
// dataset manuel (`DatasetImpacts`).

export function RenameDatasetDialog({
  spaceId,
  branchId,
  domain,
  dataset,
  onClose,
}: {
  spaceId: string
  branchId: string
  domain: string
  dataset: string
  onClose: () => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [name, setName] = useState(dataset)
  const [impacts, setImpacts] = useState<DomainImpact[] | null>(null)
  const save = useMutation({
    mutationFn: (confirm: boolean) =>
      api.renameDomainDataset(spaceId, branchId, domain, dataset, { name: name.trim(), confirm }),
    onSuccess: async () => {
      // `definitions` : les citations du glossaire suivent le renommage.
      await Promise.all(
        ['domain', 'domains', 'draft', 'draftChanges', 'definitions'].map((key) =>
          queryClient.invalidateQueries({ queryKey: [key] }),
        ),
      )
      onClose()
    },
    onError: (err) => {
      // Confirmation à donner, ou refus (droits, verrou) avec les citations bloquantes.
      const found = impactsOfError(err)
      if (found) setImpacts(found)
    },
  })
  const conflict = save.error instanceof ApiRequestError && save.error.body.error === 'dataset_change_impacts'
  const title = t('renameDatasetTitle', { name: dataset })
  return (
    <div role="dialog" aria-label={title} className="dialog-backdrop">
      <form
        className="panel dialog-panel stack"
        onSubmit={(e) => {
          e.preventDefault()
          // Liens touchés déjà montrés : le bouton principal confirme (Gael, 06/12/2026).
          if (confirmable(impacts)) {
            save.mutate(true)
            return
          }
          setImpacts(null)
          save.mutate(false)
        }}
      >
        <div className="row dialog-head">
          <h2>{title}</h2>
          <IconButton icon="close" label={t('close')} onClick={onClose} />
        </div>
        <ErrorList messages={save.error && !conflict ? errorMessages(t, save.error) : []} />
        <div className="field">
          <label className="field-label" htmlFor="rename-dataset-name">
            {t('renameDatasetName')}
          </label>
          <input
            id="rename-dataset-name"
            className="input"
            autoFocus
            value={name}
            onChange={(e) => {
              setName(e.target.value)
              setImpacts(null)
            }}
          />
          <span className="field-hint">{t('renameDatasetHint')}</span>
        </div>
        {impacts ? (
          <DatasetImpacts impacts={impacts} />
        ) : null}
        <div className="row modal-foot">
          <button type="button" className="btn" onClick={onClose}>
            {t('cancelEdit')}
          </button>
          <BusyButton
            type="submit"
            className="btn btn-primary"
            busy={save.isPending}
            busyText={t('domainEditBusy')}
            disabled={!name.trim() || (impacts !== null && !confirmable(impacts))}
          >
            {confirmable(impacts) ? t('renameDatasetConfirm') : t('renameDatasetSubmit')}
          </BusyButton>
        </div>
      </form>
    </div>
  )
}
