import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api } from '../apiClient'
import type { ContratOwned } from '../apiClient'
import { useSpaceCapabilities } from '../spaceCapabilities'
import { contratPath } from '../contrats/paths'

/** Les contrats dont l'objet est le propriétaire (ticket 1ec36a9e), pour l'onglet
 *  « Références » de la fiche (Gael, 15/12/2026). Sans `contrats:read` DANS cet espace (et tant que
 *  ses droits ne sont pas lus), rien n'est demandé : la liste reste vide, sans appel qui
 *  finirait en 403 quand la personne ne lit les contrats que dans un autre espace. La clé commence par `contrats` : une écriture dans l'espace Contrats
 *  (propriétaire changé, contrat supprimé) la relit. */
export function useOwnedContracts(spaceId: string, branchId: string, objectRef: string | null): ContratOwned[] {
  const allowed = useSpaceCapabilities(spaceId).can('contrats:read')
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
