import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api } from '../apiClient'
import type { CartoDetailStandard, CartoTypeSummary } from '../apiClient'

// Diagrammes associables (ticket 2e089666, epic « Cartographie — types et objets ») : un
// type accepte une liste de standards de détail (`x-details` : BPMN, DMN, séquence). Ce
// module dit qui accepte quoi, pour les fenêtres « Rattacher », la fiche d'un objet et la
// note « aucun type n'accepte… » des écrans Processus, Décisions et Séquences.

/** Les standards dans l'ordre de la liste fermée du serveur. */
export const DETAIL_STANDARDS: CartoDetailStandard[] = ['bpmn', 'dmn', 'sequence']

/** L'adresse de la liste des types (comme l'écran Cartographie, sans en dépendre : cet
 * écran importe les onglets). */
const TYPES_LIST_PATH = '/cartographie/types'

/** L'objet (ou le type) accepte-t-il ce standard de détail ? */
export function acceptsDetail(item: { details?: CartoDetailStandard[] }, standard: CartoDetailStandard): boolean {
  return (item.details ?? []).includes(standard)
}

/** Ce qu'un diagramme de ce standard peut détailler, pour les fenêtres « Rattacher » et
 * de création : les objets dont le type accepte le standard, par nom. */
export function detailChoices(
  objects: { key: string; ref: string; name: string; details?: CartoDetailStandard[] }[],
  standard: CartoDetailStandard,
): { key: string; ref: string; name: string }[] {
  return objects
    .filter((o) => acceptsDetail(o, standard))
    .map((o) => ({ key: o.key, ref: o.ref, name: o.name }))
    .sort((a, b) => a.name.localeCompare(b.name))
}

/** Les types de l'espace qui acceptent ce standard, par libellé. */
export function typesAccepting(types: CartoTypeSummary[], standard: CartoDetailStandard): CartoTypeSummary[] {
  return types
    .filter((ty) => acceptsDetail(ty, standard))
    .sort((a, b) => a.title.localeCompare(b.title, 'fr') || a.slug.localeCompare(b.slug))
}

/** Les types de l'espace qui acceptent ce standard (liste des types, gardée par react-query
 * sous la même clé que l'écran Types). */
export function useTypesAccepting(spaceId: string, branchId: string, standard: CartoDetailStandard) {
  const types = useQuery({
    queryKey: ['carto-types', spaceId, branchId],
    queryFn: () => api.listCartoTypes(spaceId, branchId),
  })
  // Rien tant que la liste n'est pas lue (ou si elle ne l'est pas) : la ligne ne s'affiche pas.
  const listed = types.data?.types
  return Array.isArray(listed) ? typesAccepting(listed, standard) : undefined
}

/** Seulement quand aucun type n'accepte ce genre de diagramme : « Aucun type n'accepte les
 * diagrammes de séquence » et le lien vers la liste des types. La ligne « Se rattache à :
 * Interaction applicative, … » a été retirée de l'en-tête et des vignettes (Gael,
 * 19/12/2026 : « ça ne sert à rien ») ; le rattachement se voit dans « détail de ».
 * `compact` : la ligne d'une vignette (sans lien vers la liste). */
export function AttachableTypes({
  standard,
  types,
  compact = false,
}: {
  standard: CartoDetailStandard
  types: CartoTypeSummary[] | undefined
  compact?: boolean
}) {
  const { t } = useTranslation()
  if (types === undefined || types.length > 0) return null
  return (
    <p className={`carto-attachable${compact ? ' muted small' : ''}`} role="note">
      {t(`cartoAttachesToNone_${standard}`)}
      {compact ? null : (
        <>
          {' '}
          <Link to={TYPES_LIST_PATH} className="carto-over-cover">
            {t('cartoAttachesToTypes')}
          </Link>
        </>
      )}
    </p>
  )
}
