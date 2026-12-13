import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { loadUrbanSequence, sequenceErrorOf } from '../cartographie/urbanSequence'
import type { PlantUmlWarning } from '../cartographie/urbanSequence'
import { MermaidDiagram } from './MermaidDiagram'

// Une séquence PlantUML dans l'explorateur raw (Gael, 13/12/2026 : « un document PUML ne
// s'affiche pas correctement dans les RAW »). Convertie en Mermaid par `fromPlantUml` du
// composant urban-sequence (la conversion de l'import d'une séquence), puis dessinée par
// Mermaid comme les diagrammes Mermaid collectés : aucun serveur de rendu PlantUML. Ce que
// la conversion laisse de côté (séparateurs `==`, stéréotype `entity`…) est dit au-dessus
// du dessin, ligne par ligne, comme pour les classes (`PlantUmlClassDiagram`) : le dessin
// n'est pas tout le fichier, et il faut le savoir.

type State =
  | { text: string; mermaid: string; warnings: PlantUmlWarning[] }
  | { text: string; error: string }

export function PlantUmlSequenceDiagram({ text }: { text: string }) {
  const { t } = useTranslation()
  const [state, setState] = useState<State | null>(null)
  useEffect(() => {
    let alive = true
    loadUrbanSequence()
      .then((module) => {
        const converted = module.fromPlantUml(text)
        if (alive) setState({ text, mermaid: converted.mermaid, warnings: converted.warnings })
      })
      .catch((err: unknown) => {
        if (alive) setState({ text, error: sequenceErrorOf(err).message })
      })
    return () => {
      alive = false
    }
  }, [text])
  const current = state?.text === text ? state : null
  if (!current) {
    return (
      <p aria-busy="true">
        <span className="spinner" aria-hidden="true" /> {t('rawDiagram.rendering')}
      </p>
    )
  }
  if ('error' in current) {
    return (
      <div className="raw-diagram-render-error" role="alert">
        <p className="text-danger">{t('rawDiagram.plantumlConvertFailed')}</p>
        <pre className="raw-json">{current.error}</pre>
      </div>
    )
  }
  return (
    <>
      {current.warnings.length > 0 ? (
        <div className="banner banner-warn" role="status">
          <p>{t('rawDiagram.plantumlWarnings', { count: current.warnings.length })}</p>
          <ul className="raw-diagram-warnings">
            {current.warnings.map((w, index) => (
              <li key={`${w.line}-${index}`}>{t('rawDiagram.plantumlWarning', { line: w.line, message: w.message })}</li>
            ))}
          </ul>
        </div>
      ) : null}
      <MermaidDiagram source={current.mermaid} />
    </>
  )
}
