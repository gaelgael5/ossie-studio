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
// d'export urban-* (`getExportCapabilities`, `exportDiagram`). La 1.0.0 réunit les délégués
// dans `delegates` et confie la recherche à l'hôte s'il le veut (`delegates.search`).
//
// La 1.1.0 applique `structure="host"` (ticket docflow 2edcc93e) : toute modification de la
// structure — Suppr, renommage au double-clic, fenêtre de propriétés, `insertRelation`,
// `update` hors position — n'est plus faite par le composant, qui émet à la place
// `urban-class-request` (`{ action, args, apply }`) ; seule la place des boîtes change
// (glisser, flèches, `moveTo`), avec un `urban-class-change` par geste. Vérifié dans
// Chromium le 10 décembre 2026, voie par voie. Ossie ouvre donc ses diagrammes hors lecture
// seule pour qui peut les ranger, toujours en `structure="host"` et sans boîte à outils.
//
// Conversion PlantUML (ticket docflow bdc64705) : Ossie appelle `fromPlantUml`, la fonction
// pure que le module exporte (contrat : import_export.import_plantuml), puis donne le
// Mermaid obtenu à l'élément par `setSource`. Écarté : la méthode `importPlantUml` de
// l'élément, qui fait la même conversion mais la traite comme une modification — elle
// lève `READONLY` sur un élément en lecture seule (mesuré en 1.0.0) et vide l'annexe.
// Aucune conversion n'est écrite dans Ossie (décision de Gael du 5 décembre 2026).

import { withBuild } from './assetBuild'
import { cartoObject, diagramMatch, linkedSearch } from './diagramNavigator'
import type { DiagramNavigator, LinkedSearch, RelatedNames } from './diagramNavigator'

export const CLASS_ASSETS = '/api/class'
export const CLASS_TAG = 'urban-class'
/** Émis à chaque sélection, annulable ; `detail` = `{ items, apply }`. */
export const CLASS_SELECT_EVENT = 'urban-class-select'
/** Émis quand l'utilisateur trace un lien entre deux boîtes, annulable. */
export const CLASS_CONNECT_EVENT = 'urban-class-connect'
/** Émis à chaque modification faite dans le dessin ; en `structure="host"`, seulement quand
 *  des boîtes ont changé de place. `detail` = `{ mermaid, extend }`. */
export const CLASS_CHANGE_EVENT = 'urban-class-change'
/** Émis en `structure="host"` à la place d'une modification de la structure ; `detail` =
 *  `{ action, args, apply }`. Rien n'est fait tant que l'hôte n'appelle pas `apply()`. */
export const CLASS_REQUEST_EVENT = 'urban-class-request'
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

/** Une demande de changer la structure (`urban-class-request`, `structure="host"`) :
 * l'action est le nom de la méthode d'édition (`remove`, `insertBox`, `update`…), `args` ses
 * arguments (`{ ids }` pour `remove`). `apply()` la ferait exécuter par le composant : Ossie
 * ne l'appelle jamais, la structure vient du domaine. */
export interface ClassRequestDetail {
  action: string
  args: Record<string, unknown>
  apply: () => unknown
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

/** Un objet proposé au délégué `search` (`SearchCandidate`) : une boîte ou une relation,
 * telle que `getModel()` la rend, avec son entrée d'annexe (dont `reference`, l'objet lié). */
export interface ClassSearchCandidate {
  id: string
  label: string
  trouve: boolean
  objet: { kind: string; id: string; label: string; from?: string; to?: string; extend?: ClassExtendEntry }
}

/** Les délégués de l'élément (`UrbanClassDelegates`, 1.0.0), lus au moment de servir. */
export interface ClassDelegates {
  schemaResolver?: ClassSchemaResolver
  /** La recherche confiée à l'hôte : reçoit TOUS les objets du diagramme, rend les
   * identifiants à garder, dans l'ordre. Absent, le composant cherche seul. */
  search?: (texte: string, candidats: ClassSearchCandidate[]) => string[] | Promise<string[]>
}

/** Ce qu'Ossie utilise de l'élément `<urban-class>`. */
export interface UrbanClassElement extends HTMLElement {
  readonly: boolean
  /** `host` : la structure appartient à l'hôte, le composant n'en change rien lui-même. */
  structure: 'component' | 'host'
  /** `none` : la boîte à outils (ajouter une boîte, une relation…) n'est pas montrée. */
  toolbox: 'default' | 'none'
  /** Tous les délégués d'un coup (1.0.0) ; `schemaResolver` en est un raccourci. */
  delegates: ClassDelegates
  schemaResolver: ClassSchemaResolver | null
  setSource(source: ClassSource): void
  getSource(): { mermaid: string; extend: ClassExtend }
  /** Le modèle affiché : chaque boîte avec sa place effective (rangée dans l'annexe, ou
   *  calculée par le composant). Lève `UNSUPPORTED_DIAGRAM` sans diagramme chargé. */
  getModel(): { genre: ClassGenre; boxes: { id: string; label: string; position: { x: number; y: number } }[] }
  /** Sélectionne des éléments (1.0.0) : un identifiant ou une liste. Sélectionne comme un
   *  clic — émet `urban-class-select` — et amène la sélection à l'écran. `false`, sans rien
   *  changer : identifiant inconnu, ou aucun diagramme chargé. */
  select(ids: string | string[]): boolean
  /** Les éléments sélectionnés. */
  getSelection(): ClassItem[]
  /** Les boîtes et les relations dont le libellé contient le texte, casse et accents ignorés
   *  (1.0.0) ; un texte vide les liste toutes. Les membres d'une boîte n'en font plus partie. */
  search(texte: string): Promise<{ id: string; label: string }[]>
  /** Ajuste le zoom pour voir le dessin en entier (défaut) ou sur sa largeur, et le
   *  recentre dans la zone visible. */
  fit(mode?: 'width' | 'all'): void
  /** Le dessin en SVG autonome. */
  exportSvg(): Promise<string>
  /** Le Mermaid pour un autre outil ; `withIds: false` retire les commentaires
   *  d'identifiants `%% @…`. Le contenu résolu des boîtes par référence n'y est pas. */
  exportMermaid(options?: { withIds?: boolean }): string
}

/** La recherche d'un diagramme de classes étendue aux objets liés : une boîte est aussi
 * trouvée par le nom de l'objet vers lequel elle pointe (`reference` de son entrée
 * d'annexe), et par le nom des objets que la cartographie relie à cet objet quand la page
 * sait les donner (`related`). Une relation sans libellé se lit « source → cible ». */
export function classLinkedSearch(related?: RelatedNames): LinkedSearch<ClassSearchCandidate> {
  return linkedSearch(({ id, label, trouve, objet }) => {
    const reference = objet.extend?.reference
    return {
      key: id,
      found: trouve,
      label,
      linked: [reference?.nom],
      object: cartoObject(reference?.cle, reference?.type),
      ends: objet.from !== undefined || objet.to !== undefined ? [objet.from, objet.to] : undefined,
    }
  }, related)
}

/** Recherche, sélection et cadrage d'un diagramme de classes ou entité-relation, dans la
 * forme commune aux diagrammes. */
export function classNavigator(element: UrbanClassElement, linked?: LinkedSearch<ClassSearchCandidate>): DiagramNavigator {
  return {
    search: async (text) => (await element.search(text)).map((m) => diagramMatch(m.id, m.label, text, linked)),
    select: (id) => element.select(id),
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

/** Avertissement de la conversion PlantUML (`PlantUmlWarning`) : une construction que le
 * composant n'a pas convertie, avec sa ligne dans le texte PlantUML donné. */
export interface ClassPlantUmlWarning {
  code: string
  message: string
  line: number
}

/** Ce que rend la conversion PlantUML (`FromPlantUmlResult`). */
export interface ClassPlantUmlResult {
  mermaid: string
  warnings: ClassPlantUmlWarning[]
}

/** Erreur levée par le composant (`UrbanClassError`) : la conversion d'un PlantUML illisible
 * (`PLANTUML_PARSE_ERROR`, avec la ligne) ou d'un autre genre (`UNSUPPORTED_DIAGRAM`). */
export interface ClassComponentError extends Error {
  code?: string
  line?: number
}

/** Ce qu'Ossie utilise du module ES du composant, en plus de l'élément qu'il déclare. */
interface UrbanClassModule {
  fromPlantUml(text: string): ClassPlantUmlResult
}

let loading: Promise<UrbanClassModule> | null = null

function loadModule(): Promise<UrbanClassModule> {
  if (loading === null) {
    loadStylesheet()
    const url = withBuild(`${CLASS_ASSETS}/urban-class.js`)
    loading = (import(/* @vite-ignore */ url) as Promise<UrbanClassModule>)
      .then(async (module) => {
        await customElements.whenDefined(CLASS_TAG)
        return module
      })
      .catch(() => {
        loading = null
        throw new Error('urban-class introuvable')
      })
  }
  return loading
}

/** Charge une fois le module et la feuille du composant ; résolu quand `<urban-class>` est
 * déclaré. Un échec n'est pas retenu : l'appel suivant réessaie. */
export async function loadUrbanClass(): Promise<void> {
  await loadModule()
}

/** Convertit un diagramme de classes PlantUML en Mermaid, par le composant
 * (`fromPlantUml`). Rejette avec l'erreur du composant (`code`, `line`) si le texte est
 * illisible ou d'un autre genre ; le texte donné n'est jamais modifié. */
export async function convertPlantUml(text: string): Promise<ClassPlantUmlResult> {
  const module = await loadModule()
  return module.fromPlantUml(text)
}
