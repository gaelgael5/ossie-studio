import { useTranslation } from 'react-i18next'
import { OriginLink } from '../navigation/origin'
import type { CartoImportedBy } from '../apiClient'

// Marque « importé » d'un objet de la cartographie (epic 34d2d753, ticket 3a6ab906). Gael,
// 04/12/2026 : « quand on fait des imports, il faut que les types importés soient marqués
// importé » — les objets créés par un import. Les imports en cause sont nommés.

export function importLabels(imports: CartoImportedBy[]): string {
  return imports.map((i) => i.label || i.slug).join(', ')
}

/** Le badge, sur une vignette ou une ligne : les imports en info-bulle. */
export function ImportedBadge({ imports }: { imports: CartoImportedBy[] | undefined }) {
  const { t } = useTranslation()
  if (!imports || imports.length === 0) return null
  return (
    <span className="badge carto-badge-imported" title={t('cartoImportedBy', { imports: importLabels(imports) })}>
      {t('cartoImported')}
    </span>
  )
}

/** Sur la fiche : « Importé par » et un lien vers l'onglet Imports de chaque type. */
export function ImportedLine({ imports }: { imports: CartoImportedBy[] | undefined }) {
  const { t } = useTranslation()
  if (!imports || imports.length === 0) return null
  return (
    <span className="carto-imported-line">
      <span className="badge carto-badge-imported">{t('cartoImported')}</span>{' '}
      <span className="muted small">{t('cartoImportedByLead')}</span>{' '}
      {imports.map((i, index) => (
        <span key={`${i.type}/${i.slug}`}>
          {index > 0 ? ', ' : ''}
          {/* La page du type ramène à la fiche (bug b2a1ef3b). */}
          <OriginLink to={`/cartographie/types/${encodeURIComponent(i.type)}?onglet=imports`}>{i.label || i.slug}</OriginLink>
        </span>
      ))}
    </span>
  )
}
