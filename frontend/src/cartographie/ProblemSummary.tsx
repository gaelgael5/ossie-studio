import { useTranslation } from 'react-i18next'
import type { SaveProblem } from './TypeInspector'

/** Exemples d'objets cités sur la ligne d'un groupe ; le reste est replié. */
export const SAMPLE = 5

export interface ProblemGroup {
  field: string
  code: string
  detail?: string
  /** Les objets concernés (nom de fichier sans extension), vide pour un problème du type. */
  objects: string[]
}

function objectOf(path: string): string {
  return path.split('/').pop()?.replace(/\.ya?ml$/, '') ?? path
}

/**
 * Les refus du serveur regroupés par propriété et par cause (bug af5b30cf, Gael :
 * « l'affichage des erreurs rend la page illisible … il faut synthétiser ») : une
 * propriété requise ajoutée à un type de 59 objets donnait 59 lignes identiques.
 * Le détail ne compte que pour les relations, où il distingue les cas. `typePath` :
 * un problème posé sur le fichier du type lui-même ne cite aucun objet.
 */
export function groupProblems(problems: readonly SaveProblem[], typePath?: string): ProblemGroup[] {
  const groups = new Map<string, ProblemGroup>()
  for (const p of problems) {
    const detail = p.detail && p.code.startsWith('relations_') ? p.detail : undefined
    const id = JSON.stringify([p.field, p.code, detail])
    let group = groups.get(id)
    if (!group) {
      group = { field: p.field, code: p.code, detail, objects: [] }
      groups.set(id, group)
    }
    if (p.path !== typePath) group.objects.push(objectOf(p.path))
  }
  return [...groups.values()]
}

export function ProblemSummary({
  problems,
  typePath,
  showField = true,
}: {
  problems: readonly SaveProblem[]
  typePath?: string
  /** Faux dans l'Inspecteur : la propriété est déjà nommée dans son en-tête. */
  showField?: boolean
}) {
  const { t } = useTranslation()
  return (
    <ul className="carto-problems">
      {groupProblems(problems, typePath).map((g, i) => (
        <li key={i} className="small">
          {showField && g.field ? <span className="mono">{g.field} · </span> : null}
          {t(`cartoProblem_${g.code}`, { defaultValue: g.code })}
          {g.detail ? ` : ${g.detail}` : ''}
          {g.objects.length > 0 ? (
            <>
              {' — '}
              <strong>{t('cartoProblemObjects', { count: g.objects.length })}</strong>
              {' : '}
              <span className="mono">{g.objects.slice(0, SAMPLE).join(', ')}</span>
              {g.objects.length > SAMPLE ? (
                <details className="carto-problem-more">
                  <summary>{t('cartoProblemMore', { count: g.objects.length - SAMPLE })}</summary>
                  <span className="mono">{g.objects.join(', ')}</span>
                </details>
              ) : null}
            </>
          ) : null}
        </li>
      ))}
    </ul>
  )
}
