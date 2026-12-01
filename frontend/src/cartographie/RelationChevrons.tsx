import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import type { CartoObjectDetail, CartoObjectPresentation, CartoRelationSide } from '../apiClient'
import { cartoObjectPath } from './ObjectsTab'

// Présentation des objets reliés en chevrons dans la fiche d'un objet (ticket 2db5c355,
// Gael : « dans une chaîne de valeur je voudrais pouvoir voir les étapes de la chaîne de
// valeur comme une suite de chevrons, l'ordre étant défini par une propriété dans l'objet
// de la relation »). Réglée dans le type ; calculée ici depuis les relations de la fiche,
// qui portent déjà leurs propriétés.

/** Les relations d'une présentation : son type de relation, dans son sens. */
export function presentedSides(detail: CartoObjectDetail, p: CartoObjectPresentation): CartoRelationSide[] {
  const sides = p.sens === 'entrantes' ? detail.relations.incoming : detail.relations.outgoing
  return sides.filter((s) => s.type === p.relation)
}

/** Les relations à garder dans la liste des relations : celles qu'une présentation
 * montre n'y figurent plus (Gael : « quand une relation est personnalisée, elle
 * n'apparaît plus dans la liste des relations »). */
export function withoutPresented(detail: CartoObjectDetail): CartoObjectDetail {
  const presentations = detail.presentations ?? []
  if (presentations.length === 0) return detail
  const hidden = (direction: 'sortantes' | 'entrantes') =>
    new Set(presentations.filter((p) => p.sens === direction).map((p) => p.relation))
  const out = hidden('sortantes')
  const inc = hidden('entrantes')
  return {
    ...detail,
    relations: {
      outgoing: detail.relations.outgoing.filter((s) => !out.has(s.type)),
      incoming: detail.relations.incoming.filter((s) => !inc.has(s.type)),
    },
  }
}

/** Rangées par la propriété d'ordre : numérique si toutes les valeurs sont des nombres,
 * sinon alphabétique ; sans valeur, à la fin ; à égalité, par nom. */
export function orderedSides(sides: CartoRelationSide[], order: string | undefined): CartoRelationSide[] {
  const valueOf = (s: CartoRelationSide): unknown => (order ? s.properties?.[order] : undefined)
  const present = (v: unknown) => v !== undefined && v !== null && v !== ''
  const values = sides.map(valueOf).filter(present)
  const numeric = values.length > 0 && values.every((v) => Number.isFinite(Number(v)))
  const nameOf = (s: CartoRelationSide) => s.other.name ?? s.other.key ?? ''
  return [...sides].sort((a, b) => {
    const va = valueOf(a)
    const vb = valueOf(b)
    if (present(va) !== present(vb)) return present(va) ? -1 : 1
    if (present(va) && present(vb)) {
      const cmp = numeric ? Number(va) - Number(vb) : String(va).localeCompare(String(vb), 'fr', { numeric: true })
      if (cmp !== 0) return cmp
    }
    return nameOf(a).localeCompare(nameOf(b), 'fr')
  })
}

export function RelationChevrons({ detail, presentation }: { detail: CartoObjectDetail; presentation: CartoObjectPresentation }) {
  const { t } = useTranslation()
  const sides = orderedSides(presentedSides(detail, presentation), presentation.ordre)
  return (
    <section className="panel carto-section carto-chevrons-band" aria-label={presentation.relation_title}>
      <h2 className="carto-detail-title">
        {presentation.relation_title} · {sides.length}
      </h2>
      {sides.length === 0 ? (
        <p className="muted">{t('cartoChevronsEmpty')}</p>
      ) : (
        // Une seule rangée : trop de chevrons font défiler la rangée, pas la page.
        <ol className="carto-chevrons" aria-label={t('cartoChevronsList', { relation: presentation.relation_title })}>
          {sides.map((s, i) => {
            const label = s.other.name ?? s.other.key ?? '?'
            const order = presentation.ordre ? s.properties?.[presentation.ordre] : undefined
            return (
              <li key={s.ref} className={`carto-chevron${i === 0 ? ' carto-chevron-first' : ''}`}>
                {s.other.exists && s.other.ref ? (
                  <Link to={cartoObjectPath(s.other.ref)} className="carto-chevron-link" title={s.other.key ?? undefined}>
                    {label}
                  </Link>
                ) : (
                  <span className="carto-chevron-link muted">{label}</span>
                )}
                {order !== undefined && order !== null && order !== '' ? (
                  <span className="carto-chevron-order">{String(order)}</span>
                ) : null}
              </li>
            )
          })}
        </ol>
      )}
    </section>
  )
}
