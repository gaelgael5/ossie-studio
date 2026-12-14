import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { CodeViewer } from './CodeViewer'
import { renderPlantUml } from '../plantuml/render'
import type { PlantUmlError, PlantUmlInclude, PlantUmlOutcome, PlantUmlWarning } from '../plantuml/types'

// Un diagramme PlantUML de tout genre, dessiné par le moteur officiel dans le navigateur
// (ticket docflow 035c5fe0 ; Gael, 14/12/2026 : « Dans les raws on a des diagrammes
// PlantUML. L'application ne permet pas de les visualiser. »). Les avertissements de
// lecture au-dessus du dessin ; sans dessin, un message court puis le texte source.

function warningText(t: TFunction, warning: PlantUmlWarning): string {
  const message = t(`plantumlRender.warning.${warning.code}`, warning.params)
  return warning.line > 0 ? t('plantumlRender.atLine', { line: warning.line, message }) : message
}

function errorText(t: TFunction, error: PlantUmlError): string {
  const message = t(`plantumlRender.error.${error.code}`, error.params)
  return error.line > 0 ? t('plantumlRender.atLine', { line: error.line, message }) : message
}

export function PlantUmlDiagram({
  text,
  origin,
  includes,
  missingIncludes,
  label,
}: {
  text: string
  /** Fichier d'origine du diagramme dans la source : base de ses `!include` relatifs. */
  origin: string
  includes: PlantUmlInclude[]
  /** Fichiers inclus que la collecte n'a pas trouvés (ticket eb301079). */
  missingIncludes: string[]
  label: string
}) {
  const { t } = useTranslation()
  const [rendered, setRendered] = useState<{ text: string; outcome: PlantUmlOutcome } | null>(null)
  useEffect(() => {
    let alive = true
    void renderPlantUml({ text, origin, includes }).then((outcome) => {
      if (alive) setRendered({ text, outcome })
    })
    return () => {
      alive = false
    }
  }, [text, origin, includes])
  const current = rendered?.text === text ? rendered.outcome : null
  if (!current) {
    return (
      <p aria-busy="true">
        <span className="spinner" aria-hidden="true" /> {t('rawDiagram.rendering')}
      </p>
    )
  }
  const warnings = [
    ...missingIncludes.map((path) => t('plantumlRender.warning.include_missing', { path })),
    ...current.warnings.map((w) => warningText(t, w)),
  ]
  return (
    <>
      {warnings.length > 0 ? (
        <div className="banner banner-warn" role="status">
          <p>{t('plantumlRender.warnings', { count: warnings.length })}</p>
          <ul className="raw-diagram-warnings">
            {warnings.map((w, index) => (
              <li key={index}>{w}</li>
            ))}
          </ul>
        </div>
      ) : null}
      {'svg' in current ? (
        // SVG nettoyé par DOMPurify (`plantuml/sanitize.ts`) : ni script, ni ressource extérieure.
        <div className="raw-diagram-render" role="img" aria-label={label} dangerouslySetInnerHTML={{ __html: current.svg }} />
      ) : (
        <>
          <p className="text-danger" role="alert">
            {t('plantumlRender.notDrawn', { reason: errorText(t, current.error) })}
          </p>
          <CodeViewer value={text} label={label} maxHeight={760} language="plaintext" />
        </>
      )}
    </>
  )
}
