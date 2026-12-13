import { Suspense } from 'react'
import { lazyChunk } from '../lazyChunk'

// Visionneuse de texte en lecture seule, colorée (Monaco, ticket a29fd1ec).
// Chargée à la demande : Monaco pèse lourd, les autres pages n'en paient rien.
const CodeViewerMonaco = lazyChunk(() => import('./CodeViewerMonaco'))

/** Les colorations disponibles (grammaires importées dans `monaco/setup`). JSON se lit avec
 * la coloration YAML (JSON est du YAML) : la grammaire JSON de Monaco exige son travailleur. */
export type CodeLanguage = 'yaml' | 'xml' | 'graphql' | 'plaintext'

/** La coloration d'un fichier d'après son nom. Gael (13/12/2026) : « assure-toi que tous les
 * types que l'on sait lire dans Ossie s'affichent correctement » — un WSDL ou un schéma
 * GraphQL coloré comme du YAML ne l'était pas. Un diagramme (PlantUML, Mermaid) n'a pas de
 * grammaire dans Monaco : texte simple plutôt qu'une coloration YAML trompeuse. */
export function codeLanguageOf(path: string): CodeLanguage {
  const name = path.toLowerCase()
  if (/\.(graphql|graphqls|gql)$/.test(name)) return 'graphql'
  if (/\.(wsdl|xml|xsd)$/.test(name)) return 'xml'
  if (/\.(puml|plantuml|pu|iuml|mmd|mermaid)$/.test(name)) return 'plaintext'
  return 'yaml'
}

export function CodeViewer({
  value,
  label,
  maxHeight = 640,
  language = 'yaml',
}: {
  value: string
  label: string
  /** Hauteur maximale en pixels ; en deçà, la hauteur suit le texte. */
  maxHeight?: number
  language?: CodeLanguage
}) {
  return (
    // En attendant Monaco, le texte brut : rien ne clignote à vide.
    <Suspense fallback={<pre className="raw-json">{value}</pre>}>
      <CodeViewerMonaco value={value} label={label} maxHeight={maxHeight} language={language} />
    </Suspense>
  )
}
