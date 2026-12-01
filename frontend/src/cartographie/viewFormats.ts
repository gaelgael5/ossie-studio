import type { ComponentType } from 'react'
import type { CartoObjectDetail, CartoView } from '../apiClient'
import { MATRIX_FORMAT } from './MatrixView'
import { SANKEY_FORMAT } from './SankeyView'
import { NEIGHBOURHOOD_FORMAT } from './NeighbourhoodView'

// Le registre des formats de vue des relations (ticket 9dcdab3d) : chaque format livré
// (matrice, Sankey, voisinage) y déclare son nom, sa vue vierge, son éditeur de réglage
// et son rendu dans la fiche. Un format absent du registre est conservé tel quel dans le
// réglage et n'est pas rendu dans la fiche.

export interface ViewEditorProps {
  spaceId: string
  branchId: string
  view: CartoView
  rank: number
  /** Les types de relation de l'espace (slug, titre). */
  relationTypes: { slug: string; title: string }[]
  /** Les types d'objet de l'espace (slug, titre). */
  objectTypes: { slug: string; title: string }[]
  disabled: boolean
  onChange: (view: CartoView) => void
}

export interface ViewRenderProps {
  detail: CartoObjectDetail
  view: CartoView
}

export interface ViewFormat {
  /** La clé de traduction du nom du format. */
  label: string
  /** Une vue vierge de ce format. */
  create: () => CartoView
  Editor: ComponentType<ViewEditorProps>
  Render: ComponentType<ViewRenderProps>
  /** Un réglage incomplet ne s'enregistre pas. */
  incomplete?: (view: CartoView) => boolean
}

export const VIEW_FORMATS: Record<string, ViewFormat> = {
  // Matrice (ticket a6024b5f).
  matrice: MATRIX_FORMAT,
  // Sankey (ticket f92a7f94).
  sankey: SANKEY_FORMAT,
  // Voisinage (ticket f0ac44f6).
  voisinage: NEIGHBOURHOOD_FORMAT,
}
