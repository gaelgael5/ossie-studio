// L'éditeur de diagrammes de séquence `urban-sequence` (paquet Python, version fixée dans
// backend/pyproject.toml), servi par l'application elle-même sous /api/sequence (voir
// app.py), jamais par un CDN. Son module ES définit seul `<urban-sequence>` à l'import et
// exporte la conversion PlantUML → Mermaid (`fromPlantUml`, fonction pure) dont se sert
// l'import d'un fichier : le module est donc chargé par `import()` (et non par une balise
// <script>), pour en lire les exports. Les types ci-dessous reprennent ce dont Ossie se
// sert dans le contrat du composant (`/api/sequence/types/contract/types.d.ts`,
// `types/web-component/UrbanSequenceElement.d.ts`, `types/model/document.d.ts`).

import type { CartoRelationStyle } from '../apiClient'
import { withBuild } from '../assetBuild'
import { cartoObject, diagramMatch, linkedSearch } from '../diagramNavigator'
import type { DiagramNavigator, LinkedSearch, RelatedNames } from '../diagramNavigator'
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

/** La numérotation automatique (`Autonumber`) : `{ start, step }` écrit `autonumber start
 * step` (`autonumber start` quand le pas vaut 1). */
export type SequenceAutonumber = boolean | { start: number; step: number }

export interface SequenceModel {
  autonumber: SequenceAutonumber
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

/** Un objet proposé au délégué `search` (`SearchCandidate`) : `objet` est l'item tel que
 * `getModel()` le rend, avec son entrée d'annexe (dont `reference`, l'objet lié). */
export interface SequenceSearchCandidate {
  cle: string
  libelle: string
  trouve: boolean
  objet: SequenceItem
}

/** `getExportCapabilities` et `exportDiagram` (standard d'export urban-*, depuis 1.2.0) :
 * voir `urbanExport.ts` ; absentes d'une version plus ancienne. */
export interface SequenceElement extends HTMLElement, StandardExport {
  readonly: boolean
  /** `none` masque la boîte à outils intégrée (Ossie affiche la sienne). */
  toolbox: 'default' | 'none'
  view: 'diagram' | 'source'
  delegates: {
    textEditor?: SequenceTextEditor
    /** La recherche confiée à l'hôte (2.0.0) : reçoit TOUS les objets du diagramme, rend
     * les clés à garder, dans l'ordre. Absent, le composant cherche seul. */
    search?: (texte: string, candidats: SequenceSearchCandidate[]) => string[] | Promise<string[]>
  }
  setSource: (source: { mermaid: string; extend?: SequenceExtend | Record<string, unknown> | string | null }) => void
  getSource: () => SequenceSource
  getModel: () => SequenceModel
  /** Active, règle ou retire la ligne `autonumber` du Mermaid (2.0.0) ; émet
   *  `urban-sequence-change`. Refuse un pas < 1, mais pas un début nul ou négatif. */
  setAutonumber: (value: SequenceAutonumber) => void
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
  /** Sélectionne par programme (2.0.0) : une clé rendue par `search`, ou une liste ; amène
   *  la sélection à l'écran et émet `urban-sequence-select`, comme un clic. `false`, sans
   *  rien changer : une clé ne désigne aucun objet. */
  select: (keys: string | string[]) => boolean
  /** Les objets du diagramme (participants, messages, notes, blocs) dont le libellé contient
   *  le texte, casse et accents ignorés (2.0.0) ; un texte vide les liste tous. `cle` :
   *  l'identifiant de l'item, que prend `select`. */
  search: (text: string) => Promise<{ cle: string; libelle: string }[]>
  /** Ajuste le zoom à la zone (1.3.0 : sans argument, le dessin entier, lisible et centré). */
  fit: (mode?: 'fit' | 'width' | 'all') => void
  getSelection: () => SequenceItem[]
  /** SVG autonome du diagramme (contrat : exportSvg) : thème actif, styles intégrés, sans
   *  sélection ni repères d'édition (export, ticket d4cf683f). */
  exportSvg: () => Promise<string>
  /** Le style du trait des messages selon le type de leur objet lié (2.1.0, ticket e64d1d6b) :
   *  remplace la table, `{}` : rien d'imposé. Même forme que le `RelationStyle`
   *  d'urban-archimate, d'où la même table. Suit l'édition (lier ou délier un message), gardé
   *  après `setSource`, jamais enregistré ; permis en lecture seule et avant l'ajout au
   *  document. Facultatif : les doublures des tests ne l'ont pas toutes, et une version plus
   *  ancienne dessine la flèche Mermaid. */
  setReferenceStyles?: (styles: Record<string, CartoRelationStyle>) => void
  /** La table retenue par `setReferenceStyles` (valeurs valides seulement). */
  getReferenceStyles?: () => Record<string, CartoRelationStyle>
  /** Le catalogue d'icônes de l'hôte (0.2.0) : `{ nom: '<svg …>' }`, assaini par le composant.
   *  Un participant dont l'annexe porte `icon: <nom>` est dessiné avec l'icône ; un nom absent
   *  du catalogue : la boîte ordinaire. */
  icons: Record<string, string>
  /** L'écart minimal en px entre deux participants voisins, bord à bord (0.2.0) ; 42 par
   *  défaut, une valeur invalide y revient. Le changer redessine et garde la sélection. */
  participantGap: number
}

/** La clé d'annexe de l'icône d'un participant (`items.<alias>.icon`), lue par le composant. */
export const SEQUENCE_ICON = 'icon'
/** La clé d'Ossie, à la racine de l'annexe, de l'écart propre à une séquence (enabler 45ff9e2d). */
export const SEQUENCE_GAP_KEY = 'participant_gap'

/** Ce qu'Ossie donne au composant pour dessiner une séquence comme l'éditeur (epic 35d47731) :
 *  le catalogue d'icônes de l'espace et l'écart effectif, tels que les rend la lecture du
 *  contenu (`/contenu`). L'éditeur, les exports et les clichés passent tous par ici. */
export interface SequenceDrawing {
  icons?: Record<string, string>
  participant_gap?: { value: number }
}

export function applySequenceDrawing(element: SequenceElement, drawing: SequenceDrawing): void {
  element.icons = drawing.icons ?? {}
  if (drawing.participant_gap) element.participantGap = drawing.participant_gap.value
}

/** L'icône écrite dans l'entrée d'annexe d'un participant ('' : aucune). */
export function iconOf(entry: SequenceExtendEntry | undefined): string {
  const value = entry?.[SEQUENCE_ICON]
  return typeof value === 'string' ? value : ''
}

/** La recherche d'une séquence étendue aux objets liés : un participant est aussi trouvé
 * par le nom de l'objet qu'il représente, un message par celui de la relation qu'il porte
 * (`reference` de leur entrée d'annexe, nom remis à jour à l'ouverture), et tous deux par le
 * nom des objets que la cartographie relie à cet objet (`related`). Un message sans texte se
 * lit « émetteur → destinataire ». Seul un participant a un code, son alias Mermaid :
 * l'identifiant d'un message, d'une note ou d'un bloc est interne au composant (Gael : « on
 * le cache »). */
export function sequenceLinkedSearch(related?: RelatedNames): LinkedSearch<SequenceSearchCandidate> {
  return linkedSearch(({ cle, libelle, trouve, objet }) => {
    const reference = objet.extend?.reference
    return {
      key: cle,
      found: trouve,
      label: libelle,
      linked: [reference?.nom],
      object: cartoObject(reference?.cle, reference?.type),
      ends: objet.kind === 'message' ? [objet.from, objet.to] : undefined,
      internal: objet.kind !== 'participant',
    }
  }, related)
}

/** Recherche, sélection et cadrage d'une séquence, dans la forme commune aux diagrammes. */
export function sequenceNavigator(
  element: SequenceElement,
  linked?: LinkedSearch<SequenceSearchCandidate>,
): DiagramNavigator {
  return {
    search: async (text) => (await element.search(text)).map((m) => diagramMatch(m.cle, m.libelle, text, linked)),
    select: (id) => element.select(id),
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
