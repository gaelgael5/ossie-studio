import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import type { CartoObjectDetail, CartoObjectPresentation, CartoPresentation, CartoRelationSide } from '../apiClient'
import { cartoObjectPath } from './ObjectsTab'
import { useFicheGuard } from './ficheAccess'
import { MarkdownView } from '../components/MarkdownView'

// Présentation des objets reliés en chevrons dans la fiche d'un objet (ticket 2db5c355,
// Gael : « dans une chaîne de valeur je voudrais pouvoir voir les étapes de la chaîne de
// valeur comme une suite de chevrons, l'ordre étant défini par une propriété dans l'objet
// de la relation »). Réglée dans le type ; calculée ici depuis les relations de la fiche,
// qui portent déjà leurs propriétés.

/** Une relation est-elle montrée par la présentation : son type de relation, et le type
 * de l'objet relié s'il y a un filtre (ticket f827943f). */
function shownBy(p: CartoPresentation, s: CartoRelationSide): boolean {
  return s.type === p.relation && (!p.objets?.length || p.objets.includes(s.other.type ?? ''))
}

/** Les relations d'une présentation, dans son sens. */
export function presentedSides(detail: CartoObjectDetail, p: CartoObjectPresentation): CartoRelationSide[] {
  const sides = p.sens === 'entrantes' ? detail.relations.incoming : detail.relations.outgoing
  return sides.filter((s) => shownBy(p, s))
}

/** Les relations à garder dans la liste des relations : celles qu'une présentation
 * montre n'y figurent plus (Gael : « quand une relation est personnalisée, elle
 * n'apparaît plus dans la liste des relations »). */
export function withoutPresented(detail: CartoObjectDetail): CartoObjectDetail {
  const presentations = detail.presentations ?? []
  if (presentations.length === 0) return detail
  const hidden = (direction: 'sortantes' | 'entrantes', s: CartoRelationSide) =>
    presentations.some((p) => p.sens === direction && shownBy(p, s))
  return {
    ...detail,
    relations: {
      outgoing: detail.relations.outgoing.filter((s) => !hidden('sortantes', s)),
      incoming: detail.relations.incoming.filter((s) => !hidden('entrantes', s)),
    },
  }
}

/** Rangées par la propriété d'ordre : numérique si toutes les valeurs sont des nombres,
 * sinon alphabétique ; sans valeur, à la fin ; à égalité, par nom. */
export function orderedSides(
  sides: CartoRelationSide[],
  order: string | undefined,
  on: 'relation' | 'objet' = 'relation',
): CartoRelationSide[] {
  const valueOf = (s: CartoRelationSide): unknown =>
    order ? (on === 'objet' ? s.other.properties?.[order] : s.properties?.[order]) : undefined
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
  const on = presentation.ordre_sur ?? 'relation'
  const sides = orderedSides(presentedSides(detail, presentation), presentation.ordre, on)
  // Le chevron choisi : sa documentation s'affiche sous la rangée (ticket f5b0963c,
  // Gael : « sur la partie basse afficher la documentation en mode markdown »).
  const [picked, setPicked] = useState<string | null>(null)
  const chosen = sides.find((s) => s.ref === picked)
  // Le titre réglé dans le type (ticket 99ea4fc6), sinon celui du type de relation.
  const title = presentation.titre?.trim() || presentation.relation_title
  return (
    <section className="panel carto-section carto-chevrons-band" aria-label={title}>
      <h2 className="carto-detail-title">
        {title} · {sides.length}
      </h2>
      {sides.length === 0 ? (
        <p className="muted">{t('cartoChevronsEmpty')}</p>
      ) : (
        // Une seule rangée : trop de chevrons font défiler la rangée, pas la page.
        <ol className="carto-chevrons" aria-label={t('cartoChevronsList', { relation: presentation.relation_title })}>
          {sides.map((s, i) => {
            const label = s.other.name ?? s.other.key ?? '?'
            const order = presentation.ordre
              ? (on === 'objet' ? s.other.properties : s.properties)?.[presentation.ordre]
              : undefined
            const active = s.ref === picked
            return (
              <li key={s.ref} className={`carto-chevron${i === 0 ? ' carto-chevron-first' : ''}${active ? ' active' : ''}`}>
                <button
                  type="button"
                  className="carto-chevron-link"
                  aria-pressed={active}
                  title={s.other.key ?? undefined}
                  onClick={() => setPicked(active ? null : s.ref)}
                >
                  {label}
                </button>
                {order !== undefined && order !== null && order !== '' ? (
                  <span className="carto-chevron-order">{String(order)}</span>
                ) : null}
              </li>
            )
          })}
        </ol>
      )}
      {chosen ? <RelatedDoc item={chosen.other} /> : null}
    </section>
  )
}

/** Ce que montre le détail d'un élément : un objet de la cartographie. */
export interface RelatedItem {
  name?: string | null
  key?: string | null
  ref?: string | null
  exists?: boolean
  documentation?: string | null
  /** Sa fiche peut-elle être ouverte (ticket 11e4a372) ? Absent : rien ne l'interdit ici,
   * la fiche le rattrape. */
  viewable?: boolean
}

/** La documentation de l'objet choisi (un chevron, une ligne de tableau, un nœud d'arbre),
 * en Markdown sous le bloc, avec le lien vers sa fiche (ticket f5b0963c ; règle de Gael :
 * tout élément d'une mise en forme est cliquable et montre au moins sa description). */
export function RelatedDoc({ item }: { item: RelatedItem }) {
  const { t } = useTranslation()
  const fiche = useFicheGuard()
  return (
    <div className="carto-chevron-doc" role="region" aria-label={t('cartoChevronDocOf', { name: item.name ?? item.key ?? '' })}>
      <div className="row carto-section-head">
        <strong>{item.name ?? item.key}</strong>
        {item.exists && item.ref ? (
          <Link to={cartoObjectPath(item.ref)} className="link-strong small" onClick={fiche.guard({ viewable: item.viewable })}>
            {t('cartoChevronOpen')}
          </Link>
        ) : null}
      </div>
      {item.documentation?.trim() ? (
        <MarkdownView markdown={item.documentation} label={t('cartoDocumentation')} />
      ) : (
        <p className="muted">{t('cartoDocEmpty')}</p>
      )}
    </div>
  )
}
