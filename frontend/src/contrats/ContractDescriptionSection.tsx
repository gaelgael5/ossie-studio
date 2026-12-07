import { Suspense, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ContratDetail } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { MarkdownView } from '../components/MarkdownView'
import { lazyChunk } from '../lazyChunk'

// Description d'un contrat (Gael, 07/12/2026 : « sur les contrats il manque un champ pour la
// description »). Du Markdown, comme la documentation d'un objet de la cartographie : même
// éditeur, ouvert sur place, enregistré par « Enregistrer » (une écriture dans le brouillon,
// pas une à chaque frappe). Rangée dans le manifeste (`description`), vide : aucune.
const MarkdownEditor = lazyChunk(() => import('../components/MarkdownEditor'))

export function ContractDescriptionSection({
  spaceId,
  branchId,
  contract,
  editable,
}: {
  spaceId: string
  branchId: string
  contract: ContratDetail
  editable: boolean
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const description = contract.description ?? ''
  // Le texte en cours d'écriture ; null : lecture.
  const [draft, setDraft] = useState<string | null>(null)
  const save = useMutation({
    mutationFn: (text: string) => api.saveContratDescription(spaceId, branchId, contract.key, text),
    onSuccess: async (saved) => {
      setDraft(null)
      queryClient.setQueryData(['contrat', spaceId, branchId, contract.key], saved)
      await Promise.all(['contrats', 'draft', 'draftChanges'].map((key) => queryClient.invalidateQueries({ queryKey: [key] })))
    },
  })
  return (
    <section className="panel stack stack-tight" aria-label={t('contratDescription')}>
      <h2 className="panel-label">{t('contratDescription')}</h2>
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      {draft === null ? (
        <>
          {description ? (
            <MarkdownView markdown={description} label={t('contratDescription')} />
          ) : (
            <p className="muted">{t('contratDescriptionNone')}</p>
          )}
          {editable ? (
            <div className="row">
              <button type="button" className="btn btn-sm" onClick={() => setDraft(description)}>
                {description ? t('contratDescriptionEdit') : t('contratDescriptionAdd')}
              </button>
            </div>
          ) : null}
        </>
      ) : (
        <>
          <div className="carto-doc carto-doc-editor">
            <Suspense fallback={<p className="muted">{t('loading')}</p>}>
              <MarkdownEditor
                initial={description}
                label={t('contratDescription')}
                fill
                onReady={() => undefined}
                onChange={setDraft}
              />
            </Suspense>
          </div>
          <div className="row">
            <BusyButton
              type="button"
              className="btn btn-primary btn-sm"
              busy={save.isPending}
              busyText={t('contratSaving')}
              onClick={() => save.mutate(draft.trim())}
            >
              {t('contratDescriptionSave')}
            </BusyButton>
            <button type="button" className="btn btn-sm" disabled={save.isPending} onClick={() => setDraft(null)}>
              {t('cancelEdit')}
            </button>
          </div>
        </>
      )}
    </section>
  )
}
