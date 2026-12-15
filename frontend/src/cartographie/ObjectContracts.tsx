import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api, sessionCapabilities } from '../apiClient'
import type { ContratOwned } from '../apiClient'
import { useSession } from '../hooks'
import { contratPath } from '../contrats/paths'

/** Les contrats dont l'objet est le propriétaire (ticket 1ec36a9e), pour l'onglet
 *  « Références » de la fiche (Gael, 15/12/2026). Sans `contrats:read`, rien n'est demandé :
 *  la liste reste vide. La clé commence par `contrats` : une écriture dans l'espace Contrats
 *  (propriétaire changé, contrat supprimé) la relit. */
export function useOwnedContracts(spaceId: string, branchId: string, objectRef: string | null): ContratOwned[] {
  const allowed = sessionCapabilities(useSession().data).includes('contrats:read')
  const owned = useQuery({
    queryKey: ['contrats', spaceId, branchId, 'proprietaire', objectRef],
    queryFn: () => api.listContratsOwnedBy(spaceId, branchId, objectRef!),
    enabled: allowed && objectRef !== null,
  })
  return owned.data?.contracts ?? []
}

/** Les contrats possédés, chacun avec un lien vers sa fiche, son format et son domaine. */
export function OwnedContractsSection({ contracts }: { contracts: ContratOwned[] }) {
  const { t } = useTranslation()
  if (contracts.length === 0) return null
  return (
    <section className="panel carto-section" aria-label={t('cartoObjectContracts')}>
      <h2 className="carto-detail-title">{t('cartoObjectContracts')}</h2>
      <ul className="carto-model-uses">
        {contracts.map((c) => (
          <li key={c.key}>
            <Link to={contratPath(c.key)}>{c.name}</Link>{' '}
            <span className="muted small">
              · {t(`contratFormatLabel.${c.format}`)} · {c.domain_label}
            </span>
          </li>
        ))}
      </ul>
    </section>
  )
}
