import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import { PropertySheet } from '../propertyGrid/PropertySheet'
import { sheetUiSchema } from '../propertyGrid/uischema'
import type { Schema } from '../propertyGrid/controls'
import type { PropertySettings } from '../propertyGrid/valueKinds'

// Le bloc « Propriétés » de la fiche d'une définition (ticket 9e8b6b9c) : les valeurs des
// propriétés ajoutées par le modèle des définitions (page Réglages), avec la grille de
// propriétés de la fiche d'un objet de la cartographie. Sans propriété au modèle, rien ne
// s'affiche : la fiche reste celle d'avant le ticket.
//
// En édition, le bloc est un champ du formulaire, juste avant le domaine, et la grille prend
// la variante « formulaire » (chaque valeur dans un cadre de champ) : en variante en ligne,
// une valeur vide ne montrait qu'un tiret et semblait en lecture seule (Gael, 15/12/2026).

/** La requête du modèle des définitions, que relisent la section des Réglages et la fiche. */
export const DEFINITION_MODEL_QUERY = 'definition-model'

/** Le modèle des définitions de la vue. */
export function useDefinitionModel(spaceId: string, branchId: string) {
  return useQuery({
    queryKey: [DEFINITION_MODEL_QUERY, spaceId, branchId],
    queryFn: () => api.getDefinitionModel(spaceId, branchId),
  })
}

export function DefinitionAddedProperties({
  spaceId,
  branchId,
  values,
  saved,
  onChange,
  embedded = false,
}: {
  spaceId: string
  branchId: string
  values: Record<string, unknown>
  /** Les valeurs enregistrées : une ligne qui en diffère porte le trait « modifiée ». */
  saved: Record<string, unknown>
  /** Absent : en lecture. */
  onChange?: (next: Record<string, unknown>) => void
  /** Dans le formulaire de la fiche (en édition) : un champ, pas un panneau. */
  embedded?: boolean
}) {
  const { t } = useTranslation()
  const model = useDefinitionModel(spaceId, branchId)
  const document = model.data?.document
  const names = useMemo(() => Object.keys((document?.properties as Record<string, unknown> | undefined) ?? {}), [document])
  const uischema = useMemo(() => sheetUiSchema([{ label: null, names }]), [names])
  if (!document || names.length === 0) return null
  const schema = { type: 'object', properties: document.properties, required: document.required ?? [] } as Schema
  const sheet = (
    <PropertySheet
      schema={schema}
      uischema={uischema}
      data={values}
      saved={saved}
      readOnly={!onChange}
      label={t('definitionAddedProperties')}
      onChange={onChange ?? (() => undefined)}
      settings={(model.data?.proprietes ?? {}) as Record<string, PropertySettings>}
      variant={embedded ? 'form' : 'inline'}
    />
  )
  if (embedded) {
    return (
      <section className="field" aria-label={t('definitionAddedProperties')}>
        <span className="field-label">{t('definitionAddedProperties')}</span>
        <div className="pg-form-card">{sheet}</div>
      </section>
    )
  }
  return (
    <section className="panel carto-section" aria-label={t('definitionAddedProperties')}>
      <h2 className="carto-detail-title">{t('definitionAddedProperties')}</h2>
      {!onChange && Object.keys(values).length === 0 ? (
        <p className="muted">{t('definitionAddedPropertiesEmpty')}</p>
      ) : (
        sheet
      )}
    </section>
  )
}
