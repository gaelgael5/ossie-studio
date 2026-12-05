// Le composant de diagramme `urban-archimate` (paquet Python, version fixée dans backend/pyproject.toml), servi par
// l'application elle-même sous /api/archimate (voir app.py), jamais par un CDN.
// Il s'enregistre seul (`<urban-archimate>`) au chargement de son module.
// Les types ci-dessous reprennent ce dont Ossie se sert dans son contrat
// (`src/contract/types.ts` du dépôt urban-archimate).

import type { CartoDropResult, CartoToolGroup } from '../apiClient'
import { withBuild } from '../assetBuild'
import type { StandardExport } from './urbanExport'

export const ARCHIMATE_ASSETS = '/api/archimate'
export const ARCHIMATE_TAG = 'urban-archimate'

export interface AllowedRelationType {
  type: string
  archimate: string
  libelle?: string
  schema?: Record<string, unknown>
}

/** Le contexte de la boîte à outils (0.2.0) : les clés des éléments retenus du modèle et
 * celles des éléments posés dans la vue courante, à jour à chaque changement. */
export interface ToolboxContext {
  pointDeVue?: string
  vueId?: string
  elements?: string[]
  elementsVue?: string[]
}

/** Un document tel que le composant le reçoit : chemin (absent pour une relation nouvelle,
 * pas encore écrite) et contenu. */
export interface ArchimateDocument {
  chemin?: string
  data: Record<string, unknown>
}

/** Ce que rend l'hôte quand le geste « relier » lui est confié (délégué `connect`). */
export interface ConnectResult {
  relations: ArchimateDocument[]
  schemasType?: { chemin: string; data: Record<string, unknown> }[]
  regles?: Record<string, unknown>[]
}

export interface ArchimateDelegates {
  toolbox?: (context: ToolboxContext) => Promise<CartoToolGroup[]>
  drop?: (cle: string) => Promise<CartoDropResult>
  allowedRelations?: (cleSource: string, cleCible: string) => Promise<AllowedRelationType[]>
  /** Fourni, le composant n'ouvre plus son panneau de nouvelle relation : Ossie ouvre sa
   * fenêtre « Relier » (ticket b7e31e48). `null` annule le geste. */
  connect?: (cleSource: string, cleCible: string) => Promise<ConnectResult | null>
}

/** Ce que rend l'enregistrement : ce que l'hôte écrit (ticket c3dd045c). */
export interface ArchimateSaveResult {
  modele: Record<string, unknown>
  graphique: Record<string, unknown>
  nouvellesRelations: Record<string, unknown>[]
}

/** `getExportCapabilities` et `exportDiagram` (standard d'export urban-*, depuis 0.3.0) :
 * voir `urbanExport.ts` ; absentes d'une version plus ancienne. */
export interface ArchimateElement extends HTMLElement, StandardExport {
  delegates: ArchimateDelegates
  readOnly: boolean
  /** Panneau de propriétés du composant masqué : Ossie branche son inspecteur sur
   *  l'événement `selection` (ticket 5468fbed). */
  noProperties: boolean
  /** Boîte à outils en accordéon (0.2.2) : groupes repliés au chargement, un seul ouvert à
   *  la fois (ticket 8a216933). Lu à la création de l'éditeur. */
  toolboxAccordeon: boolean
  loadModel: (model: Record<string, unknown>) => Promise<{ warnings: unknown[] }>
  save: () => ArchimateSaveResult
  /** Redemande la boîte à outils (0.2.0). */
  refreshToolbox?: () => Promise<void>
  /** Ouvre une vue du modèle chargé. */
  setCurrentVue: (vueId: string) => Promise<void>
  /** La façade de l'éditeur ; `getDiagram()` rend le visualiseur diagram-js (export SVG,
   *  ticket aa46a2bf). Null tant que l'élément n'est pas dans la page. */
  editor: { getDiagram: () => { get: (service: string) => unknown } } | null
}

/** Chargé une fois pour toute la page. */
let loading: Promise<void> | null = null

export function loadUrbanArchimate(): Promise<void> {
  if (customElements.get(ARCHIMATE_TAG)) return Promise.resolve()
  if (loading === null) {
    loading = new Promise<void>((resolve, reject) => {
      const script = document.createElement('script')
      script.type = 'module'
      script.src = withBuild(`${ARCHIMATE_ASSETS}/urban-archimate.js`)
      script.addEventListener('load', () => resolve())
      script.addEventListener('error', () => {
        loading = null
        reject(new Error('urban-archimate introuvable'))
      })
      document.head.append(script)
    }).then(() => customElements.whenDefined(ARCHIMATE_TAG).then(() => undefined))
  }
  return loading
}
