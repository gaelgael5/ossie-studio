// Le composant de diagrammes de classes et entité-relation `urban-class` (paquet Python,
// version fixée dans backend/pyproject.toml), servi par l'application elle-même sous
// /api/class (voir app.py), jamais par un CDN. Son module ES déclare seul `<urban-class>` à
// l'import ; il est chargé par `import()`, comme `urban-sequence`. Les types ci-dessous
// reprennent ce dont Ossie se sert dans le contrat du composant
// (`/api/class/types/contract/types.d.ts`, `types/web-component/UrbanClassElement.d.ts`).
//
// Constaté dans la version 0.2.0 : le composant dessine, place seul les boîtes, résout les
// boîtes « par référence », laisse sélectionner et tracer un lien ; hors lecture seule, il
// fait aussi déplacer, ajouter, renommer et retirer une boîte. Il n'applique pas
// `structure="host"` (l'attribut est sans effet, `urban-class-request` n'est jamais émis).
// La 0.3.0 ajoute la recherche par nom (`search`), la conversion PlantUML et le standard
// d'export urban-* (`getExportCapabilities`, `exportDiagram`) : seule la recherche est
// déclarée ici, Ossie ne se sert pas encore du reste. Les écrans d'Ossie ne l'ouvrent
// aujourd'hui qu'en lecture seule.

import { withBuild } from './assetBuild'
import { accepted } from './diagramNavigator'
import type { DiagramNavigator } from './diagramNavigator'

export const CLASS_ASSETS = '/api/class'
export const CLASS_TAG = 'urban-class'
/** Émis à chaque sélection, annulable ; `detail` = `{ items, apply }`. */
export const CLASS_SELECT_EVENT = 'urban-class-select'
/** Émis quand l'utilisateur trace un lien entre deux boîtes, annulable. */
export const CLASS_CONNECT_EVENT = 'urban-class-connect'
/** Émis quand toutes les boîtes « par référence » d'un chargement sont réglées. */
export const CLASS_RESOLVED_EVENT = 'urban-class-resolved'
/** Émis pour tout avertissement ou erreur ; `detail` = `{ code, message, line?, id? }`. */
export const CLASS_ERROR_EVENT = 'urban-class-error'
/** Code d'erreur d'une boîte par référence dont le contenu n'a pas pu être résolu. */
export const CLASS_REFERENCE_UNRESOLVED = 'REFERENCE_UNRESOLVED'

/** Genre du diagramme, lu sur la première instruction du texte. */
export type ClassGenre = 'class' | 'er'

/** Référence vers un objet de l'hôte (`HostReference`, mêmes champs que les autres
 * composants urban-*) : `cle` = clé de l'objet dans Ossie, `type` = son type, `nom` = nom
 * lisible. */
export interface ClassReference {
  cle: string
  type: string
  nom?: string
}

/** Entrée d'annexe d'un élément (`ExtendEntry`). `contenu: 'reference'` : les attributs de
 * la boîte vivent dans l'objet pointé par `reference`, résolus au chargement par
 * `schemaResolver`, jamais écrits dans le Mermaid. */
export interface ClassExtendEntry {
  position?: { x: number; y: number }
  description?: string
  reference?: ClassReference
  contenu?: string
  [hostKey: string]: unknown
}

/** L'annexe entière (`ClassExtend`). */
export interface ClassExtend {
  version: 1
  items: Record<string, ClassExtendEntry>
  [hostKey: string]: unknown
}

/** Ce que `setSource` reçoit et que `getSource` rend. */
export interface ClassSource {
  mermaid: string
  extend?: ClassExtend | null
}

/** Élément du modèle rendu par une sélection : une boîte (`class`, `entity`), une relation,
 * une note, ou un membre (`attribute`, `method`, d'identifiant `<boîte>#<rang>`). */
export interface ClassItem {
  kind: 'class' | 'entity' | 'relation' | 'note' | 'attribute' | 'method'
  id: string
  label?: string
  /** Relation : identifiants des deux boîtes. */
  from?: string
  to?: string
  extend?: ClassExtendEntry
}

export interface ClassSelectDetail {
  items: ClassItem[]
}

export interface ClassConnectDetail {
  from: string
  to: string
  genre: ClassGenre
}

export interface ClassResolvedDetail {
  /** Identifiants des boîtes dont la résolution a échoué. */
  failed: string[]
}

export interface ClassErrorDetail {
  code: string
  message: string
  line?: number
  id?: string
}

/** Délégué de résolution : rend le JSON Schema de l'objet pointé. Le composant en tire le
 * libellé (`title`) et les attributs (`properties`, dans l'ordre ; `type` et `format` pour le
 * type affiché ; en entité-relation, `x-keys` pour PK / FK / UK et `description` pour le
 * commentaire). Une promesse rejetée donne l'avertissement `REFERENCE_UNRESOLVED`. */
export type ClassSchemaResolver = (reference: ClassReference) => Promise<unknown>

/** Ce qu'Ossie utilise de l'élément `<urban-class>`. */
export interface UrbanClassElement extends HTMLElement {
  readonly: boolean
  schemaResolver: ClassSchemaResolver | null
  setSource(source: ClassSource): void
  getSource(): { mermaid: string; extend: ClassExtend }
  /** Le modèle affiché : chaque boîte avec sa place effective (rangée dans l'annexe, ou
   *  calculée par le composant). Lève `UNSUPPORTED_DIAGRAM` sans diagramme chargé. */
  getModel(): { genre: ClassGenre; boxes: { id: string; label: string; position: { x: number; y: number } }[] }
  /** Sélectionne des éléments (0.3.0 : une liste d'identifiants ou un seul) sans émettre
   *  `urban-class-select` ; lève `UNKNOWN_ID` pour un identifiant inconnu. */
  select(ids: string | string[]): void
  /** Les éléments sélectionnés. */
  getSelection(): ClassItem[]
  /** Les éléments sélectionnables dont l'identifiant ou le libellé contient le texte, casse
   *  et accents ignorés (0.3.0) ; un texte vide ne rend rien. */
  search(text: string): { id: string; label: string }[]
  /** Ajuste le zoom pour voir le dessin en entier (défaut) ou sur sa largeur, et le
   *  recentre dans la zone visible. */
  fit(mode?: 'width' | 'all'): void
  /** Le dessin en SVG autonome. */
  exportSvg(): Promise<string>
}

/** Amène l'élément sélectionné dans la partie visible du dessin, s'il n'y est pas déjà.
 * `select` d'urban-class 0.3.0 surligne l'élément sans faire défiler le dessin, à la
 * différence des quatre autres composants urban-* : sur un grand diagramme, l'objet trouvé
 * restait hors de l'écran. Le dessin est lu dans la racine d'ombre de l'élément
 * (`data-selected`), faute de mieux dans le contrat ; seule la zone du dessin défile, pas
 * la page. À retirer quand `select` amènera lui-même l'élément à l'écran. */
function revealSelection(element: UrbanClassElement, tries = 5): void {
  // Le composant redessine sa sélection après `select` : on attend l'image suivante.
  requestAnimationFrame(() => {
    const selected = element.shadowRoot?.querySelector('[data-selected="true"]')
    if (!selected) {
      if (tries > 1) revealSelection(element, tries - 1)
      return
    }
    let scroller = selected.parentElement
    while (scroller && !/auto|scroll/.test(getComputedStyle(scroller).overflow)) scroller = scroller.parentElement
    if (!scroller) return
    const box = selected.getBoundingClientRect()
    const view = scroller.getBoundingClientRect()
    const visible = box.left >= view.left && box.right <= view.right && box.top >= view.top && box.bottom <= view.bottom
    if (visible) return
    scroller.scrollBy({
      left: box.left + box.width / 2 - (view.left + view.width / 2),
      top: box.top + box.height / 2 - (view.top + view.height / 2),
    })
  })
}

/** Recherche, sélection et cadrage d'un diagramme de classes ou entité-relation, dans la
 * forme commune aux diagrammes. L'identifiant dit à quelle boîte appartient un membre
 * (`Commande#0`) : il est montré quand il diffère du libellé. */
export function classNavigator(element: UrbanClassElement): DiagramNavigator {
  return {
    search: (text) =>
      element.search(text).map((m) => ({ id: m.id, label: m.label || m.id, detail: m.id === m.label ? undefined : m.id })),
    select: (id) => {
      if (!accepted(() => element.select(id))) return false
      revealSelection(element)
      return true
    },
    fit: () => element.fit(),
  }
}

function loadStylesheet(): void {
  if (document.querySelector('link[data-urban-class]') !== null) return
  const link = document.createElement('link')
  link.rel = 'stylesheet'
  link.href = withBuild(`${CLASS_ASSETS}/urban-class.css`)
  link.dataset.urbanClass = ''
  document.head.appendChild(link)
}

let loading: Promise<void> | null = null

/** Charge une fois le module et la feuille du composant ; résolu quand `<urban-class>` est
 * déclaré. Un échec n'est pas retenu : l'appel suivant réessaie. */
export function loadUrbanClass(): Promise<void> {
  if (loading === null) {
    loadStylesheet()
    const url = withBuild(`${CLASS_ASSETS}/urban-class.js`)
    loading = (import(/* @vite-ignore */ url) as Promise<unknown>)
      .then(async () => {
        await customElements.whenDefined(CLASS_TAG)
      })
      .catch(() => {
        loading = null
        throw new Error('urban-class introuvable')
      })
  }
  return loading
}
