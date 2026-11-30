// L'éditeur de décisions `urban-dmn` (paquet Python, version fixée dans
// backend/pyproject.toml), servi par l'application elle-même sous /api/dmn (voir app.py),
// jamais par un CDN. Il s'enregistre seul (`<urban-dmn>`) au chargement de son module.
// Les types ci-dessous reprennent ce dont Ossie se sert dans son contrat
// (`/api/dmn/types/contract/types.d.ts`, ticket 370d1409).

import type { CartoDmnObject } from '../apiClient'
import { withBuild } from '../assetBuild'

export const DMN_ASSETS = '/api/dmn'
export const DMN_TAG = 'urban-dmn'
/** L'événement émis après chaque modification du modèle (`CHANGE_EVENT`). */
export const DMN_CHANGE_EVENT = 'urban-dmn-change'

export interface DmnObjectRef {
  cle: string
  type?: string
}

export interface DmnAddOptions extends DmnObjectRef {
  kind?: 'inputData' | 'knowledgeSource'
  nom?: string
  position?: { x: number; y: number }
}

export interface DmnReference extends DmnObjectRef {
  elementId: string
  nom: string
}

export interface DmnElement extends HTMLElement {
  delegates: { resolveObjectName?: (ref: DmnObjectRef) => string | undefined }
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

/**
 * urban-dmn 0.1.0 garde dans son paquet des `process.env.NODE_ENV` que sa compilation
 * aurait dû remplacer : sans `process`, le module s'arrête au chargement. En attendant
 * une version corrigée du paquet, Ossie déclare le strict nécessaire, et seulement si
 * rien ne le déclare déjà. À retirer dès que le paquet ne s'en sert plus.
 */
function declareProcessForUrbanDmn() {
  const scope = globalThis as { process?: unknown }
  if (scope.process === undefined) {
    scope.process = { env: { NODE_ENV: 'production' }, versions: {}, platform: 'browser', cwd: () => '/' }
  }
}

/** Chargé une fois pour toute la page. */
let loading: Promise<void> | null = null

export function loadUrbanDmn(): Promise<void> {
  if (customElements.get(DMN_TAG)) return Promise.resolve()
  if (loading === null) {
    declareProcessForUrbanDmn()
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
