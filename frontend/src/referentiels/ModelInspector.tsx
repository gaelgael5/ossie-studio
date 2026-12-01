import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import type { CartoCategories } from '../apiClient'
import { type Schema, requiredOf } from '../propertyGrid/controls'
import { PropertyInspector } from '../propertyGrid/PropertyInspector'
import { applySettings, settingsOf } from '../cartographie/propertySettings'
import type { RefModel } from './modelRules'

// L'Inspecteur de l'onglet Modèle d'un référentiel (ticket 2795a926) : le panneau commun
// à tous les schémas, pour le champ choisi dans l'éditeur visuel. Seuls les réglages qui
// s'appliquent aux référentiels y paraissent (libellé, valeur par défaut, plusieurs
// lignes, contrôle déduit, mots-clés du YAML) ; la catégorie et « Masquer dans les
// fiches », propres aux types de la cartographie, n'y sont pas. Un réglage s'applique au
// modèle en mémoire ; il s'enregistre avec le modèle (bouton existant).

const NO_CATEGORIES: CartoCategories = { categories: [], properties: {} }

export function ModelInspector({
  model,
  saved,
  name,
  readOnly,
  onApply,
  onInvalid,
}: {
  model: RefModel
  /** Le modèle enregistré : un réglage qui en diffère porte le trait « modifié ». */
  saved: RefModel
  /** Le champ choisi dans l'éditeur visuel ; null : aucun. */
  name: string | null
  readOnly: boolean
  onApply: (next: RefModel) => void
  onInvalid: (invalid: boolean) => void
}) {
  const { t } = useTranslation()
  const props = (model.properties ?? {}) as Record<string, Schema>
  const schema = name !== null ? props[name] : undefined
  const savedSchema = name !== null ? ((saved.properties ?? {}) as Record<string, Schema>)[name] : undefined
  const current = useMemo(
    () => (name !== null && schema ? settingsOf(name, schema, requiredOf(model).includes(name), undefined) : {}),
    [name, schema, model],
  )
  const before = useMemo(
    () => (name !== null && savedSchema ? settingsOf(name, savedSchema, requiredOf(saved).includes(name), undefined) : {}),
    [name, savedSchema, saved],
  )
  if (name === null || !schema || typeof schema !== 'object') return <p className="empty-note">{t('pgInspPick')}</p>
  return (
    <PropertyInspector
      key={name}
      kind="referentiel"
      name={name}
      schema={schema}
      current={current}
      before={before}
      readOnly={readOnly}
      onApply={(value) => onApply(applySettings(model, NO_CATEGORIES, name, value).model)}
      onInvalid={onInvalid}
    />
  )
}
