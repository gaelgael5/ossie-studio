// Résolution d'un `!include` local (ticket docflow 035c5fe0), même règle que la collecte
// (`backend/src/ossie_studio/parsers/plantuml.py`, `resolve_include`, ticket eb301079) :
// le moteur demande un fichier par son chemin tel qu'écrit et par l'identifiant du
// fichier qui l'inclut ; la page le cherche parmi les fichiers collectés.

/** Le chemin, dans la source, de `target` cité par le fichier `including` (relatif à son
 * dossier) ; null s'il sort de la source (chemin absolu, lecteur Windows, `..` au-dessus de
 * la racine). Un tel fichier n'est jamais fourni au moteur. */
export function resolveInclude(including: string, target: string): string | null {
  const written = target.replace(/\\/g, '/')
  if (written.startsWith('/') || /^[a-z]:\//i.test(written)) return null
  const parts = including.split('/').slice(0, -1)
  for (const part of written.split('/')) {
    if (part === '' || part === '.') continue
    if (part === '..') {
      if (parts.length === 0) return null
      parts.pop()
    } else parts.push(part)
  }
  return parts.length ? parts.join('/') : null
}
