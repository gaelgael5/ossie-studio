import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { CartoDmnTool } from '../apiClient'
import { ErrorList } from '../components/ErrorList'
import { PropertySheet } from '../propertyGrid/PropertySheet'
import type { Schema } from '../propertyGrid/controls'
import { sheetUiSchema } from '../propertyGrid/uischema'
import type { RefObject } from 'react'
import { DiagramTagsSection } from './DiagramTagsSection'
import { changed, choice, text, useWriter } from './decisionWriter'
import type { GridCommit, Values } from './decisionWriter'
import type { DmnElement, DmnElementProperties, DmnModelProperties, DmnSelectedElement } from './urbanDmn'

// La grille de propriétés d'une décision (ticket dd4e4967 ; Gael le 30/11 : « c'est Ossie qui
// gère la property grid »). L'éditeur urban-dmn (1.0.0) n'a plus de panneau à lui : sans
// cette grille, description, type de donnée, question et réponses admises ne se modifient
// nulle part. Tout passe par l'API de propriétés du composant — jamais par le XML, que
// l'hôte n'analyse pas : le composant est la seule source du modèle ouvert.
// - sans sélection : les propriétés du modèle (langage d'expression choisi par libellé) ;
// - un élément : les champs de sa nature, dans l'ordre de `champs` ; la référence à un objet
//   de la cartographie se choisit dans la liste des objets admis (`rattachables`), plus en
//   texte libre, et se pose par `setElementReference` ;
// - plusieurs : leur nombre, sans édition groupée.
// La grille relit le composant à chaque `revision` (chaque `urban-dmn-change`, Ctrl+Z
// compris) : elle ne garde aucune copie du modèle qui pourrait diverger.

/** Le paramètre `element` de `rattachables` par nature DMN : le composant dit `bkm`. */
const ATTACH_ELEMENT: Record<string, string> = {
  inputData: 'inputData',
  knowledgeSource: 'knowledgeSource',
  decision: 'decision',
  businessKnowledgeModel: 'bkm',
}
const REFERENCE = 'reference'
const MODEL_TEXT = ['nom', 'description', 'espaceDeNoms'] as const
const MODEL_FIELDS = ['nom', 'description', 'langageExpression', 'espaceDeNoms'] as const
/** Les champs choisis dans une liste : écrits tout de suite, pas retenus comme du texte. */
const CHOICE_FIELDS = new Set(['typeDonnee', 'langageExpression', REFERENCE])

interface Props {
  element: DmnElement | null
  selection: DmnSelectedElement[]
  /** Change à chaque modification du modèle : la grille relit le composant. */
  revision: number
  readOnly: boolean
  spaceId: string
  branchId: string
  decisionKey: string
  /** Un objet rattaché depuis la grille (même suite qu'au rattachement par le composant :
   *  « modifié », avertissement de relation manquante). */
  onAttached?: (tool: CartoDmnTool) => void
  /** Reçoit l'écriture de la saisie retenue, que la page appelle avant d'enregistrer
   *  (ticket a4ca4e9f). */
  commitRef?: RefObject<GridCommit | null>
  /** Le droit de modifier la décision : poser ou retirer ses tags, même sans éditeur ouvert
   *  en écriture (ticket 7658c23f). */
  canTag?: boolean
}

export function DecisionInspector({ selection, revision, ...props }: Props) {
  const { t } = useTranslation()
  if (selection.length > 1) {
    return (
      <section className="stack pg-inspector-panel" aria-label={t('cartoDmnPropsMulti', { count: selection.length })}>
        <div className="pg-head">
          <h3 className="pg-head-title">{t('cartoDmnPropsMulti', { count: selection.length })}</h3>
        </div>
      </section>
    )
  }
  const selected = selection[0]
  const properties = selected && props.element ? readElement(props.element, selected.elementId) : null
  // Élément disparu (supprimé, annulé) : retour aux propriétés du modèle.
  if (properties) return <ElementGrid key={properties.elementId} properties={properties} revision={revision} {...props} />
  return <ModelGrid revision={revision} {...props} />
}

function readElement(element: DmnElement, elementId: string): DmnElementProperties | null {
  try {
    return element.getElementProperties(elementId)
  } catch {
    return null
  }
}

function ModelGrid({ element, readOnly, commitRef, spaceId, branchId, decisionKey, canTag }: Omit<Props, 'selection'>) {
  const { t } = useTranslation()
  const { error, reset, draft, later, now } = useWriter(commitRef)
  let model: DmnModelProperties | null = null
  let languages: { libelle: string; uri: string }[] = []
  try {
    model = element?.getModelProperties() ?? null
    languages = element?.getPropertyChoices().langagesExpression ?? []
  } catch {
    model = null
  }
  if (!model) return null
  const values: Values = {
    nom: model.nom,
    description: model.description,
    langageExpression: model.langageExpression ?? '',
    espaceDeNoms: model.espaceDeNoms,
    ...draft,
  }
  const properties: Record<string, Schema> = {
    nom: { type: 'string' },
    description: { type: 'string' },
    langageExpression: choice(
      model.langageExpression ?? '',
      languages.map((l) => ({ value: l.uri, label: l.libelle })),
    ),
    espaceDeNoms: { type: 'string' },
  }
  const label = t('cartoDmnPropsModel')
  return (
    <section className="stack pg-inspector-panel" aria-label={label}>
      <div className="pg-head">
        <h3 className="pg-head-title">{model.nom || label}</h3>
        <p className="pg-head-doc">{label}</p>
      </div>
      <ErrorList messages={error ? [error] : []} />
      <PropertySheet
        key={reset}
        schema={{ type: 'object', properties }}
        uischema={sheetUiSchema([{ label: t('cartoDmnPropsModelGroup'), names: [...MODEL_FIELDS] }], (name) => t(`cartoDmnField_${name}`))}
        data={values}
        saved={values}
        readOnly={readOnly}
        variant="inspector"
        label={label}
        onChange={(next) => {
          const typed = changed(MODEL_TEXT, values, next)
          const chosen = changed(['langageExpression'], values, next)
          if (Object.keys(typed).length > 0) later((patch) => element?.setModelProperties(patch), typed)
          if (Object.keys(chosen).length > 0) now(() => element?.setModelProperties(chosen))
        }}
      />
      {/* Ticket 7658c23f : les tags de la décision, avec ses propriétés de modèle (urban-dmn n'a
          pas de fenêtre « Propriétés » : c'est cette grille). Enregistrés tout de suite, par
          leur route ; jamais écrits dans le modèle ouvert. */}
      <DiagramTagsSection spaceId={spaceId} branchId={branchId} diagram={{ kind: 'decisions', key: decisionKey }} readOnly={!canTag} />
    </section>
  )
}

function ElementGrid({
  element,
  properties: props,
  readOnly,
  spaceId,
  branchId,
  decisionKey,
  onAttached,
  commitRef,
}: Omit<Props, 'selection'> & { properties: DmnElementProperties }) {
  const { t } = useTranslation()
  const { error, reset, draft, later, now } = useWriter(commitRef)
  const attachElement = ATTACH_ELEMENT[props.nature]
  // La liste des objets admis pour cette nature, celle de la fenêtre « Rattacher ».
  const choices = useQuery({
    queryKey: ['carto-decision', spaceId, branchId, decisionKey, 'rattachables', attachElement],
    queryFn: () => api.listCartoDecisionAttachable(spaceId, branchId, decisionKey, attachElement!),
    enabled: attachElement !== undefined && !readOnly,
  })
  let types: { id: string; libelle: string; origine: string }[] = []
  try {
    types = element?.getPropertyChoices().typesDeDonnee ?? []
  } catch {
    types = []
  }
  const current = props.reference ? `${props.reference.type ?? ''}/${props.reference.cle}` : ''
  const values: Values = { ...Object.fromEntries(props.champs.map((name) => [name, props[name] ?? ''])), ...draft }
  const schema: Record<string, Schema> = {}
  for (const name of props.champs) {
    schema[name] =
      name === 'typeDonnee'
        ? choice(
            props.typeDonnee ?? '',
            types.map((ty) => ({ value: ty.id, label: ty.libelle, group: t(`cartoDmnTypeOrigin_${ty.origine}`) })),
          )
        : { type: 'string' }
  }
  const tools = choices.data?.objets ?? []
  const titles = new Map((choices.data?.types ?? []).map((ty) => [ty.slug, ty.title]))
  // La référence : une liste des objets admis, jamais du texte libre (Gael le 05/12 : « le
  // référencement à des objets carto est par text et non par liste »). Lecture seule, ou
  // liste vide : la référence est montrée sans choix (message explicite si vide).
  const showReference = attachElement !== undefined && (readOnly || tools.length > 0 || current !== '')
  if (showReference) {
    values[REFERENCE] = current
    schema[REFERENCE] = choice(
      current,
      tools.map((o) => ({ value: o.ref, label: o.nom, group: titles.get(o.type) ?? o.type })),
    )
  }
  const names = showReference ? [...props.champs, REFERENCE] : [...props.champs]
  const kind = t(`cartoDmnNature_${props.nature}`, { defaultValue: props.nature })
  const label = t('cartoDmnPropsOf', { name: props.nom || props.elementId })
  return (
    <section className="stack pg-inspector-panel" aria-label={label}>
      <div className="pg-head">
        <h3 className="pg-head-title">
          {props.nom || kind}
          <span className="pg-head-key">{props.elementId}</span>
        </h3>
        <p className="pg-head-doc">{kind}</p>
      </div>
      <ErrorList messages={error ? [error] : []} />
      <PropertySheet
        key={reset}
        schema={{ type: 'object', properties: schema }}
        uischema={sheetUiSchema([{ label: kind, names }], (name) => t(`cartoDmnField_${name}`))}
        data={values}
        saved={values}
        readOnly={readOnly}
        variant="inspector"
        label={label}
        onChange={(next) => {
          const id = props.elementId
          const typed = changed(props.champs.filter((n) => !CHOICE_FIELDS.has(n)), values, next)
          const picked = changed(props.champs.filter((n) => CHOICE_FIELDS.has(n)), values, next)
          const chosen = showReference && text(next, REFERENCE) !== current ? tools.find((o) => o.ref === text(next, REFERENCE)) : undefined
          if (Object.keys(typed).length > 0) later((patch) => element?.setElementProperties(id, patch), typed)
          if (Object.keys(picked).length > 0) now(() => element?.setElementProperties(id, picked))
          if (chosen && now(() => element?.setElementReference(id, { cle: chosen.cle, type: chosen.type, nom: chosen.nom }))) {
            onAttached?.(chosen)
          }
        }}
      />
      {attachElement !== undefined && !readOnly && choices.isSuccess && tools.length === 0 && current === '' ? (
        <p className="muted small">{t('cartoDmnPropsNoObjects')}</p>
      ) : null}
    </section>
  )
}
