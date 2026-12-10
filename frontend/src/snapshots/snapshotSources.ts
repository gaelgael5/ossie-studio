import { api } from '../apiClient'
import type { SnapshotGenre, SnapshotSource } from '../apiClient'
import { ARCHIMATE_TAG, loadUrbanArchimate } from '../cartographie/urbanArchimate'
import type { ArchimateElement } from '../cartographie/urbanArchimate'
import { exportSession } from '../cartographie/urbanExport'

// D'où vient le dessin d'un cliché. Le composant du genre est chargé avec :
// - la version PUBLIÉE du document pour prendre un cliché (ticket 713ea657) : un lecteur
//   extérieur ne voit jamais une version non fusionnée (epic be2785a7) ;
// - le contenu qui VA être publié (la vue avec le brouillon) pour le recalculer à la
//   publication (ticket 417b9411), quelle que soit la vue choisie à l'écran.
// Le composant rend son SVG complet par le standard d'export urban-* ; le cadre en découpe la
// zone (`snapshotFrame.ts`). Un genre ajouté plus tard (séquences, BPMN, DMN, classes)
// s'enregistre ici.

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
