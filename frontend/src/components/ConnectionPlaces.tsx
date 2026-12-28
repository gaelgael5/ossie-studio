import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { sessionCapabilities } from '../apiClient'
import { useGlobalCan, useSession } from '../hooks'

// Ticket afb659c1 : où créer la connexion qui manque à une source. Les deux endroits sont
// toujours nommés ; chacun n'est un lien que si la page s'ouvre pour la personne. Ils
// s'ouvrent à côté, pour ne pas perdre le formulaire en cours.
export function ConnectionPlaces({ spaceId }: { spaceId: string }) {
  const { t } = useTranslation()
  // La page d'un espace s'ouvre comme sa route (`App.tsx`) ; celle des connexions
  // personnelles lit des routes qui exigent la capacité globale.
  const spacePage = sessionCapabilities(useSession().data).includes('spaces:read')
  const personalPage = useGlobalCan()('connections:read')
  const place = (open: boolean, to: string, label: string) =>
    open ? (
      <Link to={to} target="_blank">
        {label}
      </Link>
    ) : (
      <span>{label}</span>
    )
  return (
    <span>
      {t('connectionCreateIn')} {place(spacePage, `/spaces/${spaceId}`, t('connectionCreateInSpace'))}{' '}
      {t('connectionCreateOr')} {place(personalPage, '/forges', t('connectionCreatePersonal'))}
    </span>
  )
}
