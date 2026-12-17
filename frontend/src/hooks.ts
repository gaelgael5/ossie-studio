import { useQuery } from '@tanstack/react-query'
import { api, type SessionState } from './apiClient'

export function useSession() {
  return useQuery<SessionState>({ queryKey: ['session'], queryFn: api.session })
}

/** Les capacités **globales** du compte, pour les écrans d'administration (utilisateurs,
 * profils, équipes, clés, secrets, connexions, OIDC, création d'espace).
 *
 * Volontairement pas `sessionCapabilities` : celle-ci ajoute l'union des capacités gagnées
 * sur un espace, juste pour ouvrir un menu ; un bouton d'écriture, lui, appelle une route
 * qui exige la capacité globale. Un administrateur reçoit déjà toutes les capacités dans
 * `capabilities`. Tant que la session n'est pas lue : rien n'est permis, pour ne jamais
 * montrer un bouton que le serveur refusera. */
export function useGlobalCan(): (capability: string) => boolean {
  const capabilities = useSession().data?.capabilities ?? []
  return (capability) => capabilities.includes(capability)
}
