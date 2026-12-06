// L'éditeur de processus `urban-bpmn` (paquet Python, version fixée dans
// backend/pyproject.toml), servi par l'application elle-même sous /api/bpmn (voir
// app.py), jamais par un CDN. Il s'enregistre seul (`<urban-bpmn>`) au chargement de
// son module. Les types ci-dessous reprennent ce dont Ossie se sert dans son contrat
// (`src/contract/types.ts` du dépôt urban-bpmn).

import type { CartoBpmnObject, CartoToolGroup } from '../apiClient'
import { withBuild } from '../assetBuild'
import type { DiagramNavigator } from '../diagramNavigator'
import type { StandardExport } from './urbanExport'

export const BPMN_ASSETS = '/api/bpmn'
export const BPMN_TAG = 'urban-bpmn'

export type BpmnGenre = 'participant' | 'couloir' | 'objet-donnees' | 'stockage-donnees' | 'collaboration'

/** Ce que l'hôte rend à la pose d'un outil (`DropResult`). */
export interface BpmnDropResult {
  nom: string
  type?: string
  genre: BpmnGenre
  membres?: (CartoBpmnObject & { genre: BpmnGenre })[]
  avertissement?: { message: string; action?: { id: string; libelle: string } }
}

export interface BpmnDelegates {
  toolbox?: (context: { palette?: string }) => Promise<CartoToolGroup[]>
  drop?: (cle: string) => Promise<BpmnDropResult>
  action?: (cle: string, action: string) => Promise<void> | void
  attach?: (context: { elementId: string; type: string; cle?: string }) => Promise<CartoBpmnObject | null>
}

/** `getExportCapabilities` et `exportDiagram` (standard d'export urban-*, depuis 0.2.0) :
 * voir `urbanExport.ts` ; absentes d'une version plus ancienne. */
export interface BpmnElement extends HTMLElement, StandardExport {
  delegates: BpmnDelegates
  readOnly: boolean
  loadXml: (xml: string, options?: { references?: CartoBpmnObject[] }) => Promise<{ warnings: unknown[] }>
  save: () => Promise<{ xml: string }>
  /** Le dessin courant en SVG (bpmn-js `saveSVG`, styles en ligne) : export, ticket 9a7e6794. */
  exportSvg: () => Promise<string>
  /** Centre le dessin à un zoom lisible (0.3.0) : le zoom appliqué, ou `null` si l'élément
   *  n'est pas affiché. */
  fit: (options?: { minZoom?: number; maxZoom?: number; padding?: number }) => number | null
  /** Les objets nommés dont le nom correspond au texte, casse et accents ignorés (0.3.0) ;
   *  un texte vide ne rend rien. `slug` : l'identifiant de l'élément, que prend `select`. */
  search: (text: string) => { slug: string; label: string }[]
  /** Sélectionne l'objet et l'amène à l'écran (0.3.0) ; `null` vide la sélection. Émet
   *  `selection`, comme un clic. `false` : identifiant inconnu. */
  select: (slug: string | null) => boolean
  /** La façade de l'éditeur ; `getDiagram()` rend le modeleur bpmn-js. Null tant que
   *  l'élément n'est pas dans la page. */
  editor: { getDiagram: () => { get: (service: string) => unknown } | null } | null
}

/** Redit au dessin la taille de sa zone. urban-bpmn 0.3.0 la mesure avant d'avoir posé sa
 * boîte à outils : tant que rien ne la lui fait relire, `select` amène l'objet 200 px trop
 * à droite — hors de la zone visible quand il est au bord. `canvas.resized()` est l'appel
 * prévu par diagram-js ; à retirer quand le composant le fera lui-même. */
function refreshCanvasSize(element: BpmnElement): void {
  try {
    const canvas = element.editor?.getDiagram()?.get('canvas') as { resized?: () => void } | undefined
    canvas?.resized?.()
  } catch {
    // Pas de dessin (élément retiré) : `select` répondra lui-même.
  }
}

/** Recherche, sélection et cadrage d'un processus, dans la forme commune aux diagrammes. */
export function bpmnNavigator(element: BpmnElement): DiagramNavigator {
  return {
    search: (text) => element.search(text).map((m) => ({ id: m.slug, label: m.label })),
    select: (id) => {
      refreshCanvasSize(element)
      return element.select(id)
    },
    fit: () => void element.fit(),
  }
}

/** Chargé une fois pour toute la page. */
let loading: Promise<void> | null = null

export function loadUrbanBpmn(): Promise<void> {
  if (customElements.get(BPMN_TAG)) return Promise.resolve()
  if (loading === null) {
    loading = new Promise<void>((resolve, reject) => {
      const script = document.createElement('script')
      script.type = 'module'
      script.src = withBuild(`${BPMN_ASSETS}/urban-bpmn.js`)
      script.addEventListener('load', () => resolve())
      script.addEventListener('error', () => {
        loading = null
        reject(new Error('urban-bpmn introuvable'))
      })
      document.head.append(script)
    }).then(() => customElements.whenDefined(BPMN_TAG).then(() => undefined))
  }
  return loading
}
