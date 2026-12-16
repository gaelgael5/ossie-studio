import { api } from '../apiClient'
import type { CartoRelationStyle, CartoTypeSummary, SnapshotSource } from '../apiClient'

// Le style du trait des relations, par type (ticket 1b3f33e3, epic « Style des relations par
// type ») : partout où Ossie dessine un modèle ArchiMate avec le composant (éditeur, lecteur,
// exports d'image, clichés), il lui transmet la table `{ slug du type: style }` des types de
// relation qui en ont un (`setRelationStyles`, urban-archimate 0.16.0). La clé est le slug du
// type de l'espace, le champ `type` de l'objet de relation, que le composant lit dans
// `documents[].data.type` (ou `generique.type` d'un lien dessiné de maquette).
//
// La table se lit dans la liste des types (`style`, ticket 19e6b7fe : champs valides, types de
// relation seulement) plutôt que dans le modèle hydraté : celui-ci ne porte que les types de
// ses objets, pas celui d'un lien générique de maquette. Elle n'est jamais écrite dans le
// modèle : le composant la garde hors de ce que `save()` rend.

/** La table que reçoit `setRelationStyles` ; `{}` : la notation partout. */
export type RelationStyles = Record<string, CartoRelationStyle>

export const NO_RELATION_STYLES: RelationStyles = {}

/** La table des styles, tirée de la liste des types de l'espace. */
export function relationStylesOf(types: readonly CartoTypeSummary[] | undefined): RelationStyles {
  const table: RelationStyles = {}
  for (const type of types ?? []) {
    if (type.style && Object.keys(type.style).length > 0) table[type.slug] = type.style
  }
  return table
}

/** La table des styles de la vue lue : `view` pour un cliché, qui dessine la version publiée
 * (ou celle qui va l'être) et doit prendre les styles de cette même version. */
export async function fetchRelationStyles(spaceId: string, branchId: string, view?: SnapshotSource): Promise<RelationStyles> {
  return relationStylesOf((await api.listCartoTypes(spaceId, branchId, view)).types)
}

/** Ce qu'il faut de l'élément : la méthode est facultative (une version du composant qui ne
 * l'a pas dessine la notation, sans casser). */
interface StyledElement {
  setRelationStyles?: (styles: RelationStyles) => void
}

/** Donne la table au composant ; permis avant l'ajout au document et en lecture seule. */
export function applyRelationStyles(element: StyledElement, styles: RelationStyles): void {
  element.setRelationStyles?.(styles)
}

/** Une séquence (ticket e64d1d6b, Gael 15/12/2026 : « il faut le faire pour les diagrammes de
 * séquence également ») : un message lié à une relation (`reference`) prend le style du type
 * de cette relation. urban-sequence (2.1.0) reçoit la même table, par `setReferenceStyles` ;
 * la méthode est facultative de même. */
interface ReferenceStyledElement {
  setReferenceStyles?: (styles: RelationStyles) => void
}

export function applyReferenceStyles(element: ReferenceStyledElement, styles: RelationStyles): void {
  element.setReferenceStyles?.(styles)
}
