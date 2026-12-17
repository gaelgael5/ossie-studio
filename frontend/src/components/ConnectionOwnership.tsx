import { useMutation } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import type { ConnectionOwner } from '../apiClient'
import { useGlobalCan } from '../hooks'

// Connexions par personne (Gael, 08/12/2026 : « quand [un collègue] se connecte il voit mes
// secrets et mes connexions »). Une connexion est à qui la crée ; il peut la partager avec
// les personnes qui lisent les connexions. Ici : à qui elle est, et le partage.

interface Owned {
  id: string
  owner?: ConnectionOwner
  shared?: boolean
  can_manage?: boolean
}

/** Gère-t-on cette connexion ? Une réponse d'avant la règle (sans le champ) : oui. */
export function canManage(c: Owned): boolean {
  return c.can_manage !== false
}

export function OwnerBadge({ connection }: { connection: Owned }) {
  const { t } = useTranslation()
  if (!connection.owner) return null
  const key =
    connection.owner === 'other'
      ? 'connectionOwnerOther'
      : connection.shared
        ? `connectionOwner_${connection.owner}_shared`
        : `connectionOwner_${connection.owner}`
  return <span className={`badge connection-owner connection-owner-${connection.owner}`}>{t(key)}</span>
}

export function ShareButton({
  connection,
  share,
  onDone,
  onError,
}: {
  connection: Owned
  share: (id: string, shared: boolean) => Promise<unknown>
  onDone: () => Promise<unknown> | void
  onError: (err: unknown) => void
}) {
  const { t } = useTranslation()
  // Partager est une écriture : `connections:write`, même pour le propriétaire.
  const canWrite = useGlobalCan()('connections:write')
  const toggle = useMutation({
    mutationFn: () => share(connection.id, !connection.shared),
    onSuccess: onDone,
    onError,
  })
  if (!canWrite || !connection.owner || !canManage(connection)) return null
  return (
    <button
      type="button"
      className="btn btn-sm"
      aria-pressed={!!connection.shared}
      title={t(connection.shared ? 'connectionUnshareHint' : 'connectionShareHint')}
      disabled={toggle.isPending}
      onClick={() => toggle.mutate()}
    >
      {t(connection.shared ? 'connectionUnshare' : 'connectionShare')}
    </button>
  )
}
