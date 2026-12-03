// Adresses de la section « Définitions » (epic b4ec4298, ticket 2b3be079), partagées par
// ses écrans et par les pages qui renvoient à une définition.

export const DEFINITIONS_PATH = '/definitions'
export const NEW_DEFINITION_PATH = `${DEFINITIONS_PATH}/nouvelle`

/** La clé des lectures du glossaire (react-query) : l'invalider les relit toutes. */
export const DEFINITIONS_QUERY = 'definitions'

export function definitionPath(key: string): string {
  return `${DEFINITIONS_PATH}/${encodeURIComponent(key)}`
}

const FILE = /^definitions\/([a-z0-9]+(?:-[a-z0-9]+)*)\.yaml$/

/** La fiche d'une définition d'après le chemin de son fichier (page de publication), ou null. */
export function definitionFilePage(path: string): string | null {
  const match = FILE.exec(path)
  return match ? definitionPath(match[1]) : null
}
