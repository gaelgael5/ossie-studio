import { useMutation, useQueryClient } from '@tanstack/react-query'
import type { TFunction } from 'i18next'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { CartoObjectDetail } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'

// Verrou d'un objet de la cartographie sur sa fiche (epic 0cbf1a62, ticket fb3e6ee5). Gael,
// 06/12/2026 : « les boutons de modifications sont désactivés et si on passe la souris sur le
// bouton on a un message […] Sur les ajouts on a le même comportement ».

/** Le message au survol des boutons désactivés d'un objet verrouillé ; null : rien ne le
 * verrouille. Le type est cité d'abord : le verrou de fiche ne peut pas le lever. */
export function lockHint(t: TFunction, detail: CartoObjectDetail | null): string | null {
  if (!detail?.locked) return null
  const lock = detail.lock
  if (!lock || lock.by === 'type') return t('cartoObjectLockedNote')
  if (lock.by === 'end') return t('cartoObjectLockedByEnd', { ends: lock.ends.join(', ') })
  return t('cartoObjectLockedByObject')
}

/** Poser ou lever le verrou de fiche : le seul geste permis sur un objet verrouillé. Affiché
 * à qui peut modifier l'objet ; sur un objet verrouillé par son type, il ne lève que le
 * verrou de fiche (le serveur rend ce qui reste). */
export function ObjectLockButton({
  spaceId,
  branchId,
  detail,
}: {
  spaceId: string
  branchId: string
  detail: CartoObjectDetail
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const flagged = Boolean(detail.lock?.object)
  const toggle = useMutation({
    mutationFn: () => api.setCartoObjectLock(spaceId, branchId, detail.ref, !flagged),
    onSuccess: async () => {
      await Promise.all(
        ['carto-object', 'carto-objects', 'draft', 'draftChanges'].map((k) => queryClient.invalidateQueries({ queryKey: [k] })),
      )
    },
  })
  return (
    <>
      <BusyButton
        type="button"
        className="btn"
        busy={toggle.isPending}
        busyText={t('refSaveBusy')}
        title={flagged ? t('cartoObjectUnlockHint') : t('cartoObjectLockHint')}
        aria-pressed={flagged}
        onClick={() => toggle.mutate()}
      >
        {flagged ? `🔓 ${t('cartoObjectUnlock')}` : `🔒 ${t('cartoObjectLock')}`}
      </BusyButton>
      {toggle.error ? <ErrorList messages={errorMessages(t, toggle.error)} /> : null}
    </>
  )
}
