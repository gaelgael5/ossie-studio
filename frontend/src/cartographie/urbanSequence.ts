// L'éditeur de diagrammes de séquence `urban-sequence` (paquet Python, version fixée dans
// backend/pyproject.toml), servi par l'application elle-même sous /api/sequence (voir
// app.py), jamais par un CDN. Son module ES définit seul `<urban-sequence>` à l'import et
// exporte la conversion PlantUML → Mermaid (`fromPlantUml`, fonction pure) dont se sert
// l'import d'un fichier : le module est donc chargé par `import()` (et non par une balise
// <script>), pour en lire les exports. Les types ci-dessous reprennent ce dont Ossie se
// sert dans le contrat du composant (`/api/sequence/types/contract/types.d.ts`,
// `types/web-component/UrbanSequenceElement.d.ts`, `types/model/document.d.ts`).

import { withBuild } from '../assetBuild'
import { accepted } from '../diagramNavigator'
import type { DiagramNavigator } from '../diagramNavigator'
import type { StandardExport } from './urbanExport'

export const SEQUENCE_ASSETS = '/api/sequence'
export const SEQUENCE_TAG = 'urban-sequence'
/** Émis après chaque modification (dessin, texte ou méthode) : `detail` = `{ mermaid, extend }`. */
export const SEQUENCE_CHANGE_EVENT = 'urban-sequence-change'
/** Émis à chaque sélection, annulable : `preventDefault()` empêche la petite fenêtre de
 * propriétés intégrée (Ossie affiche la sienne). */
export const SEQUENCE_SELECT_EVENT = 'urban-sequence-select'

/** Types de flèche Mermaid d'un message (`ArrowKind`). */
export const SEQUENCE_ARROWS = [
  'solid-arrow',
  'dotted-arrow',
  'solid',
  'dotted',
  'solid-cross',
  'dotted-cross',
  'solid-async',
  'dotted-async',
] as const
export type SequenceArrow = (typeof SEQUENCE_ARROWS)[number]

/** Types de bloc (`Block.type`) : si / sinon, optionnel, boucle, parallèle, critique,
 * interruption, zone. */
export const SEQUENCE_BLOCKS = ['alt', 'opt', 'loop', 'par', 'critical', 'break', 'rect'] as const
export type SequenceBlockType = (typeof SEQUENCE_BLOCKS)[number]

/** Référence vers un objet de l'hôte (`ObjectReference`, mêmes champs qu'urban-bpmn et
 * urban-dmn) : `cle` = clé de l'objet dans Ossie, `type` = son type, `nom` = nom lisible. */
export interface SequenceObjectReference {
  cle: string
  type: string
  nom?: string
}

/** Entrée d'annexe d'un item (`ExtendEntry`) : description Markdown, référence vers un
 * objet de l'hôte (Ossie : l'objet qu'un participant représente, la relation Flux qu'un
 * message porte, ticket 481c0dc1 ; le composant dessine un marqueur dont l'info-bulle est
 * le nom) et clés libres de l'hôte, que le composant conserve. */
export interface SequenceExtendEntry {
  description?: string
  reference?: SequenceObjectReference
  [hostKey: string]: unknown
}

/** Entrée d'annexe du diagramme entier (`DiagramExtend`) : ses références vers des objets
 * de l'hôte (Ossie : les objets liés, ticket d5c307a2) et des clés libres de l'hôte. */
export interface SequenceDiagramExtend {
  references?: SequenceObjectReference[]
  [hostKey: string]: unknown
}

/** Annexe `.extend.yaml` ; à la racine, Ossie range aussi `nom`, `detaille` et `origine`.
 * `diagram` : l'entrée du diagramme entier, absente tant qu'elle est vide. */
export interface SequenceExtend {
  version: 1
  diagram?: SequenceDiagramExtend
  items: Record<string, SequenceExtendEntry>
  [hostKey: string]: unknown
}

export interface SequenceParticipant {
  kind: 'participant'
  /** Alias Mermaid (`participant API as …`). */
  id: string
  type: 'participant' | 'actor'
  label: string
  extend: SequenceExtendEntry
}

export interface SequenceMessage {
  kind: 'message'
  id: string
  from: string
  to: string
  arrow: SequenceArrow
  label: string
  number: number | null
  extend: SequenceExtendEntry
}

export interface SequenceNote {
  kind: 'note'
  id: string
  position: 'left' | 'right' | 'over'
  participants: string[]
  text: string
  extend: SequenceExtendEntry
}

export interface SequenceBlock {
  kind: 'block'
  id: string
  type: SequenceBlockType
  branches: { label: string; children: string[] }[]
  extend: SequenceExtendEntry
}

export type SequenceItem = SequenceParticipant | SequenceMessage | SequenceNote | SequenceBlock

export interface SequenceSource {
  mermaid: string
  extend: SequenceExtend
}

export interface SequenceModel {
  autonumber: boolean | { start: number; step: number }
  participants: SequenceParticipant[]
  items: SequenceItem[]
  /** L'entrée d'annexe du diagramme entier (objet, peut être vide). */
  extend: SequenceDiagramExtend
}

/** Ce que modifie `updateDiagram(patch)` (`DiagramPatch`) : fusion clé à clé dans l'entrée
 * d'annexe du diagramme, `null` retire une clé (l'entrée vide disparaît de l'annexe). */
export interface SequenceDiagramPatch {
  extend: Record<string, unknown>
}

/** Ce que modifie `update(id, patch)` (`UpdatePatch`). `extend` : fusion clé à clé dans
 * l'entrée d'annexe de l'item, `null` retire la clé. */
export interface SequencePatch {
  label?: string
  text?: string
  from?: string
  to?: string
  arrow?: SequenceArrow
  position?: 'left' | 'right' | 'over'
  participants?: string[]
  type?: string
  branches?: ({ label?: string } | null | undefined)[]
  extend?: Record<string, unknown>
}

/** Le contenu de `urban-sequence-select` (`SelectDetail`) ; `items` vide : désélection. */
export interface SequenceSelectDetail {
  items: SequenceItem[]
  apply: (id: string, patch: SequencePatch) => void
}

/** Délégué `textEditor` : l'hôte monte son éditeur de description dans `container` et
 * rend une fonction de démontage. */
export type SequenceTextEditor = (
  container: HTMLElement,
  options: { value: string; onChange: (value: string) => void; item: SequenceItem },
) => () => void

/** `getExportCapabilities` et `exportDiagram` (standard d'export urban-*, depuis 1.2.0) :
 * voir `urbanExport.ts` ; absentes d'une version plus ancienne. */
export interface SequenceElement extends HTMLElement, StandardExport {
  readonly: boolean
  /** `none` masque la boîte à outils intégrée (Ossie affiche la sienne). */
  toolbox: 'default' | 'none'
  view: 'diagram' | 'source'
  delegates: { textEditor?: SequenceTextEditor }
  setSource: (source: { mermaid: string; extend?: SequenceExtend | Record<string, unknown> | string | null }) => void
  getSource: () => SequenceSource
  getModel: () => SequenceModel
  insertParticipant: (options: { id: string; label?: string; type?: 'participant' | 'actor'; index?: number }) => void
  insertMessage: (options: { from: string; to: string; label?: string; arrow?: SequenceArrow; after?: string }) => void
  insertNote: (options: { position: 'left' | 'right' | 'over'; participants: string[]; text?: string; after?: string }) => void
  wrap: (ids: string[], type: string, label?: string) => void
  unwrap: (blockId: string) => void
  addBranch: (blockId: string, label?: string) => void
  /** ATTENTION : sans argument, c'est le `remove()` du DOM (l'élément quitte la page). */
  remove: (ids?: string[]) => void
  moveUp: (id: string) => void
  moveDown: (id: string) => void
  update: (id: string, patch: SequencePatch) => void
  /** Modifie l'entrée d'annexe du diagramme entier (le Mermaid ne change pas) ; émet
   * `urban-sequence-change` et s'annule comme toute modification. */
  updateDiagram: (patch: SequenceDiagramPatch) => void
  /** Sélectionne par programme : une liste d'identifiants, ou un seul (1.3.0 : un `slug`
   *  rendu par `search`). Amène le premier élément à l'écran s'il est hors de vue. N'émet
   *  pas `urban-sequence-select` ; lève `UNKNOWN_ID` pour un identifiant inconnu. */
  select: (ids: string | string[]) => void
  /** Les objets dont le nom correspond au texte, casse et accents ignorés (1.3.0) ; un
   *  texte vide ne rend rien. `slug` : l'identifiant de l'item, que prend `select`. */
  search: (text: string) => { slug: string; label: string }[]
  /** Ajuste le zoom à la zone (1.3.0 : sans argument, le dessin entier, lisible et centré). */
  fit: (mode?: 'fit' | 'width' | 'all') => void
  getSelection: () => SequenceItem[]
  /** SVG autonome du diagramme (contrat : exportSvg) : thème actif, styles intégrés, sans
   *  sélection ni repères d'édition (export, ticket d4cf683f). */
  exportSvg: () => Promise<string>
}

/** Recherche, sélection et cadrage d'une séquence, dans la forme commune aux diagrammes. */
export function sequenceNavigator(element: SequenceElement): DiagramNavigator {
  return {
    search: (text) => element.search(text).map((m) => ({ id: m.slug, label: m.label })),
    select: (id) => accepted(() => element.select(id)),
    fit: () => element.fit(),
  }
}

export interface PlantUmlWarning {
  code: 'PLANTUML_UNSUPPORTED'
  message: string
  line: number
}

/** Ce qu'Ossie lit du module : la conversion PlantUML (lève `PLANTUML_PARSE_ERROR`). */
export interface UrbanSequenceModule {
  fromPlantUml: (text: string) => { mermaid: string; warnings: PlantUmlWarning[] }
}

/** Une erreur du composant : un code stable (`UrbanSequenceError`), un message, une ligne. */
export function sequenceErrorOf(error: unknown): { code: string; message: string; line?: number } {
  if (error && typeof error === 'object') {
    const e = error as { code?: unknown; message?: unknown; line?: unknown }
    return {
      code: typeof e.code === 'string' ? e.code : '',
      message: typeof e.message === 'string' ? e.message : String(error),
      line: typeof e.line === 'number' ? e.line : undefined,
    }
  }
  return { code: '', message: String(error) }
}

/** La feuille de style du composant, posée une fois dans la page. */
function loadStylesheet() {
  if (document.querySelector('link[data-urban-sequence]')) return
  const link = document.createElement('link')
  link.rel = 'stylesheet'
  link.href = withBuild(`${SEQUENCE_ASSETS}/urban-sequence.css`)
  link.dataset.urbanSequence = ''
  document.head.append(link)
}

/** Chargé une fois pour toute la page. */
let loading: Promise<UrbanSequenceModule> | null = null

export function loadUrbanSequence(): Promise<UrbanSequenceModule> {
  if (loading === null) {
    loadStylesheet()
    const url = withBuild(`${SEQUENCE_ASSETS}/urban-sequence.js`)
    loading = (import(/* @vite-ignore */ url) as Promise<UrbanSequenceModule>)
      .then(async (module) => {
        await customElements.whenDefined(SEQUENCE_TAG)
        return module
      })
      .catch(() => {
        loading = null
        throw new Error('urban-sequence introuvable')
      })
  }
  return loading
}

// Mots réservés de Mermaid (séquence) : sans distinction de casse, ils ne peuvent pas
// servir d'alias de participant.
const RESERVED = new Set(
  (
    'participant actor as left right of over note end loop alt else opt par and rect critical option break ' +
    'title autonumber activate deactivate box create destroy link links properties details'
  ).split(' '),
)

/** Un alias Mermaid sûr pour le participant d'un objet, tiré de sa clé (`OBJ-CLIENT` →
 * `OBJ_CLIENT`) et absent de `taken` (`OBJ_CLIENT_2`…). */
export function participantAlias(key: string, taken: Set<string>): string {
  let base = key.replace(/[^A-Za-z0-9_]/g, '_').replace(/_+/g, '_').replace(/^_+|_+$/g, '') || 'P'
  if (/^[0-9]/.test(base)) base = `P_${base}`
  if (RESERVED.has(base.toLowerCase())) base = `${base}_`
  if (!taken.has(base)) return base
  for (let n = 2; ; n += 1) {
    const alias = `${base}_${n}`
    if (!taken.has(alias)) return alias
  }
}
