import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import type { CartoCategories, ReferentielSummary } from '../apiClient'
import { type Schema, requiredOf } from '../propertyGrid/controls'
import { PropertyInspector, withEntry } from '../propertyGrid/PropertyInspector'
import type { PropertySettings } from '../propertyGrid/valueKinds'
import type { DisplaySource } from '../propertyGrid/DisplaySettingsDialog'
import type { ConditionTargets } from '../propertyGrid/ConditionField'
import { applySettings, settingsOf } from '../cartographie/propertySettings'
import type { RefModel } from './modelRules'
import { ConstraintSetting } from './ConstraintSetting'
import { fieldPath } from './constraints'

// L'Inspecteur de l'onglet Modèle d'un référentiel (ticket 2795a926) : le panneau commun
// à tous les schémas, pour le champ choisi dans l'éditeur visuel. Seuls les réglages qui
// s'appliquent aux référentiels y paraissent (libellé, valeur par défaut, plusieurs
// lignes, contrôle déduit, mots-clés du YAML) ; la catégorie et « Masquer dans les
// fiches », propres aux types de la cartographie, n'y sont pas. Un réglage s'applique au
// modèle en mémoire ; il s'enregistre avec le modèle (bouton existant). Le contrôle d'une
// propriété entière (jauge à traits, ticket 2cdb871a) va dans le fichier d'extension du
// modèle, enregistré avec lui.

const NO_CATEGORIES: CartoCategories = { categories: [], properties: {} }

export function ModelInspector({
  model,
  saved,
  name,
  readOnly,
  onApply,
  onInvalid,
  settings,
  savedSettings,
  onSettings,
  display,
  conditionTargets,
  path = null,
  referentiels,
}: {
  model: RefModel
  /** Le modèle enregistré : un réglage qui en diffère porte le trait « modifié ». */
  saved: RefModel
  /** Le champ choisi dans l'éditeur visuel ; null : aucun. */
  name: string | null
  readOnly: boolean
  onApply: (next: RefModel) => void
  onInvalid: (invalid: boolean) => void
  /** Les réglages par propriété du fichier d'extension, en mémoire et enregistrés. */
  settings?: Record<string, PropertySettings>
  savedSettings?: Record<string, PropertySettings>
  /** Absent : le contrôle reste déduit (affiché seulement). */
  onSettings?: (next: Record<string, PropertySettings>) => void
  /** De quoi personnaliser l'affichage par valeur (ticket 1341837e). */
  display?: DisplaySource
  /** Les valeurs sur lesquelles tester une condition d'affichage (ticket 10b654fa). */
  conditionTargets?: ConditionTargets
  /** Le champ choisi à toute profondeur (noms de ses cartes, ticket f3363062). */
  path?: string[] | null
  /** Les référentiels de l'espace que la contrainte peut viser ; absent : pas de réglage. */
  referentiels?: ReferentielSummary[]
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
  // Ticket f3363062 : le champ désigné, à toute profondeur (Subscriptions › Plan) ; seulement
  // s'il est dans la propriété de premier niveau choisie, sinon c'est elle.
  const parts = (path && path[0] === name ? fieldPath(model, path) : null) ?? [name]
  const constraint = referentiels ? (
    <ConstraintSetting
      key={`constraint:${parts.join('\u0000')}`}
      model={model}
      saved={saved}
      parts={parts}
      referentiels={referentiels}
      readOnly={readOnly}
      onApply={onApply}
    />
  ) : null
  return (
    <>
      {constraint}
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
        extension={settings?.[name]}
        savedExtension={savedSettings?.[name]}
        onExtension={onSettings ? (entry) => onSettings(withEntry(settings ?? {}, name, entry)) : undefined}
        display={display}
        templateFields={Object.keys(props)}
        conditionTargets={conditionTargets}
        schemaSettings={settings}
      />
    </>
  )
}
