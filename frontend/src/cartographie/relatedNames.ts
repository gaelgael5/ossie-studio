import { useCallback } from 'react'
import { api } from '../apiClient'
import type { RelatedNames } from '../diagramNavigator'

// Les objets reliés, pour la recherche dans un diagramme (Ctrl/Commande + F). Gael :
// « possibilité de rechercher sur le nom de l'objet lié ». Un objet posé sur un diagramme se
// trouve aussi par le nom d'un objet que la cartographie lui relie par une relation, dessiné
// ou non : la page donne à son éditeur de quoi demander ces noms au serveur, pour la branche
// qu'elle affiche. La règle de recherche (`linkedSearch`) ne les demande qu'une fois par
// diagramme ouvert, à l'ouverture de la fenêtre de recherche.

/** De quoi lire, sur le serveur, les noms des objets reliés à des objets de la cartographie
 * (désignés `type/CLÉ`, ou par leur clé seule) dans la vue de la personne. */
export function useRelatedNames(spaceId: string, branchId: string): RelatedNames {
  return useCallback(
    async (objects) => {
      const { related } = await api.cartoRelatedObjects(spaceId, branchId, objects)
      return Object.fromEntries(Object.entries(related).map(([object, found]) => [object, found.map((o) => o.name)]))
    },
    [spaceId, branchId],
  )
}
