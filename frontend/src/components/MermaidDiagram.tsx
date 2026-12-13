import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { renderErrorMessage, renderMermaid } from './mermaidRender'

// Le dessin Mermaid de l'explorateur raw (ticket docflow ee2949c2), à part de sa page : la
// séquence PlantUML convertie (`PlantUmlSequenceDiagram`) s'en sert aussi, et l'importer
// depuis la page faisait une boucle page ↔ composant.

/** Rendu Mermaid d'un texte ; une erreur de syntaxe est montrée à la place du dessin. */
export function MermaidDiagram({ source }: { source: string }) {
  const { t } = useTranslation()
  const [rendered, setRendered] = useState<{ source: string; svg?: string; error?: string } | null>(null)
  useEffect(() => {
    let alive = true
    renderMermaid(source, 'raw-mermaid')
      .then((svg) => {
        if (alive) setRendered({ source, svg })
      })
      .catch((err: unknown) => {
        if (alive) setRendered({ source, error: renderErrorMessage(err) })
      })
    return () => {
      alive = false
    }
  }, [source])
  const current = rendered?.source === source ? rendered : null
  if (!current) {
    return (
      <p aria-busy="true">
        <span className="spinner" aria-hidden="true" /> {t('rawDiagram.rendering')}
      </p>
    )
  }
  if (current.error !== undefined) {
    return (
      <div className="raw-diagram-render-error" role="alert">
        <p className="text-danger">{t('rawDiagram.renderFailed')}</p>
        <pre className="raw-json">{current.error}</pre>
      </div>
    )
  }
  // SVG produit par Mermaid en `securityLevel: 'strict'` (libellés échappés).
  return <div className="raw-diagram-render" dangerouslySetInnerHTML={{ __html: current.svg ?? '' }} />
}
