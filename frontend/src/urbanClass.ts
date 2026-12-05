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
// `structure="host"` (l'attribut est sans effet, `urban-class-request` n'est jamais émis),
// ne convertit pas le PlantUML et ne suit pas le standard d'export urban-*
// (`getExportCapabilities`) : rien de cela n'est déclaré ici. Les écrans d'Ossie ne
// l'ouvrent aujourd'hui qu'en lecture seule.

import { withBuild } from './assetBuild'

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
  /** Sélectionne des éléments sans émettre `urban-class-select`. */
  select(ids: string[]): void
  fit(mode?: 'width' | 'all'): void
  /** Le dessin en SVG autonome. */
  exportSvg(): Promise<string>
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
