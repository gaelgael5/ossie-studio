// Le paquet @plantuml/core ne publie pas de types : sa surface publique, d'après son
// README (version 1.2026.10).
declare module '@plantuml/core' {
  export function renderToString(
    lines: string[],
    onSuccess: (svg: string) => void,
    onError: (message: string) => void,
    options?: { dark?: boolean; maxSvgSize?: number } | null,
  ): void
}

// Fichiers d'accompagnement : scripts dont seul l'effet compte (variables globales).
declare module '@plantuml/core/viz-global.js'
declare module '@plantuml/core/themes.js'
declare module '@plantuml/core/openiconic.js'
