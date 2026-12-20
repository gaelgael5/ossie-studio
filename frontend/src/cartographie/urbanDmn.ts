// L'éditeur de décisions `urban-dmn` (paquet Python, version fixée dans
// backend/pyproject.toml), servi par l'application elle-même sous /api/dmn (voir app.py),
// jamais par un CDN. Il s'enregistre seul (`<urban-dmn>`) au chargement de son module.
// Les types ci-dessous reprennent ce dont Ossie se sert dans son contrat
// (`/api/dmn/types/contract/types.d.ts`, ticket 370d1409).

import type { CartoDmnObject, DmnShapeStyle } from '../apiClient'
import { withBuild } from '../assetBuild'
import { accepted, cartoObject, diagramMatch, linkedSearch } from '../diagramNavigator'
import type { DiagramNavigator, LinkedSearch, RelatedNames } from '../diagramNavigator'
import type { StandardExport } from './urbanExport'

export const DMN_ASSETS = '/api/dmn'
export const DMN_TAG = 'urban-dmn'
/** L'événement émis après chaque modification du modèle (`CHANGE_EVENT`). */
export const DMN_CHANGE_EVENT = 'urban-dmn-change'
/** L'événement émis à chaque changement de la vue affichée, quelle qu'en soit l'origine
 * (méthode de l'hôte ou geste dans l'éditeur, bouton « Retour au schéma »…) : `VIEW_EVENT`.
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

/** Les natures DMN qui portent une référence vers un objet de l'hôte (`ReferencedKind`) :
 * données d'entrée et sources d'autorité, puis décisions et modèles de connaissance (1.0.0). */
export type DmnReferencedKind = 'inputData' | 'knowledgeSource' | 'decision' | 'bkm'

export interface DmnAddOptions extends DmnObjectRef {
  kind?: DmnReferencedKind
  nom?: string
  position?: { x: number; y: number }
}

/** Ce que reçoit le délégué « attach » (`AttachContext`) : la commande « Rattacher » du
 * composant, sur une Input Data, une Knowledge Source, une décision ou un modèle de
 * connaissance existants (ces deux derniers depuis la 1.0.0). */
export interface DmnAttachContext {
  elementId: string
  kind: DmnReferencedKind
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

/** Un élément sélectionné dans le schéma (`SelectedElement`). */
export interface DmnSelectedElement {
  elementId: string
  /** Nature DMN : decision, inputData, knowledgeSource, bkm… */
  nature: string
  nom: string
  reference?: DmnObjectRef
}

/** Un élément proposé au délégué `search` (`SearchCandidate`) : un élément dessiné sur le
 * schéma, rattaché ou non à un objet de la cartographie (3.0.0). `cle` : la clé de l'objet
 * pour un élément rattaché, sinon l'identifiant DMN de l'élément. `objet` : la référence lue
 * dans le fichier, et le nom que l'hôte a donné en dernier pour elle (`referencedObjects` de
 * `setXml`, `refreshReferencedNames`) ; pour un élément non rattaché, son identifiant et son
 * nom seulement. */
export interface DmnSearchCandidate {
  cle: string
  /** L'identifiant de l'élément (3.1.0) : `type/CLÉ` pour une référence typée, la clé seule
   *  pour une référence sans type, l'identifiant DMN pour un élément non rattaché. Deux
   *  objets de même clé et de types différents ont le même `cle` et des `id` différents. */
  id: string
  libelle: string
  trouve: boolean
  /** Vrai quand l'élément porte une référence : `cle` est alors la clé d'un objet de la
   *  cartographie. Ni la forme de la clé ni l'absence de `objet.type` ne le disent. */
  rattache: boolean
  objet: { cle: string; type?: string; nom?: string }
}

/** Une propriété modifiable d'un élément du schéma (`ElementPropertyName`, 1.0.0). */
export type DmnPropertyName =
  | 'nom'
  | 'description'
  | 'typeDonnee'
  | 'question'
  | 'reponsesAdmises'
  | 'typeSource'
  | 'emplacement'
  | 'texte'

/** Les propriétés d'un élément (`ElementProperties`) : `champs` dit lesquelles sa nature a,
 * dans l'ordre d'affichage. */
export type DmnElementProperties = Partial<Record<DmnPropertyName, string>> & {
  elementId: string
  nature: string
  champs: DmnPropertyName[]
  reference?: DmnObjectRef
}

/** Les propriétés globales du modèle (`ModelProperties`). */
export interface DmnModelProperties {
  nom: string
  description: string
  /** L'URI écrite dans le fichier ; absente, la norme veut dire FEEL. */
  langageExpression?: string
  langageExpressionLibelle: string
  espaceDeNoms: string
}

/** Les valeurs à proposer en liste plutôt qu'en texte libre (`PropertyChoices`). */
export interface DmnPropertyChoices {
  typesDeDonnee: { id: string; libelle: string; origine: 'feel' | 'modele' }[]
  langagesExpression: { libelle: string; uri: string }[]
}

/** Le style d'une forme (`UrbanDmnNodeStyle`). */
export interface DmnNodeStyle {
  fond?: string
  trait?: string
  police?: string
  traitStyle?: 'solid' | 'dashed' | 'dotted'
}

/** Le style du composant pour un style réglé dans Ossie (`motif` → `traitStyle`). */
export function nodeStyleOf(style: { fond?: string; trait?: string; police?: string; motif?: DmnNodeStyle['traitStyle'] } | undefined): DmnNodeStyle | undefined {
  if (!style) return undefined
  const out: DmnNodeStyle = {}
  if (style.fond) out.fond = style.fond
  if (style.trait) out.trait = style.trait
  if (style.police) out.police = style.police
  if (style.motif) out.traitStyle = style.motif
  return Object.keys(out).length > 0 ? out : undefined
}

/** Réapplique le motif de trait réglé par type aux éléments rattachés : il n'est pas écrit
 * dans le fichier DMN (présentation seulement, contrat d'urban-dmn), seules les couleurs y
 * voyagent. N'appelle que le motif, sans couleur : rien ne change dans le modèle, donc pas de
 * « modifié » à l'ouverture. En lecture seule aussi : depuis urban-dmn 3.0.1, le composant y
 * accepte un style fait du seul motif (il refusait tout `setNodeStyle` en 3.0.0, défaut
 * signalé). Un élément sans forme est ignoré. L'écran d'une décision et l'image d'un cliché
 * (ticket a4e837bb) passent par ici : l'export reprend ces motifs, l'image montre l'écran. */
export function applyTypePatterns(element: DmnElement, styles: Record<string, DmnShapeStyle> | undefined) {
  if (!styles) return
  for (const ref of element.references()) {
    const motif = styles[ref.type ?? '']?.motif
    if (!motif) continue
    try {
      element.setNodeStyle(ref.elementId, { traitStyle: motif })
    } catch {
      // Élément rattaché sans forme dessinée : pas de trait à styler.
    }
  }
}

/** Le résumé du modèle ouvert (`UrbanDmnSummary`) : des compteurs, pas la liste des éléments. */
export interface DmnSummary {
  decisions: number
  donneesEntree: number
  sourcesAutorite: number
  bkm: number
  references: DmnReference[]
}

/** `getExportCapabilities` et `exportDiagram` (standard d'export urban-*) : voir
 * `urbanExport.ts`. */
export interface DmnElement extends HTMLElement, StandardExport {
  /** Lecture seule : le même éditeur, verrouillé ; posé avant l'ajout à la page. */
  readOnly: boolean
  delegates: {
    resolveObjectName?: (ref: DmnObjectRef) => string | undefined
    /** Le style d'un élément rattaché à sa création (`UrbanDmnNodeStyle`), par type. */
    resolveNodeStyle?: (ref: DmnObjectRef & { kind: DmnReferencedKind }) => DmnNodeStyle | undefined
    /** Absent : pas de commande « Rattacher » (jamais en lecture seule). */
    attach?: (context: DmnAttachContext) => Promise<DmnHostObject | null>
    /** La recherche confiée à l'hôte (2.0.0) : reçoit TOUS les éléments dessinés sur le
     * schéma, rattachés ou non (3.0.0), rend les clés à garder, dans l'ordre. Absent, le
     * composant cherche seul. */
    search?: (texte: string, candidats: DmnSearchCandidate[]) => string[] | Promise<string[]>
  }
  setXml: (xml: string, options?: { referencedObjects?: ReadonlyArray<CartoDmnObject> }) => void
  getXml: () => string
  addReferencedNode: (options: DmnAddOptions) => string
  references: () => DmnReference[]
  /** Les éléments sélectionnés du schéma. */
  readonly selection: DmnSelectedElement[]
  /** Lève une erreur si aucun modèle n'est ouvert. */
  getSummary: () => DmnSummary
  /** API de propriétés (1.0.0) : la grille est celle d'Ossie (ticket dd4e4967). Une écriture
   *  refusée lève (`valeur_invalide`, `propriete_inconnue`, `lecture_seule`) sans rien
   *  écrire ; sinon une écriture qui change le modèle émet `urban-dmn-change`. */
  getElementProperties: (elementId: string) => DmnElementProperties
  setElementProperties: (elementId: string, patch: Partial<Record<DmnPropertyName, string>>) => boolean
  getModelProperties: () => DmnModelProperties
  setModelProperties: (patch: Partial<Pick<DmnModelProperties, 'nom' | 'description' | 'langageExpression' | 'espaceDeNoms'>>) => boolean
  getPropertyChoices: () => DmnPropertyChoices
  /** Fusionne le style d'une forme : couleurs écrites dans le fichier, motif de trait en
   *  présentation seulement. Lève sans forme dessinée, et en lecture seule. */
  setNodeStyle: (elementId: string, style: DmnNodeStyle) => void
  /** Pose (ou remplace) la référence d'un élément existant et le renomme si `nom` est donné. */
  setElementReference: (elementId: string, objet: DmnObjectRef & { nom?: string }) => void
  /** Les décisions du modèle courant, enregistré ou non (1.0.0) ; lève `aucun_modele` sans
   *  modèle ouvert. */
  decisions: () => DmnDecisionEntry[]
  refreshReferencedNames: (objects: ReadonlyArray<CartoDmnObject>) => number
  openDecisionTable: (nodeId?: string) => Promise<string>
  closeDecisionTable: () => void
  readonly openedDecisionId: string | undefined
  readonly originalVersion: string | undefined
  readonly lastError: string | undefined
  /** Centre le schéma à un zoom lisible (1.0.0). Sans effet quand la table est affichée ;
   *  lève `aucun_modele` sans modèle ouvert. */
  fit: () => void
  /** Les éléments dessinés sur le schéma (décisions, données d'entrée, modèles de
   *  connaissance, sources d'autorité, services de décision), rattachés ou non (3.0.0), dont
   *  le libellé contient le texte, casse et accents ignorés ; ni annotations ni liens. `cle` :
   *  la clé de l'objet de la cartographie pour un élément rattaché, sinon l'identifiant DMN de
   *  l'élément. Un texte vide les liste tous, aucun modèle ouvert : liste vide. */
  search: (texte: string) => Promise<{ cle: string; id: string; libelle: string }[]>
  /** Sélectionne dans le schéma toutes les formes de l'objet de cet identifiant `type/CLÉ`
   *  (3.1.0 : l'`id` de `search`), ou de tous les objets d'une clé seule, ou, si aucune ne
   *  la porte, celles de l'élément dont c'est l'identifiant DMN (3.0.0), et les amène à
   *  l'écran ; revient d'abord au schéma si une table est affichée. Émet
   *  `urban-dmn-selection`. `false` : aucun élément dessiné ne correspond. */
  select: (idOuCle: string) => boolean
}

/** Le nom à jour de l'objet d'une référence, parmi les objets référencés rendus par le
 * serveur. Ticket cfd71bdf : par son type et sa clé (une clé n'est unique que dans son type,
 * ticket 421832ee) ; à défaut — type absent, ou fichier venu d'un autre espace — par sa clé
 * seule si elle ne désigne qu'un objet de la liste, règle du serveur pour retrouver un
 * objet ; sinon aucun nom, et le composant garde le sien plutôt que celui d'un autre objet. */
export function referencedName(references: ReadonlyArray<CartoDmnObject>, ref: DmnObjectRef): string | undefined {
  const exact = references.find((r) => r.cle === ref.cle && r.type === ref.type)
  if (exact) return exact.nom
  const same = references.filter((r) => r.cle === ref.cle)
  return same.length === 1 ? same[0]!.nom : undefined
}

/** La recherche d'une décision étendue aux objets liés : un élément rattaché est aussi
 * trouvé par le nom de son objet dans la cartographie, et par le nom des objets que la
 * cartographie relie à cet objet (`related`). `nameOf` : le nom de l'objet, à jour (rien si
 * l'hôte ne connaît pas l'objet : le nom que le composant a retenu sert alors). Un élément
 * non rattaché n'a pas d'objet derrière lui : il se trouve par son seul nom, et sa clé —
 * l'identifiant DMN, interne au composant — n'est pas montrée comme code. */
export function dmnLinkedSearch(
  nameOf: (ref: DmnObjectRef) => string | undefined,
  related?: RelatedNames,
): LinkedSearch<DmnSearchCandidate> {
  return linkedSearch(
    ({ cle, id, libelle, trouve, rattache, objet }) => ({
      // L'identifiant `type/CLÉ` (3.1.0, ticket cfd71bdf) : c'est lui que `search` rend, que le
      // délégué renvoie et que `select` reçoit ; deux objets de même clé restent distincts.
      key: id,
      found: trouve,
      label: libelle,
      // Le type avec la clé (ticket cfd71bdf) : une clé n'est unique que dans son type.
      linked: rattache ? [nameOf({ cle, type: objet.type }) ?? objet.nom] : [],
      object: rattache ? cartoObject(cle, objet.type) : undefined,
      internal: !rattache,
    }),
    related,
  )
}

/** Recherche, sélection et cadrage d'une décision, dans la forme commune aux diagrammes. */
export function dmnNavigator(element: DmnElement, linked?: LinkedSearch<DmnSearchCandidate>): DiagramNavigator {
  return {
    search: async (text) => (await element.search(text)).map((m) => diagramMatch(m.id, m.libelle, text, linked)),
    select: (id) => element.select(id),
    fit: () => void accepted(() => element.fit()),
  }
}

/** Une décision du modèle (`DecisionEntry`, 1.0.0) : dessinée ou non, dans l'ordre du
 * modèle ; `elementId` va tel quel à `openDecisionTable`. */
export interface DmnDecisionEntry {
  elementId: string
  nom: string
  /** Vrai quand son expression est une table de décision. */
  aTable: boolean
}

/** Ce que fait « Table » (tickets a82fa90f et f797b23c) : ouvrir une décision (sans id :
 * liste illisible), demander laquelle (`among` : parmi celles sélectionnées, ou parmi toutes
 * celles du modèle), ou rien (aucune décision). */
export type DmnTableTarget =
  | { kind: 'open'; decisionId?: string }
  | { kind: 'choose'; among: 'selection' | 'model'; decisions: DmnDecisionEntry[] }
  | { kind: 'none' }

/** `decisions` : les décisions du modèle (`decisions()`), `null` si elles n'ont pas pu être
 * lues. */
export function tableTarget(
  selection: ReadonlyArray<DmnSelectedElement>,
  decisions: ReadonlyArray<DmnDecisionEntry> | null,
): DmnTableTarget {
  // Une Input Data (ou tout autre élément) sélectionnée compte comme « aucune décision
  // sélectionnée » ; une sélection multiple ne garde que ses décisions.
  const selected = selection.filter((e) => e.nature === 'decision')
  if (selected.length === 1) return { kind: 'open', decisionId: selected[0]!.elementId }
  if (selected.length > 1) {
    const entry = (e: DmnSelectedElement): DmnDecisionEntry =>
      decisions?.find((d) => d.elementId === e.elementId) ?? { elementId: e.elementId, nom: e.nom, aTable: true }
    return { kind: 'choose', among: 'selection', decisions: selected.map(entry) }
  }
  // Liste illisible (`decisions()` a levé) : repli VOLONTAIRE sur l'ouverture sans id, où le
  // composant prend la première décision — le comportement d'avant ces tickets, plutôt
  // qu'une erreur qui bloquerait le bouton (critère 6 du ticket f797b23c).
  if (decisions === null) return { kind: 'open' }
  if (decisions.length === 0) return { kind: 'none' }
  if (decisions.length === 1) return { kind: 'open', decisionId: decisions[0]!.elementId }
  // Plusieurs décisions, aucune sélectionnée : toutes sont proposées, celles sans table
  // comprises (le composant offre alors d'en créer une). Écarté : lire le XML côté Ossie
  // pour les lister — l'hôte n'analyse pas le DMN ; `decisions()` (1.0.0) les donne.
  return { kind: 'choose', among: 'model', decisions: [...decisions] }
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
