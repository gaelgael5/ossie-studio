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
