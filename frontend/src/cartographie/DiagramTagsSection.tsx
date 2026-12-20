import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import { GovernedTagsSection } from './ObjectTagsSection'

// Tags gouvernés d'un modèle ArchiMate ou d'une séquence (epic 6f1f8d13, ticket ee5256c9), d'un
// processus BPMN ou d'une décision DMN (ticket 7658c23f).
// Gael, 19/12/2026 : « est ce qu'il y a possibilité de taguer les documents ? à vocation d'être
// indexé pour être recherché ». Même section que la fiche d'un objet, rangée dans la fenêtre
// « Propriétés » du diagramme (Gael, 12/12/2026 : « gagner de l'espace sur la vue de travail »).
// Écart voulu avec le reste de la fenêtre : un tag s'enregistre tout de suite, par sa propre
// route, sans attendre « Enregistrer » ; l'enregistrement du dessin ne le touche pas.

export const DIAGRAM_TAGS_KEY = 'carto-diagram-tags'

export type TaggedDiagram = { kind: 'modeles'; slug: string } | { kind: 'sequences' | 'processus' | 'decisions'; key: string }

// L'état « non publié » de la page et de la liste du genre, et le brouillon. Pas `carto-process`
// ni `carto-decision` : le contenu ouvert dans l'éditeur est rangé sous ces clés, et le relire
// rechargerait le dessin pour un changement qu'il ne montre pas (les tags restent hors de
// l'éditeur, le serveur les garde à l'enregistrement).
const INVALIDATED: Record<TaggedDiagram['kind'], string[]> = {
  modeles: ['carto-model', 'carto-models', 'draft', 'draftChanges'],
  sequences: ['carto-sequence', 'carto-sequences', 'draft', 'draftChanges'],
  processus: ['carto-processes', 'draft', 'draftChanges'],
  decisions: ['carto-decisions', 'draft', 'draftChanges'],
}

export function DiagramTagsSection({
  spaceId,
  branchId,
  diagram,
  readOnly,
}: {
  spaceId: string
  branchId: string
  diagram: TaggedDiagram
  /** Pas le droit de modifier le diagramme : tags montrés, ni retrait ni ajout. */
  readOnly: boolean
}) {
  const { t } = useTranslation()
  const id = diagram.kind === 'modeles' ? diagram.slug : diagram.key
  return (
    <GovernedTagsSection
      queryKey={[DIAGRAM_TAGS_KEY, spaceId, branchId, diagram.kind, id]}
      load={() => api.getCartoDiagramTags(spaceId, branchId, diagram.kind, id)}
      save={(tags) => api.saveCartoDiagramTags(spaceId, branchId, diagram.kind, id, tags)}
      invalidate={INVALIDATED[diagram.kind]}
      readOnly={readOnly}
      emptyText={t('cartoDiagramTagsNone')}
      className="field stack stack-tight"
      hint={t('cartoDiagramTagsHint')}
    />
  )
}
