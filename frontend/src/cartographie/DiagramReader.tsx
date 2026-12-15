import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { ErrorList } from '../components/ErrorList'
import { errorMessages } from '../errors'
import { DecisionEditor } from './DecisionEditor'
import type { DecisionView } from './DecisionEditor'
import { ModelDiagram } from './ModelDiagram'
import { ProcessEditor } from './ProcessEditor'
import { SequenceEditor } from './SequenceEditor'
import { api } from '../apiClient'
import { forEditor, vanishedKeys } from './VanishedItems'
import {
  cartoDecisionContentQuery,
  cartoModelHydratedQuery,
  cartoProcessContentQuery,
  cartoSequenceContentQuery,
  sequenceOpening,
  sequenceServerReferences,
} from './diagramQueries'
import { useRelatedNames } from './relatedNames'
import { relationStylesOf } from './relationStyles'
import type { ArchimateDelegates } from './urbanArchimate'
import type { BpmnDelegates } from './urbanBpmn'

// Un diagramme de la cartographie en lecture seule, hors de son écran d'édition (ticket
// 47ee3580 : le volet de la Documentation). Gael : « quand on clic sur un diagram on
// affiche directement le diagram dans la boite à outils. il reste en lecture seule. »
//
// Ce sont les éditeurs des écrans d'édition, en `readOnly` — le ticket interdit d'écrire un
// rendu propre à la Documentation —, alimentés par les mêmes lectures (`diagramQueries`) :
// le contenu de la branche courante, noms des objets à jour. Rien ne s'enregistre ici :
// pas de `useUnsaved`, donc ni indicateur « modifié » ni « quitter sans enregistrer ».
// La recherche (Ctrl/Commande + F) y trouve aussi un objet par le nom d'un objet relié,
// comme dans l'écran d'édition (`useRelatedNames`).
// Aucun délégué : en lecture seule, les composants n'ont ni boîte à outils ni pose.

/** Les types d'éléments d'un thème qui sont des diagrammes. Les diagrammes de classes et de
 *  datasets (epic dfd37035) n'ont pas encore d'affichage en lecture seule : hors liste. */
export const DIAGRAM_TYPES = ['carto_modele', 'processus', 'decision', 'sequence'] as const
export type DiagramType = (typeof DIAGRAM_TYPES)[number]

export function isDiagramType(type: string): type is DiagramType {
  return (DIAGRAM_TYPES as readonly string[]).includes(type)
}

interface Props {
  spaceId: string
  branchId: string
  type: DiagramType
  /** Le slug d'un modèle, la clé d'un processus, d'une décision ou d'une séquence. */
  id: string
}

export function DiagramReader({ type, ...props }: Props) {
  // La clé : un autre diagramme démonte l'éditeur précédent avant de monter le suivant.
  const key = `${type}:${props.id}`
  switch (type) {
    case 'carto_modele':
      return <ModelReader key={key} {...props} />
    case 'processus':
      return <ProcessReader key={key} {...props} />
    case 'decision':
      return <DecisionReader key={key} {...props} />
    case 'sequence':
      return <SequenceReader key={key} {...props} />
  }
}

type ReaderProps = Omit<Props, 'type'>

const NO_ARCHIMATE_DELEGATES: ArchimateDelegates = {}
const NO_BPMN_DELEGATES: BpmnDelegates = {}

/** L'attente et l'erreur d'une lecture : l'erreur reste dans le volet, la page vit. */
function ReadState({ loading, error }: { loading: boolean; error: unknown }) {
  const { t } = useTranslation()
  return (
    <>
      <ErrorList messages={error ? errorMessages(t, error) : []} />
      {loading ? <p className="muted">{t('loading')}</p> : null}
    </>
  )
}

function ModelReader({ spaceId, branchId, id }: ReaderProps) {
  const { t } = useTranslation()
  const hydrated = useQuery(cartoModelHydratedQuery(spaceId, branchId, id))
  const related = useRelatedNames(spaceId, branchId)
  // Comme l'écran d'édition : les éléments disparus sont marqués pour le composant.
  // Leur nom « ⚠ … » en rouge (ticket 838c15e1).
  const model = useMemo(() => (hydrated.data ? forEditor(hydrated.data, t) : undefined), [hydrated.data, t])
  const inError = useMemo(() => vanishedKeys(hydrated.data), [hydrated.data])
  // Le style du trait des relations par type, comme dans l'éditeur (ticket 1b3f33e3) : même
  // requête, même cache que la liste des types.
  const types = useQuery({
    queryKey: ['carto-types', spaceId, branchId],
    queryFn: () => api.listCartoTypes(spaceId, branchId),
  })
  const relationStyles = useMemo(() => relationStylesOf(types.data?.types), [types.data])
  // Un lecteur : sans la marque « non traduit » (ticket 378c7cfb, décision de Gael du 15/12/2026).
  return (
    <>
      <ReadState loading={hydrated.isLoading} error={hydrated.error} />
      {model ? (
        <ModelDiagram
          hydrated={model}
          delegates={NO_ARCHIMATE_DELEGATES}
          readOnly
          related={related}
          noUntranslatedMark
          objectsInError={inError}
          relationStyles={relationStyles}
        />
      ) : null}
    </>
  )
}

function ProcessReader({ spaceId, branchId, id }: ReaderProps) {
  const content = useQuery(cartoProcessContentQuery(spaceId, branchId, id))
  const related = useRelatedNames(spaceId, branchId)
  return (
    <>
      <ReadState loading={content.isLoading} error={content.error} />
      {content.data ? (
        <ProcessEditor
          xml={content.data.content}
          references={content.data.references}
          delegates={NO_BPMN_DELEGATES}
          readOnly
          related={related}
        />
      ) : null}
    </>
  )
}

function DecisionReader({ spaceId, branchId, id }: ReaderProps) {
  const content = useQuery(cartoDecisionContentQuery(spaceId, branchId, id))
  const related = useRelatedNames(spaceId, branchId)
  // Le composant ouvre la table d'une décision depuis le schéma ; `onViewChange` garde la
  // vue demandée d'accord avec celle qu'il affiche (sinon il la refermerait).
  const [view, setView] = useState<DecisionView>('schema')
  return (
    <>
      <ReadState loading={content.isLoading} error={content.error} />
      {content.data ? (
        <DecisionEditor
          xml={content.data.content}
          references={content.data.references}
          view={view}
          readOnly
          related={related}
          onViewChange={setView}
        />
      ) : null}
    </>
  )
}

function SequenceReader({ spaceId, branchId, id }: ReaderProps) {
  const content = useQuery(cartoSequenceContentQuery(spaceId, branchId, id))
  const related = useRelatedNames(spaceId, branchId)
  // Les noms à jour des objets liés, comme à l'ouverture dans l'écran d'édition.
  const opening = useMemo(() => sequenceOpening(content.data, sequenceServerReferences(content.data)), [content.data])
  // Le style du trait des messages liés à une relation, par type (ticket e64d1d6b).
  const types = useQuery({
    queryKey: ['carto-types', spaceId, branchId],
    queryFn: () => api.listCartoTypes(spaceId, branchId),
  })
  const referenceStyles = useMemo(() => relationStylesOf(types.data?.types), [types.data])
  return (
    <>
      <ReadState loading={content.isLoading} error={content.error} />
      {content.data ? (
        <SequenceEditor
          mermaid={content.data.mermaid}
          extend={opening}
          view="diagram"
          readOnly
          related={related}
          referenceStyles={referenceStyles}
        />
      ) : null}
    </>
  )
}
