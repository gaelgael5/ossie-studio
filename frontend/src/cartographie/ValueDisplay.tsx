import { useQuery } from '@tanstack/react-query'
import { api } from '../apiClient'
import type { CartoDisplay } from '../apiClient'
import { ValueIcon } from '../components/ValueIcon'

export { ValueIcon }

// Affichage personnalisé d'une propriété contrainte sur un référentiel (ticket 65cacaec,
// Gael : « en fonction de la valeur ajouter une icone spécifique et en couleur »). Les
// icônes viennent du référentiel `icones` de l'espace : leur tracé y est une donnée, on
// en ajoute comme dans n'importe quel référentiel. Le tracé passe par l'attribut `d`
// d'un <path> (jamais du HTML injecté) : une valeur hostile ne peut rien exécuter. Les
// icônes sont pleines (Gael : « que les icones soient pleins ») : remplies de leur
// couleur, règle evenodd pour les découpes.

export function useCartoDisplay(spaceId: string, branchId: string, typeSlug: string) {
  return useQuery({
    queryKey: ['carto-display', spaceId, branchId, typeSlug],
    queryFn: () => api.getCartoDisplay(spaceId, branchId, typeSlug),
    enabled: Boolean(typeSlug),
  })
}

/** L'icône réglée pour cette valeur de la propriété ; null : aucune (ou icône disparue
 *  du référentiel, la valeur s'affiche alors comme avant). */
export function displayOf(
  display: CartoDisplay | undefined,
  property: string,
  value: unknown,
): { svg: string; color: string; label: string } | null {
  if (!display?.icons || value === undefined || value === null || value === '') return null
  const rule = display.rules.find((r) => r.property === property && r.value === String(value))
  const icon = rule ? display.icons.find((i) => i.code === rule.icon) : undefined
  return rule && icon ? { svg: icon.svg, color: rule.color, label: icon.label } : null
}
