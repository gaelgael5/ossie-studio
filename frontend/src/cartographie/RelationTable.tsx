import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { CartoObjectDetail, CartoObjectPresentation, CartoRelationSide } from '../apiClient'
import { Icon } from '../components/IconButton'
import { asciiLower } from '../slug'
import { RelatedDoc, orderedSides, presentedSides } from './RelationChevrons'

// Les objets reliés en tableau dans la fiche d'un objet (ticket af5d4f3e, epic « Mise en
// forme des relations - Tableau ») : même réglage que les chevrons (relation, sens,
// filtre, ordre, titre), plus des colonnes. La colonne du nom vient toujours en premier ;
// les suivantes sont des propriétés de la relation ou de l'objet relié. Lecture seule :
// un clic sur une ligne montre la documentation de l'objet, comme un chevron. Au-delà
// d'une dizaine de lignes, le tableau défile dans le bloc, en-tête fixe.
//
// Tri par en-tête et filtre texte (ticket d687d59d) : un clic trie croissant, un deuxième
// décroissant, un troisième revient à l'ordre réglé ; le filtre garde les lignes dont une
// cellule contient le texte (sans casse ni accents). Rien n'est enregistré : à chaque
// ouverture de la fiche, l'ordre réglé et un filtre vide.

/** À partir de combien de lignes le filtre texte apparaît. */
const FILTER_FROM = 6

/** Le nom de l'objet relié : la première colonne (index -1 dans le tri). */
const NAME = -1

type Sort = { column: number; dir: 'asc' | 'desc' } | null

/** Une valeur de propriété en texte de cellule ; absente : vide. */
function cellText(value: unknown, yes: string, no: string): string {
  if (value === undefined || value === null) return ''
  if (typeof value === 'boolean') return value ? yes : no
  if (Array.isArray(value)) return value.map((v) => cellText(v, yes, no)).join(', ')
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

/** Les lignes triées sur une colonne : nombres comme des nombres si toutes les valeurs en
 * sont, sinon alphabétique ; cellules vides en dernier dans les deux sens ; à égalité,
 * l'ordre réglé (même règle que l'ordre des chevrons). */
function sortRows(rows: { side: CartoRelationSide; cells: string[] }[], sort: Sort) {
  if (!sort) return rows
  const at = (row: { side: CartoRelationSide; cells: string[] }) => (sort.column === NAME ? row.cells[0] : row.cells[sort.column + 1])
  const values = rows.map(at).filter((v) => v !== '')
  const numeric = values.length > 0 && values.every((v) => Number.isFinite(Number(v)))
  const sign = sort.dir === 'asc' ? 1 : -1
  return rows
    .map((row, rank) => ({ row, rank }))
    .sort((a, b) => {
      const va = at(a.row)
      const vb = at(b.row)
      if ((va === '') !== (vb === '')) return va === '' ? 1 : -1
      if (va !== '' && vb !== '') {
        const cmp = numeric ? Number(va) - Number(vb) : va.localeCompare(vb, 'fr', { numeric: true })
        if (cmp !== 0) return sign * cmp
      }
      return a.rank - b.rank
    })
    .map(({ row }) => row)
}

export function RelationTable({ detail, presentation }: { detail: CartoObjectDetail; presentation: CartoObjectPresentation }) {
  const { t } = useTranslation()
  const sides = orderedSides(presentedSides(detail, presentation), presentation.ordre, presentation.ordre_sur ?? 'relation')
  const [picked, setPicked] = useState<string | null>(null)
  const [sort, setSort] = useState<Sort>(null)
  const [filter, setFilter] = useState('')
  const title = presentation.titre?.trim() || presentation.relation_title
  const columns = presentation.colonnes ?? []
  // Une ligne : son nom puis ses cellules, en texte (ce qui s'affiche, se trie et se filtre).
  const rows = sides.map((side) => ({
    side,
    cells: [
      side.other.name ?? side.other.key ?? '?',
      ...columns.map((c) => cellText((c.sur === 'objet' ? side.other.properties : side.properties)?.[c.propriete], t('yes'), t('no'))),
    ],
  }))
  const needle = asciiLower(filter.trim())
  const kept = needle ? rows.filter((row) => row.cells.some((cell) => asciiLower(cell).includes(needle))) : rows
  const shown = sortRows(kept, sort)
  // La documentation ouverte suit le filtre : une ligne masquée referme la sienne.
  const chosen = kept.find((row) => row.side.ref === picked)?.side
  const cycle = (column: number) =>
    setSort((current) =>
      !current || current.column !== column
        ? { column, dir: 'asc' }
        : current.dir === 'asc'
          ? { column, dir: 'desc' }
          : null,
    )
  const header = (column: number, label: string, key: string) => {
    const active = sort?.column === column ? sort.dir : null
    return (
      <th key={key} scope="col" aria-sort={active === 'asc' ? 'ascending' : active === 'desc' ? 'descending' : 'none'}>
        <button type="button" className="carto-table-sort" onClick={() => cycle(column)}>
          <span>{label}</span>
          {active ? <Icon name={active === 'asc' ? 'up' : 'down'} /> : null}
        </button>
      </th>
    )
  }
  return (
    <section className="panel carto-section carto-table-band" aria-label={title}>
      <h2 className="carto-detail-title">
        {title} · {sides.length}
      </h2>
      {sides.length >= FILTER_FROM ? (
        <div className="row carto-table-filter">
          <input
            type="search"
            className="input"
            aria-label={t('cartoTableFilter')}
            placeholder={t('cartoTableFilter')}
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />
          {needle ? <span className="muted small">{t('cartoTableKept', { kept: kept.length, total: sides.length })}</span> : null}
        </div>
      ) : null}
      {sides.length === 0 ? (
        <p className="muted">{t('cartoChevronsEmpty')}</p>
      ) : (
        <div className="carto-relation-table-wrap">
          <table className="table carto-relation-table" aria-label={t('cartoTableList', { relation: presentation.relation_title })}>
            <thead>
              <tr>
                {header(NAME, t('cartoTableName'), 'name')}
                {columns.map((c, i) => header(i, presentation.column_titles?.[i] ?? c.propriete, `${c.sur}:${c.propriete}`))}
              </tr>
            </thead>
            <tbody>
              {shown.length === 0 ? (
                <tr>
                  <td colSpan={columns.length + 1} className="muted">
                    {t('cartoTableNoMatch')}
                  </td>
                </tr>
              ) : null}
              {shown.map(({ side, cells }) => {
                const active = side.ref === picked
                const toggle = () => setPicked(active ? null : side.ref)
                return (
                  <tr key={side.ref} className={`carto-table-row${active ? ' active' : ''}`} aria-selected={active} onClick={toggle}>
                    <th scope="row">
                      <button
                        type="button"
                        className="btn-link"
                        aria-pressed={active}
                        title={side.other.key ?? undefined}
                        onClick={(e) => {
                          e.stopPropagation()
                          toggle()
                        }}
                      >
                        {cells[0]}
                      </button>
                    </th>
                    {columns.map((c, i) => (
                      <td key={`${c.sur}:${c.propriete}`}>{cells[i + 1]}</td>
                    ))}
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
      {chosen ? <RelatedDoc item={chosen.other} /> : null}
    </section>
  )
}
