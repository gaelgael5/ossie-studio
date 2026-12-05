import { useTranslation } from 'react-i18next'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '../apiClient'
import type { CartoTypeLocks } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'

// Verrous du type (epic 34d2d753, ticket 77515264). Gael, 04/12/2026 : « un paramètre dans
// la configuration du type qui permette de locker les objets importés ; dans ce cas un objet
// importé est en lecture seule dans la fiche objet. De plus un paramètre qui permette de
// bloquer la création des objets sur le type. » Chaque case s'enregistre aussitôt (fichier
// d'extension du type, dans le brouillon). Les imports passent toujours.

export function TypeLocks({
  spaceId,
  branchId,
  slug,
  saved,
  readOnly,
}: {
  spaceId: string
  branchId: string
  slug: string
  saved: CartoTypeLocks
  readOnly: boolean
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const save = useMutation({
    mutationFn: (next: CartoTypeLocks) => api.saveCartoTypeLocks(spaceId, branchId, slug, next),
    onSuccess: () =>
      Promise.all(
        ['carto-type', 'carto-object', 'draft', 'draftChanges'].map((key) => queryClient.invalidateQueries({ queryKey: [key] })),
      ),
  })
  // Pendant l'enregistrement, la case montre déjà le choix demandé.
  const shown = save.isPending && save.variables ? save.variables : saved
  const toggle = (patch: Partial<CartoTypeLocks>) => save.mutate({ ...shown, ...patch })
  if (readOnly) {
    // Sans le droit de modifier : l'état, en texte (pas de case inactive à deviner).
    return (
      <section className="panel stack carto-type-locks" aria-label={t('cartoLocksTitle')}>
        <div className="carto-detail-title">{t('cartoLocksTitle')}</div>
        <p>
          {t('cartoLockImported')} : {t(saved.objets_importes ? 'yes' : 'no')}
        </p>
        <p>
          {t('cartoLockCreation')} : {t(saved.creation_bloquee ? 'yes' : 'no')}
        </p>
      </section>
    )
  }
  return (
    <section className="panel stack carto-type-locks" aria-label={t('cartoLocksTitle')}>
      <div className="carto-detail-title">{t('cartoLocksTitle')}</div>
      <label className="row">
        <input
          type="checkbox"
          checked={shown.objets_importes}
          disabled={save.isPending}
          onChange={(e) => toggle({ objets_importes: e.target.checked })}
        />
        {t('cartoLockImported')}
      </label>
      <p className="muted small">{t('cartoLockImportedHint')}</p>
      <label className="row">
        <input
          type="checkbox"
          checked={shown.creation_bloquee}
          disabled={save.isPending}
          onChange={(e) => toggle({ creation_bloquee: e.target.checked })}
        />
        {t('cartoLockCreation')}
      </label>
      <p className="muted small">{t('cartoLockCreationHint')}</p>
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
    </section>
  )
}
