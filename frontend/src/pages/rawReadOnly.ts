import { createContext, useContext } from 'react'

/**
 * Source explorée en lecture seule (ticket 490a4b3c) : collectée dans l'espace mais
 * déclarée dans le brouillon de quelqu'un d'autre. L'explorateur la montre à qui a
 * `sources:read` ; rien ne s'y écrit (retenir, champs exposés, ancres, rétention d'un
 * dossier), sauf le retrait et le rétablissement d'un tag ou d'une classification posés
 * par règle (décision de Gael, ticket 15183a72), qui ne lisent pas ce contexte. Contexte plutôt que propriété : les gestes d'écriture sont dans des
 * composants profonds (aperçu, vue exclusive, vue « Application »), et un oubli de
 * transmission rouvrirait un bouton. Le serveur refuse de toute façon.
 */
export const RawReadOnlyContext = createContext<boolean | 'pending'>(false)

/**
 * Gestes de curation (retenir, champs exposés, rétention d'un dossier) fermés. Une source
 * en attente de publication (`'pending'`, ticket 15183a72) se cure : la décision de Gael
 * y permet la curation, et la publication attendra celle de la source.
 */
export function useRawReadOnly(): boolean {
  return useContext(RawReadOnlyContext) === true
}

/**
 * Ancres des vues de module et mise en page du diagramme de classes fermées : sur toute
 * source que la vue ne déclare pas, en attente comprise. Le serveur ne les écrit que sur
 * une source déclarée (`raw_explorer_object_not_found` sinon), et la décision du ticket
 * 15183a72 ne les ouvre pas.
 */
export function useRawViewsReadOnly(): boolean {
  return useContext(RawReadOnlyContext) !== false
}
