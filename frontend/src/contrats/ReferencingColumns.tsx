import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api } from '../apiClient'
import type { ContratReferencingColumn } from '../apiClient'
import { useSpaceCapabilities } from '../spaceCapabilities'
import { contratVersionPath } from './paths'

// « Colonnes de contrats » sur la page d'une cible (epic 5be349e8, ticket 682eb892) : les
// colonnes des contrats de fichiers dont une métadonnée « Référence » (ticket f48544d8) vise
// ce référentiel, cette définition, cet objet ou ce modèle de la cartographie, ce dataset.
// Le serveur ne lit que les fichiers de métadonnées, jamais le contenu des versions.

/** Les genres de cible, tels que les métadonnées les écrivent (`contrats/column_metadata.py`). */
export type ReferenceKind = 'referentiel' | 'definition' | 'objet' | 'dataset' | 'modele'

/** Les colonnes qui référencent la cible `ref` (ou, pour les datasets, toute cible du domaine
 *  `domain` : une lecture par page de domaine, pas une par dataset). Sans `contrats:read`
 *  DANS cet espace, rien n'est demandé et la liste reste vide : un contrat que la personne ne
 *  peut pas lire n'apparaît pas, sans appel qui finirait en 403. La clé commence par
 *  `contrats`, comme les contrats possédés d'un objet : une écriture dans l'espace Contrats
 *  la relit. */
export function useReferencingColumns(
  spaceId: string,
  branchId: string,
  kind: ReferenceKind,
  target: { ref?: string; domain?: string },
): ContratReferencingColumn[] {
  const allowed = useSpaceCapabilities(spaceId).can('contrats:read')
  const wanted = Boolean(target.ref || target.domain)
  const found = useQuery({
    queryKey: ['contrats', spaceId, branchId, 'colonnes-referencantes', kind, target.ref ?? '', target.domain ?? ''],
    queryFn: () => api.getContratReferencingColumns(spaceId, branchId, kind, target),
    enabled: allowed && wanted,
  })
  return allowed ? (found.data?.columns ?? []) : []
}

/** Une ligne par colonne : le contrat (lien vers sa fiche, sur la version), la version, le
 *  fichier et la colonne. */
export function ReferencingColumnsList({ columns }: { columns: ContratReferencingColumn[] }) {
  const { t } = useTranslation()
  return (
    <ul className="carto-model-uses" aria-label={t('contratReferencingColumns')}>
      {columns.map((c) => (
        <li key={`${c.contract}/${c.version}/${c.file}/${c.column}/${c.target}`}>
          <Link to={contratVersionPath(c.contract, c.version)}>{c.contract_name}</Link>{' '}
          <span className="muted small">
            · {t('contratReferencingColumnWhere', { version: c.version, file: c.file, column: c.column })}
          </span>
        </li>
      ))}
    </ul>
  )
}

/** La section « Colonnes de contrats », absente quand aucune colonne ne vise la cible — comme
 *  les sections voisines (contrats possédés, définitions qui citent). */
export function ReferencingColumnsSection({
  spaceId,
  branchId,
  kind,
  targetRef,
}: {
  spaceId: string
  branchId: string
  kind: ReferenceKind
  targetRef: string
}) {
  const columns = useReferencingColumns(spaceId, branchId, kind, { ref: targetRef })
  return <ReferencingColumnsPanel columns={columns} />
}

/** Le panneau seul, pour une page qui a déjà lu les colonnes (l'onglet « Références » d'un
 *  objet les compte). */
export function ReferencingColumnsPanel({ columns }: { columns: ContratReferencingColumn[] }) {
  const { t } = useTranslation()
  if (columns.length === 0) return null
  return (
    <section className="panel carto-section" aria-label={t('contratReferencingColumns')}>
      <h2 className="carto-detail-title">{t('contratReferencingColumns')}</h2>
      <ReferencingColumnsList columns={columns} />
    </section>
  )
}

/** Sous une ligne de liste (un dataset d'un domaine) : la même liste, en petit, sans panneau. */
export function ReferencingColumnsInline({ columns }: { columns: ContratReferencingColumn[] }) {
  const { t } = useTranslation()
  if (columns.length === 0) return null
  return (
    <div className="small">
      {t('contratReferencingColumnsCount', { count: columns.length })}
      <ReferencingColumnsList columns={columns} />
    </div>
  )
}
