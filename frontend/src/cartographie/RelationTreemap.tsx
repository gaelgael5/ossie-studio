import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { CartoObjectPresentation, CartoTreeNode } from '../apiClient'
import { IconButton } from '../components/IconButton'
import { RelatedDoc } from './RelationChevrons'
import type { RelatedItem } from './RelationChevrons'
import { ColorLegend } from './ColorLegend'
import { squarify } from './squarify'
import type { Rect } from './squarify'
import { scaleColor } from './tagPalette'
import { useElementWidth } from './useElementWidth'

// Les objets reliés en treemap dans la fiche d'un objet (ticket faf9d73f, epic « Mise en
// forme des relations - Treemap ») : une surface de hauteur fixe découpée en blocs
// proportionnels, un par objet du premier niveau (son nom en bandeau), et dedans un bloc
// par objet du deuxième niveau. Les données sont l'arbre du serveur (profondeur 2) ; la
// taille d'un bloc du deuxième niveau y est calculée (`taille` : nombre d'objets reliés
// ou valeur d'une propriété ; absente du réglage : tous égaux). Un bloc du premier niveau
// vaut la somme des siens.
//
// Bloc sans valeur ou de taille nulle : taille minimale lisible, bordure en pointillé,
// texte réglé (« en amélioration continue » par défaut). Chaque bloc est un bouton dont
// le nom accessible donne le nom et la valeur ; un clic montre sa documentation sous le
// bloc, comme un chevron.
//
// Couleur selon une propriété (ticket 9c0553e1) : les blocs du deuxième niveau prennent la
// couleur de leur valeur (palette, ordre et neutre de la carte de capacités), la légende
// s'affiche au-dessus ; les blocs du premier niveau restent neutres.
//
// Zoom sur un bloc du premier niveau (ticket c35f924c) : le bandeau porte, à côté du nom
// (qui reste le détail), un bouton « Agrandir <nom> ». Agrandi, le bloc occupe toute la
// surface et ses blocs sont redécoupés à cette échelle ; un fil d'Ariane « <titre> ›
// <nom> » ou la touche Échap ramène à la vue entière. Le zoom est un état de l'écran : il
// n'est pas mémorisé. Le bouton n'est proposé que s'il y a quelque chose à agrandir
// (plusieurs blocs au premier niveau, et des blocs dans celui-ci).

/** Hauteur de la surface. */
const HEIGHT = 420
/** Largeur supposée avant la première mesure (et dans les tests). */
const DEFAULT_WIDTH = 960
/** Hauteur du bandeau d'un bloc du premier niveau. */
const HEAD = 24
/** Marge intérieure d'un bloc du premier niveau. */
const PAD = 3
/** Bordure d'un bloc du premier niveau (la même qu'en CSS) : ses blocs sont placés dedans. */
const BORDER = 2
/** Part minimale d'un bloc dans son parent, et surface minimale en pixels (environ
 * 120 × 60) : un bloc sans valeur reste lisible. */
const MIN_SHARE = 0.12
const MIN_AREA = 120 * 60
/** Pour un bloc du premier niveau : une part plus faible, pour ne pas fausser les
 * proportions entre étapes, et la place d'un bandeau et d'un bloc. */
const GROUP_MIN_SHARE = 0.05
const GROUP_MIN_AREA = 140 * 90

function nodeItem(node: CartoTreeNode): RelatedItem {
  return { name: node.name, key: node.key, ref: node.ref, exists: true, documentation: node.documentation }
}

/** La valeur d'un bloc du deuxième niveau : sa taille, 1 sans critère, 0 sans valeur. */
function sizeOf(node: CartoTreeNode, sized: boolean): number {
  if (!sized) return 1
  return typeof node.taille === 'number' && node.taille > 0 ? node.taille : 0
}

/** Les surfaces de découpage dans un rectangle de surface `area` : la valeur, ou la part
 * minimale lisible (sans dépasser une part égale à celle de chacun). */
function weights(values: number[], area: number, share = MIN_SHARE, minArea = MIN_AREA): number[] {
  const total = values.reduce((a, b) => a + b, 0)
  if (total <= 0) return values.map(() => 1)
  const readable = area > 0 ? (total * minArea) / area : 0
  const floor = Math.min(Math.max(total * share, readable), total / values.length)
  return values.map((v) => Math.max(v, floor))
}

/** Un nombre lisible : entier tel quel, sinon deux décimales au plus. */
function format(value: number): string {
  return Number.isInteger(value) ? String(value) : String(Math.round(value * 100) / 100)
}

const box = (r: Rect) => ({ left: `${r.x}px`, top: `${r.y}px`, width: `${r.w}px`, height: `${r.h}px` })

export function RelationTreemap({ presentation }: { presentation: CartoObjectPresentation }) {
  const { t } = useTranslation()
  const groups = presentation.arbre?.noeuds ?? []
  const title = presentation.titre?.trim() || presentation.relation_title
  const size = presentation.taille ?? null
  const sized = size !== null
  const emptyText = presentation.texte_sans_valeur?.trim() || t('cartoCapEmptyDefault')
  const surface = useRef<HTMLDivElement>(null)
  const width = useElementWidth(surface, DEFAULT_WIDTH)
  const [picked, setPicked] = useState<{ id: string; item: RelatedItem } | null>(null)
  const pick = (id: string, item: RelatedItem) => setPicked((current) => (current?.id === id ? null : { id, item }))
  // Le bloc du premier niveau agrandi (son rang), ou null pour la vue entière. Un rang qui
  // ne désigne plus un bloc agrandissable (données rechargées) vaut la vue entière.
  const [zoom, setZoom] = useState<number | null>(null)
  const zoomed = zoom !== null && zoom < groups.length && groups[zoom].enfants.length > 0 ? zoom : null
  const back = useRef<HTMLButtonElement>(null)
  const leaving = useRef<number | null>(null)
  const zoomIn = (i: number) => {
    setZoom(i)
    // Un détail ouvert sur un bloc qui n'est plus affiché se referme.
    setPicked((current) => (current && (current.id === `g:${i}` || current.id.startsWith(`c:${i}:`)) ? current : null))
  }
  const zoomOut = () => {
    leaving.current = zoomed
    setZoom(null)
  }
  // Le clavier suit : agrandi, le bouton « Agrandir » a disparu, le focus va sur le retour
  // du fil d'Ariane ; revenu à la vue entière, il retourne sur le bouton du bloc quitté.
  useEffect(() => {
    if (zoomed !== null) back.current?.focus()
    else if (leaving.current !== null) {
      surface.current?.querySelector<HTMLElement>(`[data-zoom="${leaving.current}"]`)?.focus()
      leaving.current = null
    }
  }, [zoomed])
  // Le critère de taille, en clair.
  const criterion = !size
    ? t('cartoTreemapSizeSame')
    : size.selon === 'nombre'
      ? t('cartoTreemapSizeCount', { relation: presentation.size_title ?? size.relation })
      : t('cartoTreemapSizeProperty', { property: presentation.size_title ?? size.propriete })
  const valueText = (value: number) => (sized ? format(value) : '')
  const scale = presentation.node_colors ?? null
  const noValue = t('cartoCapNoValue')
  const sums = groups.map((g) => g.enfants.reduce((a, c) => a + sizeOf(c, sized), 0))
  const full = { x: 0, y: 0, w: width, h: HEIGHT }
  const outer = squarify(weights(sums, width * HEIGHT, GROUP_MIN_SHARE, GROUP_MIN_AREA), full)
  // Les blocs du premier niveau affichés : tous, ou le seul bloc agrandi.
  const shown = zoomed !== null ? [groups[zoomed]] : groups
  return (
    <section
      className="panel carto-section carto-treemap-band"
      aria-label={title}
      onKeyDown={(e) => {
        // Échap ramène à la vue entière, tant que le clavier est dans le treemap.
        if (e.key === 'Escape' && zoomed !== null) {
          e.stopPropagation()
          zoomOut()
        }
      }}
    >
      <h2 className="carto-detail-title">
        {title} · {groups.length}
      </h2>
      {groups.length === 0 ? (
        <p className="muted">{t('cartoChevronsEmpty')}</p>
      ) : (
        <>
          <p className="muted small carto-treemap-criterion">{criterion}</p>
          {scale ? (
            <ColorLegend
              lines={[{ key: 'blocs', label: scale.titre, scale, values: shown.flatMap((g) => g.enfants.map((c) => c.valeur)) }]}
            />
          ) : null}
          {zoomed !== null ? (
            <nav className="carto-treemap-trail" aria-label={t('cartoTreemapTrail')}>
              <button ref={back} type="button" className="btn-link" title={t('cartoTreemapZoomBack')} onClick={zoomOut}>
                {title}
              </button>
              <span aria-hidden="true"> › </span>
              <span aria-current="location">{groups[zoomed].name}</span>
            </nav>
          ) : null}
          <div ref={surface} className="carto-treemap" style={{ height: `${HEIGHT}px` }} role="list" aria-label={t('cartoTreemapList', { relation: presentation.relation_title })}>
            {groups.map((group, i) => {
              if (zoomed !== null && i !== zoomed) return null
              // Agrandi, le bloc prend toute la surface : ses blocs sont redécoupés à cette échelle.
              const rect = zoomed === i ? full : outer[i]
              const zoomable = zoomed === null && groups.length > 1 && group.enfants.length > 0
              // Les blocs se placent dans le bloc, bordure déduite, sous le bandeau.
              const inner = {
                x: PAD,
                y: HEAD,
                w: Math.max(rect.w - 2 * BORDER - 2 * PAD, 0),
                h: Math.max(rect.h - 2 * BORDER - HEAD - PAD, 0),
              }
              const values = group.enfants.map((c) => sizeOf(c, sized))
              const cells = squarify(weights(values, inner.w * inner.h), inner)
              const groupId = `g:${i}`
              const groupLabel = sized ? t('cartoTreemapBlock', { name: group.name, value: format(sums[i]) }) : group.name
              return (
                <div key={`${i}-${group.ref}`} role="listitem" className={`carto-treemap-group${group.enfants.length === 0 ? ' carto-treemap-empty' : ''}`} style={box(rect)}>
                  <div className="carto-treemap-banner">
                    <button
                      type="button"
                      className={`carto-treemap-head${picked?.id === groupId ? ' active' : ''}`}
                      aria-pressed={picked?.id === groupId}
                      aria-label={groupLabel}
                      title={groupLabel}
                      onClick={() => pick(groupId, nodeItem(group))}
                    >
                      <span className="carto-treemap-name">{group.name}</span>
                      {sized ? <span className="carto-treemap-value">{format(sums[i])}</span> : null}
                    </button>
                    {zoomable ? (
                      <IconButton icon="expand" plain className="carto-treemap-zoom" label={t('cartoTreemapZoom', { name: group.name })} data-zoom={i} onClick={() => zoomIn(i)} />
                    ) : null}
                  </div>
                  {group.enfants.length === 0 ? <span className="muted small carto-treemap-none">{t('cartoCapNone')}</span> : null}
                  {group.enfants.map((cell, j) => {
                    const id = `c:${i}:${j}`
                    const value = values[j]
                    const empty = sized && value <= 0
                    const base = empty
                      ? t('cartoTreemapBlock', { name: cell.name, value: emptyText })
                      : sized
                        ? t('cartoTreemapBlock', { name: cell.name, value: valueText(value) })
                        : cell.name
                    const label = scale ? t('cartoTreemapBlockColored', { block: base, property: scale.titre, value: cell.valeur || noValue }) : base
                    const color = scale ? scaleColor(scale, cell.valeur) : null
                    return (
                      <button
                        key={`${j}-${cell.ref}`}
                        type="button"
                        className={`carto-treemap-cell${empty ? ' carto-treemap-cell-empty' : ''}${color ? ' carto-treemap-cell-colored' : ''}${picked?.id === id ? ' active' : ''}`}
                        style={color ? { ...box(cells[j]), background: color.background, color: color.color } : box(cells[j])}
                        aria-pressed={picked?.id === id}
                        aria-label={label}
                        title={label}
                        onClick={() => pick(id, nodeItem(cell))}
                      >
                        <span className="carto-treemap-name">{cell.name}</span>
                        <span className="carto-treemap-value">{empty ? emptyText : valueText(value)}</span>
                      </button>
                    )
                  })}
                </div>
              )
            })}
          </div>
        </>
      )}
      {presentation.arbre?.tronque ? <p className="info-note small">{t('cartoTreeTruncated', { max: 500 })}</p> : null}
      {picked ? <RelatedDoc item={picked.item} /> : null}
    </section>
  )
}
