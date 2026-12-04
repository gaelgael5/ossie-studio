// Adresses de l'espace « Documentation » (epic 7609b4d5), partagées par son écran et par
// les pages qui renvoient à un document (page de publication, thèmes).

export const DOCUMENTATION_PATH = '/documentation'

/** La clé des lectures de l'espace Documentation (react-query) : l'invalider les relit toutes. */
export const DOCUMENTATION_QUERY = 'documentation'

/** Le paramètre d'URL qui porte le document ouvert (son identité, `<répertoire>/<slug>`). */
export const DOC_PARAM = 'doc'

/** L'écran de la Documentation ouvert sur un document, d'après son identité. */
export function documentationDocPath(id: string): string {
  return `${DOCUMENTATION_PATH}?${DOC_PARAM}=${encodeURIComponent(id)}`
}

const SLUG = '[a-z0-9]+(?:-[a-z0-9]+)*'
// Les fichiers d'un document : son Markdown, son annexe (copie de raw), ou son lien.
const FILE = new RegExp(`^documentation/((?:${SLUG}/)*${SLUG})(?:\\.md|\\.extend\\.yaml|\\.link\\.yaml)$`)

/** L'identité du document dont `path` est un fichier (chemin depuis la racine du dépôt), ou null. */
export function documentIdOfFile(path: string): string | null {
  const match = FILE.exec(path)
  return match ? match[1] : null
}

/** L'écran d'un document d'après le chemin d'un de ses fichiers (page de publication), ou null. */
export function documentationFilePage(path: string): string | null {
  const id = documentIdOfFile(path)
  return id === null ? null : documentationDocPath(id)
}
