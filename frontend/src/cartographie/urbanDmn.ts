// L'éditeur de décisions `urban-dmn` (paquet Python, version fixée dans
// backend/pyproject.toml), servi par l'application elle-même sous /api/dmn (voir app.py),
// jamais par un CDN. Il s'enregistre seul (`<urban-dmn>`) au chargement de son module.
// Les types ci-dessous reprennent ce dont Ossie se sert dans son contrat
// (`/api/dmn/types/contract/types.d.ts`, ticket 370d1409).

import type { CartoDmnObject } from '../apiClient'
import { withBuild } from '../assetBuild'
import type { StandardExport } from './urbanExport'

export const DMN_ASSETS = '/api/dmn'
export const DMN_TAG = 'urban-dmn'
/** L'événement émis après chaque modification du modèle (`CHANGE_EVENT`). */
export const DMN_CHANGE_EVENT = 'urban-dmn-change'
/** L'événement émis à chaque changement de la vue affichée, quelle qu'en soit l'origine
 * (méthode de l'hôte ou geste dans l'éditeur, « Back to Diagram »…) : `VIEW_EVENT` (0.1.1).
 * Il n'émet jamais `urban-dmn-change`. */
export const DMN_VIEW_EVENT = 'urban-dmn-view'

/** Le contenu de `urban-dmn-view` (`ViewDetail`). */
export type DmnViewDetail = { vue: 'schema' } | { vue: 'table'; decisionId: string }

export interface DmnObjectRef {
  cle: string
  type?: string
}

export interface DmnAddOptions extends DmnObjectRef {
  kind?: 'inputData' | 'knowledgeSource'
  nom?: string
  position?: { x: number; y: number }
}

/** Ce que reçoit le délégué « attach » (`AttachContext`, 0.1.1) : la commande
 * « Rattacher » du composant, sur une Input Data ou une Knowledge Source existante. */
export interface DmnAttachContext {
  elementId: string
  kind: 'inputData' | 'knowledgeSource'
  /** La référence actuelle de l'élément, s'il en a une. */
  reference?: DmnObjectRef
}

/** Un objet choisi : le composant pose la référence et renomme l'élément. */
export interface DmnHostObject extends DmnObjectRef {
  nom: string
}

export interface DmnReference extends DmnObjectRef {
  elementId: string
  nom: string
}

/** `getExportCapabilities` et `exportDiagram` (standard d'export urban-*, depuis 0.3.0) :
 * voir `urbanExport.ts` ; absentes d'une version plus ancienne. */
export interface DmnElement extends HTMLElement, StandardExport {
  /** Lecture seule (0.1.1) : le même éditeur, verrouillé ; posé avant l'ajout à la page. */
  readOnly: boolean
  delegates: {
    resolveObjectName?: (ref: DmnObjectRef) => string | undefined
    /** Absent : pas de commande « Rattacher » (jamais en lecture seule). */
    attach?: (context: DmnAttachContext) => Promise<DmnHostObject | null>
  }
  setXml: (xml: string, options?: { referencedObjects?: ReadonlyArray<CartoDmnObject> }) => void
  getXml: () => string
  addReferencedNode: (options: DmnAddOptions) => string
  references: () => DmnReference[]
  refreshReferencedNames: (objects: ReadonlyArray<CartoDmnObject>) => number
  openDecisionTable: (nodeId?: string) => Promise<string>
  closeDecisionTable: () => void
  readonly openedDecisionId: string | undefined
  readonly originalVersion: string | undefined
  readonly lastError: string | undefined
}

/** Chargé une fois pour toute la page. */
let loading: Promise<void> | null = null

export function loadUrbanDmn(): Promise<void> {
  if (customElements.get(DMN_TAG)) return Promise.resolve()
  if (loading === null) {
    loading = new Promise<void>((resolve, reject) => {
      const script = document.createElement('script')
      script.type = 'module'
      script.src = withBuild(`${DMN_ASSETS}/urban-dmn.js`)
      script.addEventListener('load', () => resolve())
      script.addEventListener('error', () => {
        loading = null
        reject(new Error('urban-dmn introuvable'))
      })
      document.head.append(script)
    }).then(() => customElements.whenDefined(DMN_TAG).then(() => undefined))
  }
  return loading
}

/** Une place libre pour un objet posé, sous les formes du dessin (le composant pose
 * sinon chaque nouvel élément au même endroit, par-dessus les autres). */
export function freePosition(xml: string): { x: number; y: number } {
  const doc = new DOMParser().parseFromString(xml, 'application/xml')
  const bounds = Array.from(doc.getElementsByTagNameNS('*', 'Bounds'))
    .filter((b) => b.parentElement?.localName === 'DMNShape')
    .map((b) => ({
      x: Number(b.getAttribute('x') ?? 0),
      y: Number(b.getAttribute('y') ?? 0),
      height: Number(b.getAttribute('height') ?? 0),
    }))
  if (bounds.length === 0) return { x: 80, y: 80 }
  const left = Math.min(...bounds.map((b) => b.x))
  const bottom = Math.max(...bounds.map((b) => b.y + b.height))
  return { x: left, y: bottom + 40 }
}
