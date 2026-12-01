import { useState } from 'react'
import type { CSSProperties } from 'react'
import { useTranslation } from 'react-i18next'
import type { CartoObjectDetail, CartoObjectPresentation, CartoTreeNode } from '../apiClient'
import { RelatedDoc, presentedSides } from './RelationChevrons'
import type { RelatedItem } from './RelationChevrons'
import { RelationTags } from './RelationTags'
import { ColorLegend } from './ColorLegend'

// Les objets reliés en carte de capacités dans la fiche d'un objet (ticket 92014f4f, epic
// « Mise en forme des relations - Carte de capacités ») : une rangée de chevrons, un par
// objet du premier niveau (les étapes d'une chaîne de valeur), et sous chacun une colonne
// de cartes, une par objet du deuxième niveau (ses sous-capacités), chacune avec ses
// étiquettes (les applications qui la supportent). Les données sont l'arbre du serveur
// (profondeur 2, mêmes relation, sens, filtre et ordre à chaque niveau) : rien n'est
// recalculé ici.
//
// Une carte sans étiquette a une bordure en pointillé et le texte réglé à la place
// (« en amélioration continue » par défaut). Colonnes de largeur égale ; au-delà de 6,
// le bloc défile en largeur, pas la page. Un clic sur un chevron, une carte ou une
// étiquette montre sa documentation sous le bloc, comme un chevron.
//
// Couleur des étiquettes selon une propriété (ticket 91a0bb9c) : une légende au-dessus de
// la carte, par relation colorée (ColorLegend).

/** Colonnes visibles d'un coup ; au-delà, le bloc défile. */
const COLUMNS_SHOWN = 6
/** Largeur minimale d'une colonne, quand la fiche est étroite. */
const COLUMN_MIN = 170
/** Écart entre deux colonnes (le même qu'en CSS). */
const COLUMN_GAP = 12

function nodeItem(node: CartoTreeNode): RelatedItem {
  return { name: node.name, key: node.key, ref: node.ref, exists: true, documentation: node.documentation }
}

export function RelationCapabilities({ detail, presentation }: { detail: CartoObjectDetail; presentation: CartoObjectPresentation }) {
  const { t } = useTranslation()
  const columns = presentation.arbre?.noeuds ?? []
  const title = presentation.titre?.trim() || presentation.relation_title
  const emptyText = presentation.texte_sans_etiquette?.trim() || t('cartoCapEmptyDefault')
  const labelTitles = presentation.tree_label_titles ?? []
  const labelColors = presentation.tree_label_colors ?? []
  // La valeur d'ordre d'un chevron, comme dans les chevrons : portée par la relation (ou
  // l'objet relié) du premier niveau, que la fiche connaît déjà.
  const sides = new Map(presentedSides(detail, presentation).map((s) => [s.ref, s]))
  const orderOf = (node: CartoTreeNode): unknown => {
    const side = sides.get(node.relation)
    if (!side || !presentation.ordre) return undefined
    return (presentation.ordre_sur === 'objet' ? side.other.properties : side.properties)?.[presentation.ordre]
  }
  // L'élément dont le détail est montré : un chevron, une carte ou une étiquette.
  const [picked, setPicked] = useState<{ id: string; item: RelatedItem } | null>(null)
  const pick = (id: string, item: RelatedItem) => setPicked((current) => (current?.id === id ? null : { id, item }))
  const visible = Math.min(Math.max(columns.length, 1), COLUMNS_SHOWN)
  const grid: CSSProperties = {
    gridTemplateColumns: `repeat(${columns.length}, max(${COLUMN_MIN}px, calc((100% - ${(visible - 1) * COLUMN_GAP}px) / ${visible})))`,
  }
  return (
    <section className="panel carto-section carto-cap-band" aria-label={title}>
      <h2 className="carto-detail-title">
        {title} · {columns.length}
      </h2>
      {columns.length === 0 ? (
        <p className="muted">{t('cartoChevronsEmpty')}</p>
      ) : (
        <>
          <ColorLegend
            lines={labelColors.flatMap((scale, g) =>
              scale
                ? [
                    {
                      key: String(g),
                      label: t('cartoCapLegendOf', { relation: labelTitles[g] ?? '', property: scale.titre }),
                      scale,
                      values: columns.flatMap((c) => c.enfants.flatMap((card) => (card.etiquettes?.[g] ?? []).map((tag) => tag.valeur))),
                    },
                  ]
                : [],
            )}
          />
          <div className="carto-cap-wrap">
            <ol className="carto-cap-columns" style={grid} aria-label={t('cartoCapList', { relation: presentation.relation_title })}>
              {columns.map((column, i) => {
                const chevronId = `c:${i}`
                const active = picked?.id === chevronId
                const order = orderOf(column)
                return (
                  <li key={`${i}-${column.ref}`} className="carto-cap-column">
                    <div className={`carto-chevron carto-cap-chevron${i === 0 ? ' carto-chevron-first' : ''}${active ? ' active' : ''}`}>
                      <button
                        type="button"
                        className="carto-chevron-link"
                        aria-pressed={active}
                        title={column.name}
                        onClick={() => pick(chevronId, nodeItem(column))}
                      >
                        {column.name}
                      </button>
                      {order !== undefined && order !== null && order !== '' ? <span className="carto-chevron-order">{String(order)}</span> : null}
                    </div>
                    {column.enfants.length === 0 ? (
                      <p className="muted small carto-cap-none">{t('cartoCapNone')}</p>
                    ) : (
                      <ul className="carto-cap-cards" aria-label={t('cartoCapColumn', { name: column.name })}>
                        {column.enfants.map((card, j) => {
                          const cardId = `k:${i}:${j}`
                          const cardActive = picked?.id === cardId
                          const tagged = (card.etiquettes ?? []).some((g) => g.length > 0)
                          return (
                            <li
                              key={`${j}-${card.ref}`}
                              className={`carto-cap-card${tagged ? '' : ' carto-cap-card-empty'}${cardActive ? ' active' : ''}`}
                            >
                              <button
                                type="button"
                                className="carto-cap-card-name"
                                aria-pressed={cardActive}
                                title={card.key}
                                onClick={() => pick(cardId, nodeItem(card))}
                              >
                                {card.name}
                              </button>
                              {tagged ? (
                                <RelationTags
                                  idPrefix={`${i}.${j}`}
                                  groups={card.etiquettes ?? []}
                                  titles={labelTitles}
                                  pickedId={picked?.id ?? null}
                                  onPick={pick}
                                  colors={labelColors}
                                />
                              ) : (
                                <span className="muted small carto-cap-card-text">{emptyText}</span>
                              )}
                            </li>
                          )
                        })}
                      </ul>
                    )}
                  </li>
                )
              })}
            </ol>
          </div>
        </>
      )}
      {presentation.arbre?.tronque ? <p className="info-note small">{t('cartoTreeTruncated', { max: 500 })}</p> : null}
      {picked ? <RelatedDoc item={picked.item} /> : null}
    </section>
  )
}
