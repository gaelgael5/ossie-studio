import { useTranslation } from 'react-i18next'
import type { ConnectionOwner } from '../apiClient'

// Connexions par personne (Gael, 08/12/2026 : « quand [un collègue] se connecte il voit mes
// secrets et mes connexions »). Une connexion est à qui la crée, ou à l'application. Elle ne
// se partage pas (ticket d6c0e8f2) : ce qui se partage, ce sont les connexions d'un espace.

interface Owned {
  owner?: ConnectionOwner
}

export function OwnerBadge({ connection }: { connection: Owned }) {
  const { t } = useTranslation()
  if (!connection.owner) return null
  return (
    <span className={`badge connection-owner connection-owner-${connection.owner}`}>
      {t(`connectionOwner_${connection.owner}`)}
    </span>
  )
}
