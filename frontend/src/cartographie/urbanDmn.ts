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
/** L'événement émis à chaque changement de la sélection du schéma (`SELECTION_EVENT`) :
 * `{ selection: DmnSelectedElement[] }`, liste vide pour une désélection. */
export const DMN_SELECTION_EVENT = 'urban-dmn-selection'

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

/** Un élément sélectionné dans le schéma (`SelectedElement`, 0.3.0). */
export interface DmnSelectedElement {
  elementId: string
  /** Nature DMN : decision, inputData, knowledgeSource, bkm… */
  nature: string
  nom: string
  reference?: DmnObjectRef
}

/** Le résumé du modèle ouvert (`UrbanDmnSummary`) : des compteurs, pas la liste des éléments. */
export interface DmnSummary {
  decisions: number
  donneesEntree: number
  sourcesAutorite: number
  bkm: number
  references: DmnReference[]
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
  /** Les éléments sélectionnés du schéma (0.3.0). */
  readonly selection: DmnSelectedElement[]
  /** Lève une erreur si aucun modèle n'est ouvert. */
  getSummary: () => DmnSummary
  refreshReferencedNames: (objects: ReadonlyArray<CartoDmnObject>) => number
  openDecisionTable: (nodeId?: string) => Promise<string>
  closeDecisionTable: () => void
  readonly openedDecisionId: string | undefined
  readonly originalVersion: string | undefined
  readonly lastError: string | undefined
}

/** Ce que fait « Table » (ticket a82fa90f) : ouvrir une décision (sans id : la seule du
 * modèle, ou nombre inconnu), demander laquelle parmi celles sélectionnées, demander d'en
 * sélectionner une, ou rien (aucune décision). */
export type DmnTableTarget =
  | { kind: 'open'; decisionId?: string }
  | { kind: 'choose'; decisions: DmnSelectedElement[] }
  | { kind: 'select' }
  | { kind: 'none' }

/** `decisionCount` : nombre de décisions du modèle, `null` s'il n'a pas pu être lu. */
export function tableTarget(selection: ReadonlyArray<DmnSelectedElement>, decisionCount: number | null): DmnTableTarget {
  // Une Input Data (ou tout autre élément) sélectionnée compte comme « aucune décision
  // sélectionnée » ; une sélection multiple ne garde que ses décisions (critères 4 et 5).
  const selected = selection.filter((e) => e.nature === 'decision')
  if (selected.length === 1) return { kind: 'open', decisionId: selected[0]!.elementId }
  if (selected.length > 1) return { kind: 'choose', decisions: selected }
  if (decisionCount === 0) return { kind: 'none' }
  // Sans id, le composant ouvre la première décision du modèle : c'est la bonne quand il
  // n'y en a qu'une. Nombre illisible : repli sur ce comportement, celui d'avant le ticket.
  if (decisionCount === null || decisionCount === 1) return { kind: 'open' }
  // Plusieurs décisions, aucune sélectionnée : le ticket voudrait la liste de toutes les
  // décisions, mais le contrat 0.3.0 n'en donne que le nombre (`getSummary`) et la sélection.
  // Écarté : lire le XML côté Ossie (l'hôte ne parse pas le DMN, règle du composant). On
  // demande donc de sélectionner la décision dans le schéma, plutôt que d'ouvrir au hasard
  // la première — c'est ce hasard qui a montré à Gael une table sans rapport avec son dessin.
  return { kind: 'select' }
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
