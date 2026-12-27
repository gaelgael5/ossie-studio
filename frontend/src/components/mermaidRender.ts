// Rendu Mermaid dans le navigateur, partagé par l'éditeur Markdown (aperçu d'un bloc
// ```mermaid) et la vue d'un diagramme collecté de l'explorateur raw (ticket
// ee2949c2). Aucun appel réseau : la bibliothèque `mermaid` du paquet rend le SVG.
//
// Une image distante d'un libellé ou d'une forme n'est pas chargée (ticket 06cf8e16) : elle
// devient un lien vers son adresse (remoteMedia.ts). La règle est posée sur le nettoyage des
// libellés par Mermaid (avant leur insertion dans la page, où l'image partirait déjà), puis
// sur le SVG rendu.

import DOMPurify from 'dompurify'
import { guardSanitizer, withoutRemoteMedia } from './remoteMedia'

let renderSeq = 0

// Mermaid 12 a changé l'apparence par défaut (thème, style des formes, disposition ELK, largeur
// des libellés). Ces réglages gardent le dessin d'avant, pour que les diagrammes déjà écrits ne
// bougent pas. Un diagramme peut toujours les changer dans son propre en-tête `config`.
const APPARENCE_STABLE = {
  theme: 'default',
  look: 'classic',
  layout: 'dagre',
  flowchart: { wrappingWidth: 200, minNodeWidth: 0 },
  state: { wrappingWidth: 200, minNodeWidth: 0 },
} as const

/** Le SVG du diagramme Mermaid `source`. Rejette avec l'erreur de Mermaid (syntaxe…). */
export async function renderMermaid(source: string, idPrefix = 'mermaid-render'): Promise<string> {
  // Mermaid pèse lourd : chargé seulement quand un diagramme s'affiche.
  const { default: mermaid } = await import('mermaid')
  // `strict` : pas de HTML ni de script dans les libellés. `suppressErrorRendering` :
  // une erreur est rendue par l'écran, Mermaid n'insère pas son propre SVG d'erreur.
  mermaid.initialize({
    startOnLoad: false,
    securityLevel: 'strict',
    suppressErrorRendering: true,
    ...APPARENCE_STABLE,
  })
  guardSanitizer(DOMPurify)
  renderSeq += 1
  const { svg } = await mermaid.render(`${idPrefix}-${renderSeq}`, source)
  // Le SVG est inséré par `innerHTML` : relu comme du HTML, dans un document inerte.
  return withoutRemoteMedia(svg, 'text/html')
}

/** Le message d'une erreur de rendu, à montrer tel quel. */
export function renderErrorMessage(err: unknown): string {
  return err instanceof Error ? err.message : String(err)
}
