// Rendu Mermaid dans le navigateur, partagé par l'éditeur Markdown (aperçu d'un bloc
// ```mermaid) et la vue d'un diagramme collecté de l'explorateur raw (ticket
// ee2949c2). Aucun appel réseau : la bibliothèque `mermaid` du paquet rend le SVG.

let renderSeq = 0

/** Le SVG du diagramme Mermaid `source`. Rejette avec l'erreur de Mermaid (syntaxe…). */
export async function renderMermaid(source: string, idPrefix = 'mermaid-render'): Promise<string> {
  // Mermaid pèse lourd : chargé seulement quand un diagramme s'affiche.
  const { default: mermaid } = await import('mermaid')
  // `strict` : pas de HTML ni de script dans les libellés. `suppressErrorRendering` :
  // une erreur est rendue par l'écran, Mermaid n'insère pas son propre SVG d'erreur.
  mermaid.initialize({ startOnLoad: false, securityLevel: 'strict', suppressErrorRendering: true })
  renderSeq += 1
  const { svg } = await mermaid.render(`${idPrefix}-${renderSeq}`, source)
  return svg
}

/** Le message d'une erreur de rendu, à montrer tel quel. */
export function renderErrorMessage(err: unknown): string {
  return err instanceof Error ? err.message : String(err)
}
