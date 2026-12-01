// Adresses de l'espace Contrats (tickets 872a2cd7, 38b57b11), partagées par ses écrans
// et par la fiche d'une relation Flux.

export const CONTRATS_PATH = '/contrats'

export function contratPath(key: string): string {
  return `${CONTRATS_PATH}/${encodeURIComponent(key)}`
}
