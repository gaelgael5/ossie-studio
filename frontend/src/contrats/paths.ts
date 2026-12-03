// Adresses de l'espace Contrats (tickets 872a2cd7, 38b57b11), partagées par ses écrans
// et par la fiche d'une relation Flux.

export const CONTRATS_PATH = '/contrats'

export function contratPath(key: string): string {
  return `${CONTRATS_PATH}/${encodeURIComponent(key)}`
}

/** Le paramètre d'adresse qui ouvre un document sur la fiche du contrat. */
export const CONTRAT_DOCUMENT_PARAM = 'document'

/** La fiche d'un contrat, ce document ouvert (« Employé dans » d'une définition, ticket c56a976a). */
export function contratDocumentPath(key: string, documentKey: string): string {
  return `${contratPath(key)}?${new URLSearchParams({ [CONTRAT_DOCUMENT_PARAM]: documentKey }).toString()}`
}
