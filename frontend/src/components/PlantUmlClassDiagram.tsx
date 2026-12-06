import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { ClassDiagram } from './ClassDiagram'
import { convertPlantUml } from '../urbanClass'
import type { ClassComponentError } from '../urbanClass'

// Un diagramme de classes PlantUML collecté, dessiné par `<urban-class>` en lecture seule
// (ticket docflow bdc64705). La conversion PlantUML → Mermaid est faite par le composant
// (`convertPlantUml`, voir urbanClass.ts) : Ossie ne réécrit rien du texte, il donne au
// dessin ce que le composant a converti et dit ce qu'il a laissé de côté.
//
// - Avertissements (une construction non convertie : `skinparam`, `title`, séparateur de
//   compartiments…) : listés au-dessus du dessin, avec leur ligne. Les lignes comptent
//   dans le texte de la copie, celui de l'onglet « Texte source ».
// - Échec complet (texte illisible, ou pas un diagramme de classes pour le composant) :
//   la cause et le texte source, sans créer `<urban-class>` — comme un diagramme mal formé.
//
// La conversion passe par TanStack Query, clé = le texte : le même texte donne le même
// dessin à chaque ouverture, et une conversion tardive n'écrase jamais celle d'un autre
// diagramme ouvert entre-temps.

interface Props {
  /** Le texte PlantUML de la copie collectée, tel quel. */
  text: string
  /** Nom de la zone du dessin, pour les lecteurs d'écran. */
  label: string
}

/** Le message d'un échec de conversion, avec sa ligne quand le composant la donne. */
function failure(error: unknown): string {
  const found = error as ClassComponentError | null
  const message = found instanceof Error ? found.message : String(error)
  return typeof found?.line === 'number' ? `line ${found.line}: ${message}` : message
}

export function PlantUmlClassDiagram({ text, label }: Props) {
  const { t } = useTranslation()
  const conversion = useQuery({
    queryKey: ['plantumlClassConversion', text],
    queryFn: () => convertPlantUml(text),
    staleTime: Infinity,
    retry: false,
  })
  if (conversion.isPending) {
    return (
      <p aria-busy="true">
        <span className="spinner" aria-hidden="true" /> {t('rawDiagram.rendering')}
      </p>
    )
  }
  if (conversion.isError) {
    return (
      <div className="raw-diagram-render-error" role="alert">
        <p className="text-danger">{t('rawDiagram.plantumlConvertFailed')}</p>
        <pre className="raw-json">{failure(conversion.error)}</pre>
        <pre className="raw-json">{text}</pre>
      </div>
    )
  }
  const { mermaid, warnings } = conversion.data
  return (
    <>
      {warnings.length > 0 ? (
        <div className="banner banner-warn" role="status">
          <p>{t('rawDiagram.plantumlWarnings', { count: warnings.length })}</p>
          <ul className="raw-diagram-warnings">
            {warnings.map((w, index) => (
              <li key={`${w.line}-${index}`}>{t('rawDiagram.plantumlWarning', { line: w.line, message: w.message })}</li>
            ))}
          </ul>
        </div>
      ) : null}
      <ClassDiagram mermaid={mermaid} extend={null} label={label} readOnly />
    </>
  )
}
