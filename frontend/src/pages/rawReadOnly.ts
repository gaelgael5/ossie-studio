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
export const RawReadOnlyContext = createContext(false)

export function useRawReadOnly(): boolean {
  return useContext(RawReadOnlyContext)
}
