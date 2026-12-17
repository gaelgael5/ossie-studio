// Adresses de l'espace Contrats (tickets 872a2cd7, 38b57b11), partagées par ses écrans
// et par la fiche d'une relation Flux.

export const CONTRATS_PATH = '/contrats'
/** Un domaine de contrats (Gael, 07/12/2026) : deux segments, jamais la fiche d'un contrat (`/contrats/<clé>`). */
export function contratDomainPath(slug: string): string {
  return `${CONTRATS_PATH}/domaines/${encodeURIComponent(slug)}`
}

export function contratPath(key: string): string {
  return `${CONTRATS_PATH}/${encodeURIComponent(key)}`
}

// Un fichier à plat d'un contrat : `contrats/<domaine>.<clé en minuscules>.<nature>`.
const FILE = /^contrats\/[a-z0-9]+(?:-[a-z0-9]+)*\.([a-z0-9]+(?:-[a-z0-9]+)*)\.[^/]+$/

/** La fiche du contrat d'après le chemin d'un de ses fichiers (page de publication), ou null.
 * Une clé de contrat n'a que des majuscules, des chiffres et des tirets : la remettre en
 * majuscules retrouve la clé exacte que le nom du fichier a mise en minuscules. */
export function contratFilePage(path: string): string | null {
  const match = FILE.exec(path)
  return match ? contratPath(match[1].toUpperCase()) : null
}

/** Le paramètre d'adresse qui ouvre un document sur la fiche du contrat. */
export const CONTRAT_DOCUMENT_PARAM = 'document'

/** Le paramètre d'adresse qui ouvre une version sur la fiche du contrat (sa référence : nom, vue comprise). */
export const CONTRAT_VERSION_PARAM = 'version'

/** La fiche d'un contrat, cette version ouverte (« Afficher la dernière version » du menu d'une vignette). */
export function contratVersionPath(key: string, versionRef: string): string {
  return `${contratPath(key)}?${new URLSearchParams({ [CONTRAT_VERSION_PARAM]: versionRef }).toString()}`
}

/** La fiche d'un contrat, ce document ouvert (« Employé dans » d'une définition, ticket c56a976a). */
export function contratDocumentPath(key: string, documentKey: string): string {
  return `${contratPath(key)}?${new URLSearchParams({ [CONTRAT_DOCUMENT_PARAM]: documentKey }).toString()}`
}
