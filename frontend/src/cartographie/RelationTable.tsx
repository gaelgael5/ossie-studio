import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { CartoObjectDetail, CartoObjectPresentation, CartoRelationSide } from '../apiClient'
import { RelatedDoc, orderedSides, presentedSides } from './RelationChevrons'

// Les objets reliés en tableau dans la fiche d'un objet (ticket af5d4f3e, epic « Mise en
// forme des relations - Tableau ») : même réglage que les chevrons (relation, sens,
// filtre, ordre, titre), plus des colonnes. La colonne du nom vient toujours en premier ;
// les suivantes sont des propriétés de la relation ou de l'objet relié. Lecture seule :
// un clic sur une ligne montre la documentation de l'objet, comme un chevron. Au-delà
// d'une dizaine de lignes, le tableau défile dans le bloc, en-tête fixe.

/** Une valeur de propriété en texte de cellule ; absente : vide. */
function cellText(value: unknown, yes: string, no: string): string {
  if (value === undefined || value === null) return ''
  if (typeof value === 'boolean') return value ? yes : no
  if (Array.isArray(value)) return value.map((v) => cellText(v, yes, no)).join(', ')
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

export function RelationTable({ detail, presentation }: { detail: CartoObjectDetail; presentation: CartoObjectPresentation }) {
  const { t } = useTranslation()
  const sides = orderedSides(presentedSides(detail, presentation), presentation.ordre, presentation.ordre_sur ?? 'relation')
  const [picked, setPicked] = useState<string | null>(null)
  const chosen = sides.find((s) => s.ref === picked)
  const title = presentation.titre?.trim() || presentation.relation_title
  const columns = presentation.colonnes ?? []
  const valueOf = (s: CartoRelationSide, i: number) => {
    const c = columns[i]
    const source = c.sur === 'objet' ? s.other.properties : s.properties
    return cellText(source?.[c.propriete], t('yes'), t('no'))
  }
  return (
    <section className="panel carto-section carto-table-band" aria-label={title}>
      <h2 className="carto-detail-title">
        {title} · {sides.length}
      </h2>
      {sides.length === 0 ? (
        <p className="muted">{t('cartoChevronsEmpty')}</p>
      ) : (
        <div className="carto-relation-table-wrap">
          <table className="table carto-relation-table" aria-label={t('cartoTableList', { relation: presentation.relation_title })}>
            <thead>
              <tr>
                <th scope="col">{t('cartoTableName')}</th>
                {columns.map((c, i) => (
                  <th key={`${c.sur}:${c.propriete}`} scope="col">
                    {presentation.column_titles?.[i] ?? c.propriete}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {sides.map((s) => {
                const active = s.ref === picked
                const toggle = () => setPicked(active ? null : s.ref)
                return (
                  <tr
                    key={s.ref}
                    className={`carto-table-row${active ? ' active' : ''}`}
                    aria-selected={active}
                    onClick={toggle}
                  >
                    <th scope="row">
                      <button type="button" className="btn-link" aria-pressed={active} title={s.other.key ?? undefined} onClick={(e) => {
                        e.stopPropagation()
                        toggle()
                      }}>
                        {s.other.name ?? s.other.key ?? '?'}
                      </button>
                    </th>
                    {columns.map((c, i) => (
                      <td key={`${c.sur}:${c.propriete}`}>{valueOf(s, i)}</td>
                    ))}
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
      {chosen ? <RelatedDoc side={chosen} /> : null}
    </section>
  )
}
