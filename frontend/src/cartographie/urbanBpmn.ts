// L'éditeur de processus `urban-bpmn` (paquet Python, version fixée dans
// backend/pyproject.toml), servi par l'application elle-même sous /api/bpmn (voir
// app.py), jamais par un CDN. Il s'enregistre seul (`<urban-bpmn>`) au chargement de
// son module. Les types ci-dessous reprennent ce dont Ossie se sert dans son contrat
// (`src/contract/types.ts` du dépôt urban-bpmn).

import type { CartoBpmnObject, CartoToolGroup } from '../apiClient'
import { withBuild } from '../assetBuild'
import { cartoObject, diagramMatch, linkedSearch } from '../diagramNavigator'
import type { DiagramNavigator, LinkedSearch, RelatedNames } from '../diagramNavigator'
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
  /** `cle` : l'identifiant `type/CLÉ` de l'objet déjà rattaché (0.5.0), que `AttachDialog`
   *  présélectionne tel quel ; ce qu'on rend garde la clé et le type séparés. */
  attach?: (context: { elementId: string; type: string; cle?: string }) => Promise<CartoBpmnObject | null>
  /** La recherche confiée à l'hôte (0.4.0) : reçoit TOUS les objets posés dans les vues,
   * rend les clés à garder, dans l'ordre. Absent, le composant cherche seul. */
  search?: (texte: string, candidats: BpmnSearchCandidate[]) => string[] | Promise<string[]>
}

/** Un objet proposé au délégué `search` (`SearchCandidate`). `cle` (`ObjectId`, 0.5.0,
 * ticket 0ca0822e) : `type/CLÉ` de l'objet de la cartographie auquel l'élément est
 * rattaché, la clé seule si sa référence n'a pas de type, sinon l'id de l'élément BPMN.
 * `objet.source` et `objet.cible` suivent la même forme.
 * `objet.type` : le type de l'objet rattaché, sinon le type BPMN (`bpmn:Task`). */
export interface BpmnSearchCandidate {
  cle: string
  libelle: string
  trouve: boolean
  objet: { cle: string; type: string; nom?: string; source?: string; cible?: string }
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
  /** Les objets (éléments et relations) posés dans les vues du processus dont le libellé
   *  contient le texte, casse et accents ignorés (0.4.0) ; un texte vide les liste tous.
   *  `cle` : `type/CLÉ` de l'objet de la cartographie auquel l'élément est rattaché
   *  (0.5.0 : deux objets de même clé et de types différents restent deux résultats),
   *  sinon l'identifiant de l'élément BPMN ; c'est ce que prend `select`. */
  search: (texte: string) => Promise<{ cle: string; libelle: string }[]>
  /** Sélectionne l'objet de cet identifiant (`type/CLÉ` depuis 0.5.0 ; une clé seule portée
   *  par un seul objet posé est encore acceptée) et l'amène à l'écran ; ouvre d'abord la vue
   *  qui le pose (sous-processus replié). Émet `selection`, comme un clic. `false` : aucune
   *  vue ne le pose. */
  select: (cle: string) => Promise<boolean>
  /** La façade de l'éditeur ; `getDiagram()` rend le modeleur bpmn-js. Null tant que
   *  l'élément n'est pas dans la page. */
  editor: { getDiagram: () => { get: (service: string) => unknown } | null } | null
}

/** Redit au dessin la taille de sa zone. urban-bpmn (0.3.0, encore en 0.4.0) la mesure avant
 * d'avoir posé sa boîte à outils : tant que rien ne la lui fait relire, `select` amène
 * l'objet 200 px trop à droite — hors de la zone visible quand il est au bord.
 * `canvas.resized()` est l'appel prévu par diagram-js ; à retirer quand le composant le
 * fera lui-même. Servi aussi au plein écran de travail de la page d'un processus. */
export function refreshCanvasSize(element: BpmnElement): void {
  try {
    const canvas = element.editor?.getDiagram()?.get('canvas') as { resized?: () => void } | undefined
    canvas?.resized?.()
  } catch {
    // Pas de dessin (élément retiré) : `select` répondra lui-même.
  }
}

/** Le type d'un élément que rien ne rattache à la cartographie : son type BPMN. */
const BPMN_TYPE = 'bpmn:'

/** Le nom d'un objet dans une table indexée par `type/CLÉ`. Ticket 933068ae, même règle que
 * `referencedName` des décisions (cfd71bdf) : par son type et sa clé (une clé n'est unique
 * que dans son type, ticket 421832ee) ; à défaut — type absent ou d'un autre espace — par sa
 * clé seule si elle ne désigne qu'un objet de la table ; sinon aucun nom, plutôt que celui
 * d'un autre objet. */
export function bpmnObjectName(names: ReadonlyMap<string, string>, ref: { cle: string; type?: string }): string | undefined {
  const exact = ref.type !== undefined ? names.get(`${ref.type}/${ref.cle}`) : undefined
  if (exact !== undefined) return exact
  const same = [...names].filter(([key]) => key.slice(key.indexOf('/') + 1) === ref.cle)
  return same.length === 1 ? same[0]![1] : undefined
}

/** La clé d'un objet désigné par le composant (`ObjectId` d'urban-bpmn 0.5.0, ticket
 * 0ca0822e) : ce qui suit le `/` de `type/CLÉ`, sinon la valeur telle quelle. Règle du
 * composant : ni une clé ni un id d'élément BPMN ne contiennent de `/`. Ossie découpe
 * lui-même plutôt qu'avec `referenceId` du paquet, qui n'est pas importable par l'écran (le
 * module est chargé par une balise `<script>`, pas par le bundler). */
export function objectKey(id: string): string {
  return id.slice(id.indexOf('/') + 1)
}

/** La recherche d'un processus étendue aux objets liés. `nameOf` : le nom, dans la
 * cartographie, de l'objet de cette clé (rien pour un élément qui n'est rattaché à aucun
 * objet). Le composant applique ce nom à l'élément à l'ouverture ; renommé depuis dans le
 * dessin, l'élément reste trouvé par le nom de son objet, et par le nom des objets que la
 * cartographie relie à cet objet (`related`). Un flux sans nom se lit « source → cible ». */
export function bpmnLinkedSearch(
  nameOf: (ref: { cle: string; type?: string }) => string | undefined,
  related?: RelatedNames,
): LinkedSearch<BpmnSearchCandidate> {
  return linkedSearch(({ cle, libelle, trouve, objet }) => {
    // Rattaché : le composant en garde le type de l'objet ; sinon l'hôte connaît sa clé.
    const typed = !objet.type.startsWith(BPMN_TYPE)
    // Le type avec la clé (ticket 933068ae) : une clé n'est unique que dans son type.
    // Depuis urban-bpmn 0.5.0 (ticket 0ca0822e), `cle` est l'identifiant `type/CLÉ` d'un
    // élément rattaché : on n'en garde que la clé pour la table des noms. Une clé seule
    // (référence sans type) ou l'id d'un élément BPMN ne contiennent pas de `/`.
    const name = nameOf({ cle: objectKey(cle), type: typed ? objet.type : undefined })
    return {
      key: cle,
      found: trouve,
      label: libelle,
      linked: [name],
      object: typed ? cartoObject(cle, objet.type) : name !== undefined ? cartoObject(cle) : undefined,
      ends: objet.source !== undefined || objet.cible !== undefined ? [objet.source, objet.cible] : undefined,
    }
  }, related)
}

/** Recherche, sélection et cadrage d'un processus, dans la forme commune aux diagrammes. */
export function bpmnNavigator(element: BpmnElement, linked?: LinkedSearch<BpmnSearchCandidate>): DiagramNavigator {
  return {
    search: async (text) => (await element.search(text)).map((m) => diagramMatch(m.cle, m.libelle, text, linked)),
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
