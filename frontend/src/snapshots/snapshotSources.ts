import { api } from '../apiClient'
import type { SnapshotGenre } from '../apiClient'
import { ARCHIMATE_TAG, loadUrbanArchimate } from '../cartographie/urbanArchimate'
import type { ArchimateElement } from '../cartographie/urbanArchimate'
import { exportSession } from '../cartographie/urbanExport'

// D'où vient le dessin d'un cliché (ticket 713ea657) : le composant du genre, chargé avec la
// version PUBLIÉE du document (`view=published`) — le cliché la montre, un lecteur extérieur ne
// voit jamais une version non fusionnée (epic be2785a7). Le composant rend son SVG complet par
// le standard d'export urban-* ; le cadre en découpe la zone (`snapshotFrame.ts`). Un genre
// ajouté plus tard (séquences, BPMN, DMN, classes) s'enregistre ici.

export interface Drawing {
  /** Le SVG complet du dessin, en coordonnées du dessin. */
  svg: string
  /** La vue dessinée, pour un genre qui en a plusieurs (modèle ArchiMate). */
  view?: string
  views: { id: string; name: string }[]
}

/** Produit le dessin d'une vue (absente : la vue par défaut du document). */
export type DrawFn = (view?: string) => Promise<Drawing>

interface At {
  spaceId: string
  branchId: string
  key: string
}

interface SnapshotSource {
  tag: string
  define: () => Promise<unknown>
  fill: (element: HTMLElement, at: At) => Promise<void>
}

const SOURCES: Record<SnapshotGenre, SnapshotSource> = {
  modeles: {
    tag: ARCHIMATE_TAG,
    define: loadUrbanArchimate,
    fill: async (element, at) => {
      const model = await api.getCartoModelHydrated(at.spaceId, at.branchId, at.key, true)
      const archimate = element as ArchimateElement
      archimate.readOnly = true
      await archimate.loadModel(model)
    },
  },
}

/** Le dessin d'un document par son composant ; un élément chargé une fois sert toutes les vues. */
export function publishedDrawing(genre: SnapshotGenre, at: At): DrawFn {
  const source = SOURCES[genre]
  const session = exportSession({
    tag: source.tag,
    define: source.define,
    fill: (element) => source.fill(element, at),
  })
  return async (view) => {
    const made = await session.produce({ format: 'svg', ...(view ? { view } : {}) })
    return { svg: made.text, view: made.view, views: made.views ?? [] }
  }
}
