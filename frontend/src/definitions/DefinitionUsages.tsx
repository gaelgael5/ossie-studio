import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api } from '../apiClient'
import { cartoObjectPath } from '../cartographie/ObjectsTab'
import { contratDocumentPath } from '../contrats/paths'
import { ReferencingColumnsList, useReferencingColumns } from '../contrats/ReferencingColumns'

// « Employé dans » sur la fiche d'une définition (epic b4ec4298, ticket c56a976a) : les
// documents rédigés des contrats et les objets de la cartographie dont le texte emploie le
// terme ou un synonyme. Le serveur les repère dans l'index des documents, tenu à jour à
// chaque enregistrement, avec tout le glossaire (le plus long terme l'emporte) : un terme
// ajouté apparaît sans réenregistrer les textes. Distinct des « Objets concernés » (liens
// posés à la main, ticket 8b25f7c6) : un objet peut figurer dans les deux rubriques.

// Ticket 682eb892 : les colonnes de contrats dont une métadonnée « Référence » vise la
// définition complètent cette rubrique plutôt que d'en ouvrir une autre (consigne du ticket :
// « Employé dans » est du même esprit). Elles sont posées à la main, pas repérées dans un
// texte : une liste à part, sous son titre, qui ne dépend pas du repérage.

/** La rubrique « Employé dans », en lecture. Absente tant que rien n'est cherché (sans
 *  `contrats:read` ni `cartographie:read`, ou glossaire sans aucun mot à repérer) et
 *  qu'aucune colonne de contrat ne référence la définition. */
export function DefinitionUsagesSection({
  spaceId,
  branchId,
  definitionKey,
}: {
  spaceId: string
  branchId: string
  definitionKey: string
}) {
  const { t } = useTranslation()
  const usages = useQuery({
    // Sous la clé de la fiche : relue avec elle après une écriture.
    queryKey: ['definition', spaceId, branchId, definitionKey, 'emplois'],
    queryFn: () => api.getDefinitionUsages(spaceId, branchId, definitionKey),
  })
  const columns = useReferencingColumns(spaceId, branchId, 'definition', { ref: definitionKey })
  const data = usages.data
  const searched = Boolean(data && (data.documents || data.objects))
  if (!searched && columns.length === 0) return null
  const documents = data?.documents ?? []
  const objects = data?.objects ?? []
  return (
    <section className="panel carto-section" aria-label={t('definitionUsages')}>
      <h2 className="carto-detail-title">{t('definitionUsages')}</h2>
      {searched ? <p className="muted small">{t('definitionUsagesHint')}</p> : null}
      {searched && documents.length === 0 && objects.length === 0 ? <p className="muted">{t('definitionUsagesNone')}</p> : null}
      {documents.length > 0 ? (
        <ul className="carto-model-uses" aria-label={t('definitionUsagesDocuments')}>
          {documents.map((d) => (
            <li key={`${d.contract}/${d.key}`}>
              <Link to={contratDocumentPath(d.contract, d.key)}>{d.subject}</Link>{' '}
              <span className="carto-layer-chip">{t('definitionUsageContract', { name: d.contract_name })}</span>{' '}
              <span className="pill carto-key">{d.key}</span>
            </li>
          ))}
        </ul>
      ) : null}
      {objects.length > 0 ? (
        <ul className="carto-model-uses" aria-label={t('definitionUsagesObjects')}>
          {objects.map((o) => (
            <li key={o.ref}>
              <Link to={cartoObjectPath(o.ref)}>{o.name || o.key}</Link>{' '}
              <span className="carto-layer-chip">{o.type_title}</span> <span className="pill carto-key">{o.key}</span>
              {o.relation ? <span className="muted small"> · {t('definitionObjectRelation')}</span> : null}
            </li>
          ))}
        </ul>
      ) : null}
      {columns.length > 0 ? (
        <>
          <h3 className="field-label">{t('contratReferencingColumns')}</h3>
          <ReferencingColumnsList columns={columns} />
        </>
      ) : null}
    </section>
  )
}
