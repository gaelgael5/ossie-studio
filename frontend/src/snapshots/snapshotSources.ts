import { api } from '../apiClient'
import type { SnapshotGenre, SnapshotSource } from '../apiClient'
import { ARCHIMATE_TAG, loadUrbanArchimate } from '../cartographie/urbanArchimate'
import type { ArchimateElement } from '../cartographie/urbanArchimate'
import { BPMN_TAG, loadUrbanBpmn } from '../cartographie/urbanBpmn'
import type { BpmnElement } from '../cartographie/urbanBpmn'
import { DMN_TAG, applyTypePatterns, loadUrbanDmn } from '../cartographie/urbanDmn'
import type { DmnElement } from '../cartographie/urbanDmn'
import { exportSession } from '../cartographie/urbanExport'
import { SEQUENCE_TAG, loadUrbanSequence } from '../cartographie/urbanSequence'
import type { SequenceElement } from '../cartographie/urbanSequence'

// D'où vient le dessin d'un cliché. Le composant du genre est chargé avec :
// - la version PUBLIÉE du document pour prendre un cliché (ticket 713ea657) : un lecteur
//   extérieur ne voit jamais une version non fusionnée (epic be2785a7) ;
// - le contenu qui VA être publié (la vue avec le brouillon) pour le recalculer à la
//   publication (ticket 417b9411), quelle que soit la vue choisie à l'écran.
// Le composant rend son SVG complet par le standard d'export urban-* ; le cadre en découpe la
// zone (`snapshotFrame.ts`). Chaque genre s'enregistre ici (séquences : ticket f67dbc4b ;
// processus BPMN : ticket 59ac0d8d ; décisions DMN : ticket acbc47fe).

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

const SOURCES: Record<SnapshotGenre, GenreSource> = {
  modeles: {
    tag: ARCHIMATE_TAG,
    define: loadUrbanArchimate,
    fill: async (element, at, source) => {
      const model = await api.getCartoModelHydrated(at.spaceId, at.branchId, at.key, source)
      const archimate = element as ArchimateElement
      archimate.readOnly = true
      await archimate.loadModel(model)
    },
  },
  // Ticket f67dbc4b : une seule vue, le diagramme entier. Couleurs par défaut du composant
  // (thème « light ») : l'image ne dépend pas de l'apparence de l'écran de qui la calcule.
  sequences: {
    tag: SEQUENCE_TAG,
    define: loadUrbanSequence,
    fill: async (element, at, source) => {
      const content = await api.cartoSequenceContent(at.spaceId, at.branchId, at.key, source)
      const sequence = element as SequenceElement
      sequence.readonly = true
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
