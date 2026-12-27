// Faire télécharger un texte déjà chargé dans la page (un contrat, un document), sans
// nouvel appel au serveur : un fichier construit dans le navigateur, sous le nom donné.

/** Le dernier segment d'un chemin (`docs/api/openapi.yaml` → `openapi.yaml`). */
export function baseName(path: string): string {
  return path.split('/').filter(Boolean).pop() ?? path
}

export function downloadText(filename: string, text: string, type = 'text/plain;charset=utf-8'): void {
  downloadBlob(filename, new Blob([text], { type }))
}

/** Le même téléchargement pour un contenu déjà en `Blob` (une image PNG, par exemple). */
export function downloadBlob(filename: string, blob: Blob): void {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

/** Le nom d'un fichier dans l'en-tête `Content-Disposition` d'une réponse : le nom exact en
 * UTF-8 (`filename*=UTF-8''…`, RFC 6266) d'abord, sinon le nom de repli (`filename="…"`) ;
 * vide si l'en-tête n'en donne pas. */
export function dispositionFilename(header: string | null): string {
  if (!header) return ''
  const exact = /filename\*\s*=\s*UTF-8''([^;]+)/i.exec(header)
  if (exact?.[1]) {
    try {
      return decodeURIComponent(exact[1].trim())
    } catch {
      // Encodage invalide : le nom de repli.
    }
  }
  const quoted = /filename\s*=\s*"([^"]*)"/i.exec(header)
  if (quoted) return quoted[1] ?? ''
  const bare = /filename\s*=\s*([^;]+)/i.exec(header)
  return bare?.[1]?.trim() ?? ''
}
