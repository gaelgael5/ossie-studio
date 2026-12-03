import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import type { CartoDetailDocument, CartoDetailStandard } from '../apiClient'
import { DETAIL_STANDARDS } from './detailStandards'
import { cartoDecisionPath } from './DecisionsTab'
import { cartoProcessPath } from './ProcessesTab'
import { cartoSequencePath } from './SequencesTab'

// Bloc « Diagrammes associables » de l'écran d'un type (ticket 2e089666, epic
// « Cartographie — types et objets ») : les genres de diagramme que le type accepte
// (`x-details`), avec le nombre de diagrammes rattachés à ses objets, un genre à ajouter
// parmi ceux que permet le type ArchiMate de base, et le retrait d'un genre. Retirer un
// genre qui a des diagrammes rattachés est refusé, avec un lien vers chacun ; le serveur
// le refuse aussi (`carto_type_details_in_use`). Le changement part avec « Enregistrer ».

/** L'écran d'un document de détail, selon son standard. */
export function detailDocumentPath(document: CartoDetailDocument): string {
  if (document.standard === 'dmn') return cartoDecisionPath(document.key)
  if (document.standard === 'sequence') return cartoSequencePath(document.key)
  return cartoProcessPath(document.key)
}

/** `x-details` tel qu'écrit dans le modèle, en liste de chaînes (une valeur seule ou une
 * liste) ; undefined : clé absente. */
export function declaredDetails(value: unknown): string[] | undefined {
  if (value === undefined || value === null || value === '') return undefined
  if (Array.isArray(value)) return value.filter((v): v is string => typeof v === 'string')
  return typeof value === 'string' ? [value] : []
}

/** Les standards connus d'abord, dans l'ordre de la liste fermée, puis le reste tel
 * qu'écrit (une valeur inconnue n'est pas perdue : le serveur la signale). */
export function orderedDetails(values: string[]): string[] {
  const known = DETAIL_STANDARDS.filter((s) => values.includes(s))
  const unknown = [...new Set(values)].filter((v) => v && !(DETAIL_STANDARDS as string[]).includes(v))
  return [...known, ...unknown]
}

/** La valeur à écrire dans le modèle : une valeur seule reste une chaîne (forme d'avant le
 * ticket 2e089666), plusieurs une liste ; aucune : la liste vide, qui les retire toutes
 * (une clé absente garderait celles du fichier). */
export function detailsValue(values: string[]): string | string[] {
  const ordered = orderedDetails(values)
  return ordered.length === 1 ? ordered[0] : ordered
}

/** Les liens vers des documents de détail rattachés (refus de retrait). */
export function DetailDocumentLinks({ documents }: { documents: CartoDetailDocument[] }) {
  return (
    <ul className="carto-problems">
      {documents.map((d) => (
        <li key={`${d.standard}/${d.key}`}>
          <Link to={detailDocumentPath(d)}>{d.name || d.key}</Link> <span className="pill carto-key">{d.key}</span>
        </li>
      ))}
    </ul>
  )
}

export function TypeDetailStandards({
  allowed,
  accepted,
  documents,
  readOnly,
  onChange,
}: {
  /** Les standards permis par le type ArchiMate de base. */
  allowed: CartoDetailStandard[]
  /** Les standards acceptés par le type, dans le modèle en mémoire. */
  accepted: string[]
  /** Les documents rattachés aux objets du type (état enregistré). */
  documents: CartoDetailDocument[]
  readOnly: boolean
  /** null : le modèle est illisible, le bloc est en lecture seule. */
  onChange: ((next: string[]) => void) | null
}) {
  const { t } = useTranslation()
  const addable = allowed.filter((s) => !accepted.includes(s))
  const [choice, setChoice] = useState<string>('')
  const [refused, setRefused] = useState<string | null>(null)
  const editable = !readOnly && onChange !== null
  const picked = addable.includes(choice as CartoDetailStandard) ? choice : (addable[0] ?? '')
  const label = (standard: string) =>
    (DETAIL_STANDARDS as string[]).includes(standard) ? t(`cartoDetailStandard_${standard}`) : standard
  const remove = (standard: string) => {
    if (documents.some((d) => d.standard === standard)) {
      setRefused(standard)
      return
    }
    setRefused(null)
    onChange?.(accepted.filter((s) => s !== standard))
  }
  return (
    <section className="panel carto-section" aria-label={t('cartoDetailStandardsTitle')}>
      <h2 className="carto-detail-title">{t('cartoDetailStandardsTitle')}</h2>
      {allowed.length === 0 ? <p className="muted">{t('cartoDetailStandardsNone')}</p> : null}
      {allowed.length > 0 && accepted.length === 0 ? <p className="muted small">{t('cartoDetailStandardsEmpty')}</p> : null}
      {accepted.length > 0 ? (
        <ul className="carto-detail-standards">
          {accepted.map((standard) => {
            const mine = documents.filter((d) => d.standard === standard)
            return (
              <li key={standard}>
                <div className="carto-detail-standard">
                  <span>{t('cartoDetailStandardLine', { standard: label(standard), count: mine.length })}</span>
                  {editable ? (
                    <button
                      type="button"
                      className="btn btn-sm"
                      aria-label={t('cartoDetailStandardRemoveLabel', { standard: label(standard) })}
                      onClick={() => remove(standard)}
                    >
                      {t('cartoDetailStandardRemove')}
                    </button>
                  ) : null}
                </div>
                {refused === standard && mine.length > 0 ? (
                  <div className="carto-in-use carto-detail-refused" role="alert">
                    {t('cartoDetailStandardRefused', { standard: label(standard), count: mine.length })}
                    <DetailDocumentLinks documents={mine} />
                  </div>
                ) : null}
              </li>
            )
          })}
        </ul>
      ) : null}
      {editable && addable.length > 0 ? (
        <div className="row">
          <select
            className="select"
            aria-label={t('cartoDetailStandardAddLabel')}
            value={picked}
            onChange={(e) => setChoice(e.target.value)}
          >
            {addable.map((s) => (
              <option key={s} value={s}>
                {t(`cartoDetails_${s}`)}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => {
              setRefused(null)
              onChange?.([...accepted, picked])
            }}
          >
            {t('cartoDetailStandardAdd')}
          </button>
        </div>
      ) : null}
    </section>
  )
}
