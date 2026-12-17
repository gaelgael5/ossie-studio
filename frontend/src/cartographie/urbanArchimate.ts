// Le composant de diagramme `urban-archimate` (paquet Python, version fixée dans backend/pyproject.toml), servi par
// l'application elle-même sous /api/archimate (voir app.py), jamais par un CDN.
// Il s'enregistre seul (`<urban-archimate>`) au chargement de son module.
// Les types ci-dessous reprennent ce dont Ossie se sert dans son contrat
// (`src/contract/types.ts` du dépôt urban-archimate).

import type { CartoDropResult, CartoRelationStyle, CartoToolGroup } from '../apiClient'
import { withBuild } from '../assetBuild'
import { cartoObject, diagramMatch, linkedSearch } from '../diagramNavigator'
import type { DiagramNavigator, LinkedSearch, RelatedNames } from '../diagramNavigator'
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

/** Ce que rend l'hôte quand le geste « relier » lui est confié (délégué `connect`) : des
 * relations de la cartographie, OU un lien dessiné seulement (`generique`, urban-archimate
 * 0.18.0, ticket ba4d7bd9), rangé dans la vue et jamais dans `nouvellesRelations`. */
export interface ConnectResult {
  relations?: ArchimateDocument[]
  generique?: ArchimateGeneric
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
  /** Le « + » des onglets confié à Ossie (0.12.0) : sa fenêtre rend la vue à ajouter, ou
   * `null`. Absent, le composant ouvre son petit formulaire (point de vue en texte libre). */
  addView?: (context: { vues: { id: string; nom?: string; point_de_vue?: string }[] }) => Promise<ArchimateNewView | null>
  /** La recherche confiée à l'hôte (0.6.0) : reçoit TOUS les objets posés dans les vues,
   * rend les clés à garder, dans l'ordre. Absent, le composant cherche seul. */
  search?: (texte: string, candidats: ArchimateSearchCandidate[]) => string[] | Promise<string[]>
  /** Le collage confié à l'hôte (0.12.0, ticket 5c7290d2) : un appel par collage, avec les
   * clés copiées à poser dans la vue cible ; rend les objets acceptés (données actuelles) et
   * les refusés avec leur raison. Le composant montre lui-même ce qui n'a pas été posé. */
  paste?: (keys: string[], context: ToolboxContext) => Promise<ArchimatePasteResult>
  /** Les types de relation d'un lien dessiné seulement (0.12.0, ticket 4a43e2d2) : une
   * extrémité au moins est un élément générique, sans clé à donner à `connect`. Absent, un
   * générique ne peut pas être relié. */
  allowedGenericRelations?: (source: ArchimateLinkEnd, cible: ArchimateLinkEnd) => Promise<AllowedRelationType[]>
  /** « Rattacher à un objet » d'un élément générique (0.12.0, ticket 4a43e2d2) : l'hôte
   * choisit l'objet dans sa fenêtre et le rend comme une pose ; `null` annule. */
  attach?: (generique: ArchimateGeneric, context: ToolboxContext) => Promise<CartoDropResult | null>
}

/** Un élément générique ou un lien dessiné seulement (maquette, `Generic` du composant). */
export interface ArchimateGeneric {
  /** Le type de l'espace qu'aurait un objet de ce type. */
  type: string
  /** Le type ArchiMate sous lequel il est dessiné. */
  archimate: string
  nom?: string
}

/** Une extrémité d'un lien tracé avec un élément générique (`LinkEnd` du composant). */
export interface ArchimateLinkEnd {
  type: string
  archimate: string
  /** La clé de l'objet, quand l'extrémité est un objet. */
  cle?: string
}

/** Ce que rend le délégué `paste` (`PasteResult` du composant). */
export interface ArchimatePasteResult {
  objects: { chemin: string; data: Record<string, unknown> }[]
  schemas?: { chemin: string; data: Record<string, unknown> }[]
  rules?: { elements?: Record<string, unknown>[]; relationships?: Record<string, unknown>[] }
  refused?: { key: string; reason: string }[]
}

/** La vue que rend le délégué `addView` (`NewView` du composant). */
export interface ArchimateNewView {
  nom: string
  pointDeVue?: string
}

/** Un objet proposé au délégué `search` (`SearchCandidate`) : sa clé, son libellé dessiné,
 * le verdict du composant (`trouve` : le libellé contient le texte) et ses données
 * vivantes (`CartographyObject` ; une relation porte `source` et `cible`). */
export interface ArchimateSearchCandidate {
  cle: string
  libelle: string
  trouve: boolean
  objet: { cle: string; type: string; nom?: string; source?: string; cible?: string }
}

/** Une teinte de la palette des notes (`NoteColor` du composant, 0.17.0). */
export interface ArchimateNoteColor {
  /** L'id enregistré dans le graphique : 'yellow', 'blue'… */
  id: string
  libelle: { fr: string; en: string }
  /** La teinte dessinée, '#rrggbb'. */
  couleur: string
}

/** Un item de la légende d'un modèle (`LegendItem` du composant, 0.17.0). Le libellé n'est
 * pas traduit : c'est celui que la personne a saisi. */
export interface ArchimateLegendItem {
  /** Stable, choisi par l'hôte : un item renommé garde ses marquages. */
  id: string
  libelle: string
  /** '#rrggbb' seulement. */
  couleur: string
}

/** Un élément que la légende marque (`LegendTarget`) : sa clé, ou un élément générique de la
 * vue affichée par l'id de son nœud. */
export type ArchimateLegendTarget = string | { viewElementId: string }

/** Le détail de `legend-change` (`LegendChangeEvent`) : au chargement, au changement de vue,
 * et à chaque changement des items, d'un marquage ou du cartouche (annulation comprise). */
export interface ArchimateLegendChange {
  items: ArchimateLegendItem[]
  /** La vue affichée montre le cartouche. */
  affichee: boolean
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
  /** `options.vue` : la vue à ouvrir (urban-archimate 0.10.0 ; absente ou inconnue : la première). */
  loadModel: (model: Record<string, unknown>, options?: { vue?: string }) => Promise<{ warnings: unknown[] }>
  save: () => ArchimateSaveResult
  // Les cultures du modèle (0.13.0, ticket cde9907e) : le composant les garde dans le modèle,
  // dessine la culture affichée avec sa marque « non traduit » et les exporte sans elle.
  // Facultatives ici : les doublures des tests d'écran ne les ont pas toutes.
  /** Les cultures du modèle, dans leur ordre. */
  getCultures?: () => string[]
  /** Change les cultures : une culture retirée perd ses libellés (`culture-change`, `changed`). */
  setCultures?: (cultures: string[]) => void
  /** La culture affichée ; null : les libellés d'origine. */
  getDisplayedCulture?: () => string | null
  /** Permis en lecture seule (`culture-change` seulement) ; en édition, `changed` aussi. */
  setDisplayedCulture?: (culture: string | null) => void
  /** Pose (ou retire, avec null ou '') le libellé d'un objet dans une culture. */
  setLabel?: (culture: string, cle: string, texte: string | null) => void
  /** Les libellés d'un objet, par culture. */
  getLabels?: (cle: string) => Record<string, string>
  /** Combien de libellés d'une culture `save()` écrirait. */
  countLabels?: (culture: string) => number
  /** `no-untranslated-mark` (0.15.0, ticket 378c7cfb) : la culture affichée sans la marque
   *  « non traduit » (ni italique ni cercle), pour un lecteur hors de l'éditeur. Lu avant
   *  comme après `loadModel`. Facultatif : les doublures des tests d'écran ne l'ont pas toutes. */
  noUntranslatedMark?: boolean
  /** Les objets (éléments ou relations, par clé) signalés en erreur par l'hôte, dont le nom
   *  est dessiné en rouge (0.15.0, ticket 838c15e1) : remplace la liste, `[]` la vide. Jamais
   *  enregistrée ; permise en lecture seule et avant l'ajout au document. */
  setObjectsInError?: (cles: string[]) => void
  /** La liste posée par `setObjectsInError`. */
  getObjectsInError?: () => string[]
  /** Le style du trait des relations, par slug de type (0.16.0, ticket 1b3f33e3) : remplace la
   *  table, `{}` revient à la notation. Jamais enregistré ; gardé d'un chargement à l'autre ;
   *  permis en lecture seule et avant l'ajout au document. Facultatif : les doublures des
   *  tests d'écran ne l'ont pas toutes, et une version plus ancienne dessine la notation. */
  setRelationStyles?: (styles: Record<string, CartoRelationStyle>) => void
  /** La table posée par `setRelationStyles`. */
  getRelationStyles?: () => Record<string, CartoRelationStyle>
  // La couleur de fond des notes (0.17.0, ticket b7963f48) : une palette fixe que le composant
  // donne ; Ossie ne la recopie jamais (une teinte ajoutée au composant apparaît seule). Le
  // graphique garde l'id de la teinte, une valeur inconnue y reste telle quelle.
  // Facultatives : les doublures des tests d'écran ne les ont pas toutes.
  /** La palette, dans son ordre. */
  getNoteColors?: () => ArchimateNoteColor[]
  /** La couleur d'une note de la vue affichée (`viewElementId`) : un id, tel qu'écrit même
   *  inconnu de la palette, ou null pour le fond par défaut. */
  getNoteColor?: (viewElementId: string) => string | null
  /** Pose (ou retire, avec null) la couleur d'une note : une étape d'annulation, `changed`.
   *  Refusée en lecture seule (`NoteColorError`). */
  setNoteColor?: (viewElementId: string, couleur: string | null) => void
  // La légende du modèle (0.17.0, ticket 87a8eec1) : items, marquages et cartouche vivent dans
  // le composant, qui les dessine et les rend à `save()` ; Ossie ne fait que la saisie.
  /** Les items, dans leur ordre ([] sans modèle ni légende). */
  getLegend?: () => ArchimateLegendItem[]
  /** Remplace les items : un item retiré emporte ses marquages (`legend-change`, `changed`).
   *  Refusée en lecture seule et pour un item invalide (`LegendError`). */
  setLegend?: (items: ArchimateLegendItem[]) => void
  /** Le nombre d'éléments que le retrait de cet item démarquerait. */
  countLegendMarks?: (id: string) => number
  /** Les items qui marquent un élément, dans l'ordre de la légende. */
  getElementLegend?: (target: ArchimateLegendTarget) => string[]
  /** Marque un élément (`[]` le démarque) : `legend-change`, `changed`. Refusée en lecture seule. */
  setElementLegend?: (target: ArchimateLegendTarget, ids: string[]) => void
  /** La vue affichée montre-t-elle le cartouche ? */
  isLegendShown?: () => boolean
  /** Montre ou cache le cartouche de la vue affichée. Permise en lecture seule, où elle ne fait
   *  qu'afficher (rien d'enregistré, pas de `changed`, seulement `legend-change`). */
  setLegendShown?: (shown: boolean) => void
  /** Redemande la boîte à outils (0.2.0). */
  refreshToolbox?: () => Promise<void>
  /** Ouvre une vue du modèle chargé. */
  setCurrentVue: (vueId: string) => Promise<void>
  /** La façade de l'éditeur ; `getDiagram()` rend le visualiseur diagram-js (export SVG,
   *  ticket aa46a2bf). Null tant que l'élément n'est pas dans la page. */
  editor: {
    getDiagram: () => { get: (service: string) => unknown }
    /** La vue affichée (getter public de la façade) : celle que l'on cadre d'abord pour
     *  exposer le modèle (ticket 713ea657). */
    readonly currentVue?: { id: string } | null
  } | null
  /** Centre le dessin de la vue courante à un zoom lisible (0.5.0) : le zoom appliqué, ou
   *  `null` si rien n'a été cadré (aucun modèle, élément masqué). */
  fit: (options?: { padding?: number; minZoom?: number; maxZoom?: number }) => number | null
  /** Les objets (éléments et relations) posés dans les vues du modèle dont le libellé
   *  contient le texte, casse et accents ignorés ; un texte vide les liste tous. Depuis la
   *  0.6.0 : une promesse, et le délégué `search` de l'hôte choisit le résultat. */
  search: (texte: string) => Promise<{ cle: string; libelle: string }[]>
  /** Sélectionne l'objet de cette clé et l'amène à l'écran (0.5.0) ; ouvre d'abord la
   *  première vue qui le pose si la vue affichée ne le pose pas. Émet `selection`, comme
   *  un clic. `false` : aucune vue ne le pose. */
  select: (cle: string) => Promise<boolean>
  /** « Rattacher à un objet » d'un élément générique (0.12.0) : `nodeId` est son identifiant
   *  dans la vue (`viewElementId` de la sélection) ; `false` si l'hôte a annulé. */
  attachGeneric?: (nodeId: string) => Promise<boolean>
  /** « Associer à une relation » d'un lien dessiné entre deux objets (0.12.0) : choisie comme
   *  un nouveau tracé (fenêtre « Relier »), la relation prend sa place. */
  associateLink?: (connectionId: string) => Promise<void>
}

/** La recherche d'un modèle étendue aux objets liés. Chaque objet du dessin est un objet
 * de la cartographie : il est aussi trouvé par son nom, quand la règle d'affichage du modèle
 * dessine autre chose que lui, et par le nom des objets que la cartographie lui relie
 * (`related`), même absents du modèle. Une relation sans nom se lit « source → cible ». */
export function archimateLinkedSearch(related?: RelatedNames): LinkedSearch<ArchimateSearchCandidate> {
  return linkedSearch(
    ({ cle, libelle, trouve, objet }) => ({
      key: cle,
      found: trouve,
      label: libelle,
      linked: [objet.nom],
      object: cartoObject(objet.cle, objet.type),
      ends: objet.source !== undefined || objet.cible !== undefined ? [objet.source, objet.cible] : undefined,
    }),
    related,
  )
}

/** Recherche, sélection et cadrage d'un modèle, dans la forme commune aux diagrammes. */
export function archimateNavigator(
  element: ArchimateElement,
  linked?: LinkedSearch<ArchimateSearchCandidate>,
): DiagramNavigator {
  return {
    search: async (text) => (await element.search(text)).map((m) => diagramMatch(m.cle, m.libelle, text, linked)),
    select: (id) => element.select(id),
    fit: () => void element.fit(),
  }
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
