import { api } from '../apiClient'
import type { DomainDiagram, SnapshotGenre, SnapshotSource } from '../apiClient'
import { CLASS_ERROR_EVENT, CLASS_REFERENCE_UNRESOLVED, CLASS_RESOLVED_EVENT, CLASS_TAG, loadUrbanClass } from '../urbanClass'
import type { ClassErrorDetail, ClassReference, ClassResolvedDetail, ClassSchemaResolver, UrbanClassElement } from '../urbanClass'
import { ARCHIMATE_TAG, loadUrbanArchimate } from '../cartographie/urbanArchimate'
import type { ArchimateElement } from '../cartographie/urbanArchimate'
import { withoutVanished } from '../cartographie/VanishedItems'
import { applyReferenceStyles, applyRelationStyles, fetchRelationStyles } from '../cartographie/relationStyles'
import { BPMN_TAG, loadUrbanBpmn } from '../cartographie/urbanBpmn'
import type { BpmnElement } from '../cartographie/urbanBpmn'
import { DMN_TAG, applyTypePatterns, loadUrbanDmn } from '../cartographie/urbanDmn'
import type { DmnElement } from '../cartographie/urbanDmn'
import { exportSession } from '../cartographie/urbanExport'
import { SEQUENCE_TAG, applySequenceDrawing, loadUrbanSequence } from '../cartographie/urbanSequence'
import type { SequenceElement } from '../cartographie/urbanSequence'

// D'où vient le dessin d'un cliché. Le composant du genre est chargé avec :
// - la version PUBLIÉE du document pour prendre un cliché (ticket 713ea657) : un lecteur
//   extérieur ne voit jamais une version non fusionnée (epic be2785a7) ;
// - le contenu qui VA être publié (la vue avec le brouillon) pour le recalculer à la
//   publication (ticket 417b9411), quelle que soit la vue choisie à l'écran.
// Le composant rend son SVG complet par le standard d'export urban-* ; le cadre en découpe la
// zone (`snapshotFrame.ts`). Chaque genre s'enregistre ici (séquences : ticket f67dbc4b ;
// processus BPMN : ticket 59ac0d8d ; décisions DMN : ticket acbc47fe ; diagrammes de datasets :
// ticket 91a40b5e).

export interface Drawing {
  /** Le SVG complet du dessin, en coordonnées du dessin. */
  svg: string
  /** La vue dessinée, pour un genre qui en a plusieurs (modèle ArchiMate). */
  view?: string
  views: { id: string; name: string }[]
}

/** Produit le dessin d'une vue (absente : la vue par défaut du document). */
export type DrawFn = (view?: string) => Promise<Drawing>

export interface At {
  spaceId: string
  branchId: string
  key: string
}

interface GenreSource {
  tag: string
  define: () => Promise<unknown>
  fill: (element: HTMLElement, at: At, source: SnapshotSource) => Promise<void>
}

/** Ce que désigne la clé d'un diagramme de datasets exposé (ticket 91a40b5e), la même que
 * celle du serveur (`snapshots/classes.py`) : `<domaine>` (le domaine entier),
 * `<domaine>/<dataset>` (le dataset et ses voisins directs) ou `<domaine>:<slug>` (un
 * diagramme ajouté au domaine). Un nom de domaine n'a ni `/` ni `:`. */
export type ClassDiagramTarget =
  | { kind: 'domain'; domain: string }
  | { kind: 'dataset'; domain: string; dataset: string }
  | { kind: 'added'; domain: string; slug: string }

export function classDiagramKey(target: ClassDiagramTarget): string {
  if (target.kind === 'dataset') return `${target.domain}/${target.dataset}`
  if (target.kind === 'added') return `${target.domain}:${target.slug}`
  return target.domain
}

export function classDiagramTarget(key: string): ClassDiagramTarget {
  const slash = key.indexOf('/')
  const colon = key.indexOf(':')
  if (slash >= 0 && (colon < 0 || slash < colon)) return { kind: 'dataset', domain: key.slice(0, slash), dataset: key.slice(slash + 1) }
  if (colon >= 0) return { kind: 'added', domain: key.slice(0, colon), slug: key.slice(colon + 1) }
  return { kind: 'domain', domain: key }
}

/** Le délégué `schemaResolver` d'un diagramme de datasets ouvert depuis le domaine `home` : le
 * schéma d'un dataset se demande à son domaine (un diagramme ajouté montre des datasets
 * d'autres domaines), et le titre d'une boîte d'un autre domaine commence par le nom du sien,
 * comme son libellé dans le texte (ticket 579e0064). `view` : la vue lue, pour un cliché. */
export function datasetSchemaResolver(spaceId: string, branchId: string, home: string, view?: SnapshotSource): ClassSchemaResolver {
  return async (reference: ClassReference) => {
    const slash = reference.cle.indexOf('/')
    const domain = reference.cle.slice(0, slash)
    const schema = await api.getDomainDiagramSchema(spaceId, branchId, domain, reference.cle, view)
    if (domain === home) return schema
    const title = typeof schema.title === 'string' ? schema.title : reference.cle.slice(slash + 1)
    return { ...schema, title: `${domain} / ${title}` }
  }
}

/** Délai laissé aux boîtes « par référence » pour se résoudre avant l'export. */
export const CLASS_RESOLVE_TIMEOUT_MS = 20_000

async function classDiagramOf(target: ClassDiagramTarget, at: At, source: SnapshotSource): Promise<DomainDiagram> {
  if (target.kind === 'dataset') return api.getDatasetDiagram(at.spaceId, at.branchId, target.domain, target.dataset, source)
  if (target.kind === 'added') return (await api.getClassDiagram(at.spaceId, at.branchId, target.domain, target.slug, source)).diagram
  return api.getDomainDiagram(at.spaceId, at.branchId, target.domain, source)
}

/** Charge le diagramme et attend que chaque boîte « par référence » ait son contenu :
 * l'export part du modèle, une boîte encore vide le serait dans l'image. Une boîte dont le
 * contenu ne se charge pas fait échouer le dessin plutôt que de figer une image incomplète. */
function loadClassDiagram(element: UrbanClassElement, diagram: DomainDiagram): Promise<void> {
  const references = Object.values(diagram.extend?.items ?? {}).some((entry) => entry.contenu === 'reference')
  if (!references) {
    element.setSource({ mermaid: diagram.mermaid, extend: diagram.extend })
    return Promise.resolve()
  }
  return new Promise<void>((resolve, reject) => {
    const messages: string[] = []
    const onError = (event: Event) => {
      const detail = (event as CustomEvent<ClassErrorDetail>).detail
      if (detail?.code === CLASS_REFERENCE_UNRESOLVED) messages.push(detail.message)
    }
    const done = (error?: Error) => {
      window.clearTimeout(timer)
      element.removeEventListener(CLASS_RESOLVED_EVENT, onResolved)
      element.removeEventListener(CLASS_ERROR_EVENT, onError)
      if (error) reject(error)
      else resolve()
    }
    const onResolved = (event: Event) => {
      const failed = (event as CustomEvent<ClassResolvedDetail>).detail?.failed ?? []
      done(failed.length > 0 ? new Error(messages.join(' ') || failed.join(', ')) : undefined)
    }
    const timer = window.setTimeout(() => done(new Error(CLASS_REFERENCE_UNRESOLVED)), CLASS_RESOLVE_TIMEOUT_MS)
    element.addEventListener(CLASS_RESOLVED_EVENT, onResolved)
    element.addEventListener(CLASS_ERROR_EVENT, onError)
    element.setSource({ mermaid: diagram.mermaid, extend: diagram.extend })
  })
}

const SOURCES: Record<SnapshotGenre, GenreSource> = {
  modeles: {
    tag: ARCHIMATE_TAG,
    define: loadUrbanArchimate,
    fill: async (element, at, source) => {
      // Ticket 1b3f33e3 : un cliché montre le dessin tel que l'espace le règle, style du trait
      // des relations par type compris, lu dans la même version que le modèle (publiée, ou
      // celle qui va l'être) : un réglage pas encore publié n'atteint pas un lecteur extérieur.
      const [model, styles] = await Promise.all([
        api.getCartoModelHydrated(at.spaceId, at.branchId, at.key, source),
        fetchRelationStyles(at.spaceId, at.branchId, source),
      ])
      const archimate = element as ArchimateElement
      archimate.readOnly = true
      applyRelationStyles(archimate, styles)
      // Ticket D12 : un modèle qui cite un objet disparu porte `disparus`, que le contrat du
      // composant refuse. Retiré ici, sans les noms « ⚠ Disparu » de l'éditeur : l'image
      // montre la boîte de remplacement, nommée par sa clé.
      await archimate.loadModel(withoutVanished(model))
    },
  },
  // Ticket f67dbc4b : une seule vue, le diagramme entier. Couleurs par défaut du composant
  // (thème « light ») : l'image ne dépend pas de l'apparence de l'écran de qui la calcule.
  sequences: {
    tag: SEQUENCE_TAG,
    define: loadUrbanSequence,
    fill: async (element, at, source) => {
      // Ticket e64d1d6b : les messages liés à une relation prennent le style de son type, lu
      // dans la même version que la séquence (comme pour un modèle, ticket 1b3f33e3).
      const [content, styles] = await Promise.all([
        api.cartoSequenceContent(at.spaceId, at.branchId, at.key, source),
        fetchRelationStyles(at.spaceId, at.branchId, source),
      ])
      const sequence = element as SequenceElement
      sequence.readonly = true
      applyReferenceStyles(sequence, styles)
      // Les icônes et l'écart de la même version (epic 35d47731), comme dans l'éditeur.
      applySequenceDrawing(sequence, content)
      sequence.setSource({ mermaid: content.mermaid, extend: content.extend })
    },
  },
  // Ticket 59ac0d8d : le processus entier, avec les noms à jour des objets référencés.
  processus: {
    tag: BPMN_TAG,
    define: loadUrbanBpmn,
    fill: async (element, at, source) => {
      const content = await api.getCartoProcessContent(at.spaceId, at.branchId, at.key, source)
      const bpmn = element as BpmnElement
      bpmn.readOnly = true
      await bpmn.loadXml(content.content, { references: content.references })
    },
  },
  // Ticket acbc47fe : le graphe des décisions (DRD), premier genre de l'export SVG de
  // urban-dmn. Une table de décision attend un export d'image du composant (ticket 884646c9
  // du backlog urban-dmn) : Ossie ne la dessine pas lui-même.
  // Ticket a4e837bb : l'image montre les styles par type de l'écran. Les couleurs voyagent
  // dans le fichier (DMNDI), que l'export dessine avec ses couleurs par défaut fixes, quel que
  // soit le thème de qui calcule l'image ; le motif de trait, hors du fichier, est réappliqué
  // comme à l'écran avant l'export.
  decisions: {
    tag: DMN_TAG,
    define: loadUrbanDmn,
    fill: async (element, at, source) => {
      const content = await api.getCartoDecisionContent(at.spaceId, at.branchId, at.key, source)
      const dmn = element as DmnElement
      dmn.readOnly = true
      dmn.setXml(content.content, { referencedObjects: content.references })
      if (dmn.lastError) throw new Error(dmn.lastError)
      applyTypePatterns(dmn, content.styles)
    },
  },
  // Ticket 91a40b5e : un diagramme de datasets (domaine, dataset, diagramme ajouté), généré par
  // le serveur à chaque ouverture, avec ses positions rangées ; le contenu des boîtes vient des
  // schémas des datasets, lus dans la même vue. Couleurs claires de l'export (thème par défaut
  // du standard) : l'image ne dépend pas de l'apparence de l'écran de qui la calcule.
  // Constaté dans Chromium le 10 décembre 2026 : l'export d'urban-class 1.1.0 ne dessine pas
  // le contenu résolu des boîtes par référence (titres seuls), alors que l'écran le montre.
  // Ticket du backlog urban-class 3e20ee3d. Ossie attend tout de même la résolution : le jour
  // où l'export la reprend, l'image montre les attributs sans changement ici.
  classes: {
    tag: CLASS_TAG,
    define: loadUrbanClass,
    fill: async (element, at, source) => {
      const target = classDiagramTarget(at.key)
      const diagram = await classDiagramOf(target, at, source)
      const drawing = element as UrbanClassElement
      // Comme à l'écran (`ClassDiagram.tsx`) : la structure à l'hôte, puis la lecture seule.
      drawing.structure = 'host'
      drawing.toolbox = 'none'
      drawing.readonly = true
      drawing.schemaResolver = datasetSchemaResolver(at.spaceId, at.branchId, target.domain, source)
      await loadClassDiagram(drawing, diagram)
    },
  },
}

/** Le dessin d'un document par son composant ; un élément chargé une fois sert toutes les vues. */
export function documentDrawing(genre: SnapshotGenre, at: At, source: SnapshotSource): DrawFn {
  const kind = SOURCES[genre]
  const session = exportSession({
    tag: kind.tag,
    define: kind.define,
    fill: (element) => kind.fill(element, at, source),
  })
  return async (view) => {
    const made = await session.produce({ format: 'svg', ...(view ? { view } : {}) })
    return { svg: made.text, view: made.view, views: made.views ?? [] }
  }
}
