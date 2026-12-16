// Export SVG du dessin d'une vue de modèle (epic fcb186f5, ticket aa46a2bf). Gael : « en cible
// il faut pouvoir exporter en Mermaid, PlantUML, SVG » — le dessin tel qu'Ossie l'affiche
// (positions, tailles, icônes ArchiMate), en un fichier autonome.
//
// Le SVG ne peut venir que du navigateur : c'est le composant `urban-archimate` qui dessine.
// On le charge hors écran avec le modèle enregistré, on ouvre la vue, et on sérialise la
// couche active de son canevas (diagram-js, `getDiagram().get('canvas')`). Écarté : le
// `saveSVG()` du composant (urban-archimate 0.2.4) — il lit la couche par défaut du canevas,
// vide depuis que chaque vue a sa racine, et rend un SVG de 0 × 0 (vérifié dans Chromium).
// Les styles sont déjà en ligne (le composant lit sa palette à la création) : aucune feuille
// externe n'est à recopier.

import { api } from '../apiClient'
import type { DiagramExport } from '../apiClient'
import type { ExportChoice } from './ExportDialog'
import { slugify } from '../slug'
import { ARCHIMATE_TAG, loadUrbanArchimate, type ArchimateElement } from './urbanArchimate'
import { loadForImageExport } from './VanishedItems'
import { fetchRelationStyles } from './relationStyles'
import type { RelationStyles } from './relationStyles'

/** Version de la syntaxe annoncée dans la fenêtre (ticket : « version : SVG 1.1 »). */
export const SVG_VERSION = '1.1'
const SVG_NS = 'http://www.w3.org/2000/svg'
// Marge autour du dessin : un trait ou une étiquette au bord n'est pas coupé.
const MARGIN = 20
// Ce que diagram-js ajoute pour la souris (zones de clic, contours de sélection) : invisible
// à l'écran, inutile et trompeur dans un fichier (un éditeur les montrerait comme objets).
const INTERACTION = '.djs-hit, .djs-outline, .djs-dragger, .djs-resizer, .djs-bendpoints, .djs-segment-dragger'

export interface Box {
  x: number
  y: number
  width: number
  height: number
}

interface CanvasLike {
  getActiveLayer: () => SVGGElement
}

/** Un identifiant XML valide : diagram-js nomme ses marqueurs avec la couleur
 * (`opened-end-#4f626e-…`), et `#` est refusé dans un id par un analyseur XML strict
 * (Inkscape). */
function safeId(id: string): string {
  return id.replace(/[^A-Za-z0-9_.-]/g, '_')
}

/** Le fichier SVG autonome d'une couche dessinée (et de ses `defs`), cadré sur `box`. */
export function standaloneSvg(layer: SVGGElement, defs: Element | null, box: Box): string {
  const doc = layer.ownerDocument
  const root = doc.createElementNS(SVG_NS, 'svg')
  const x = box.x - MARGIN
  const y = box.y - MARGIN
  const width = box.width + 2 * MARGIN
  const height = box.height + 2 * MARGIN
  root.setAttribute('version', SVG_VERSION)
  root.setAttribute('width', String(width))
  root.setAttribute('height', String(height))
  root.setAttribute('viewBox', `${x} ${y} ${width} ${height}`)
  // Thème clair, fond plein : le fichier se lit pareil sur un fond sombre.
  const ground = doc.createElementNS(SVG_NS, 'rect')
  for (const [k, v] of Object.entries({ x, y, width, height, fill: '#ffffff' })) ground.setAttribute(k, String(v))
  root.append(ground)
  if (defs) root.append(defs.cloneNode(true))
  for (const child of Array.from(layer.childNodes)) root.append(child.cloneNode(true))
  root.querySelectorAll(INTERACTION).forEach((el) => el.remove())
  const renamed = new Map<string, string>()
  root.querySelectorAll('[id]').forEach((el) => {
    const id = el.getAttribute('id') ?? ''
    if (safeId(id) !== id) {
      renamed.set(id, safeId(id))
      el.setAttribute('id', safeId(id))
    }
  })
  let text = new XMLSerializer().serializeToString(root)
  for (const [from, to] of renamed) text = text.split(`#${from}`).join(`#${to}`)
  return `<?xml version="1.0" encoding="UTF-8"?>\n${text}\n`
}

interface HydratedView {
  id: string
  nom?: string
  noeuds?: { enfants?: unknown[]; element?: string }[]
  connexions?: unknown[]
}

function countElements(nodes: HydratedView['noeuds']): number {
  return (nodes ?? []).reduce(
    (sum, n) => sum + (n.element ? 1 : 0) + countElements((n.enfants ?? []) as HydratedView['noeuds']),
    0,
  )
}

/** Attend que le canevas ait dessiné la vue (une image, puis une autre : diagram-js
 * dessine dans le cadre qui suit le changement de racine). */
export function nextFrames(): Promise<void> {
  return new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve())))
}

/** Le SVG d'une vue d'un modèle, rendu par le composant hors écran, avec le style du trait
 * des relations par type (ticket 1b3f33e3). */
export async function renderModelSvg(
  slug: string,
  hydrated: Record<string, unknown>,
  viewId: string,
  styles: RelationStyles,
): Promise<DiagramExport> {
  const views = (hydrated.vues ?? []) as HydratedView[]
  const view = views.find((v) => v.id === viewId) ?? views[0]
  if (!view) return { text: '', filename: `${slug}.svg`, views: [], nodes: 0, connections: 0, skipped: {} }
  await loadUrbanArchimate()
  const element = document.createElement(ARCHIMATE_TAG) as ArchimateElement
  // Hors écran mais mis en page : `getBBox` demande un élément rendu (pas `display: none`).
  element.style.cssText = 'position:fixed;left:-20000px;top:0;width:1200px;height:800px;visibility:hidden'
  element.readOnly = true
  // Un fichier pour des lecteurs : sans la marque « non traduit », comme les exports d'image
  // du composant lui-même (ticket 378c7cfb). Ce SVG sérialise le canevas affiché, qui la
  // porterait sinon.
  element.noUntranslatedMark = true
  document.body.append(element)
  try {
    await loadForImageExport(element, hydrated, styles)
    await element.setCurrentVue(view.id)
    await nextFrames()
    if (!element.editor) throw new Error('urban-archimate : éditeur absent')
    const canvas = element.editor.getDiagram().get('canvas') as CanvasLike
    const layer = canvas.getActiveLayer()
    const text = standaloneSvg(layer, layer.ownerSVGElement?.querySelector('defs') ?? null, layer.getBBox())
    const suffix = views.length > 1 ? `-${slugify(view.nom || view.id)}` : ''
    return {
      text,
      filename: `${slug}${suffix}.svg`,
      view: view.id,
      views: views.map((v) => ({ id: v.id, name: v.nom ?? '' })),
      nodes: countElements(view.noeuds),
      connections: (view.connexions ?? []).length,
      skipped: {},
    }
  } finally {
    element.remove()
  }
}

/** Format rendu par le navigateur (le serveur l'annonce `client`). */
export const FORMAT_SVG = 'svg'

/** L'export d'un modèle pour la fenêtre : SVG rendu ici, les formats texte par le serveur. */
export function modelExportLoader(spaceId: string, branchId: string, slug: string) {
  return (choice: ExportChoice): Promise<DiagramExport> =>
    choice.format === FORMAT_SVG
      ? Promise.all([api.getCartoModelHydrated(spaceId, branchId, slug), fetchRelationStyles(spaceId, branchId)]).then(
          ([hydrated, styles]) => renderModelSvg(slug, hydrated, choice.view, styles),
        )
      : api.exportCartoModel(spaceId, branchId, slug, choice)
}
