import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { RefModel } from './modelRules'
import { type Value, keyLabel } from './valueRules'
import { IconButton } from '../components/IconButton'
import { PropertySheet } from '../propertyGrid/PropertySheet'
import type { PropertySettings } from '../propertyGrid/valueKinds'
import { propertiesOf, sameValue } from '../propertyGrid/controls'
import { sheetUiSchema } from '../propertyGrid/uischema'
import type { ConditionState } from '../apiClient'
import { type Visibility, useConditions } from '../propertyGrid/conditions'

/** Problèmes de la valeur ouverte : chemin du champ → codes (« » : la valeur entière). */
export type FieldProblems = Map<string, string[]>

// Panneau de valeur d'un référentiel (epic « Property grid », ticket 68a5bd56). Gael :
// « Pour l'édition dans les référentiels je préfère la version édition en place. »
// Même présentation que la fiche d'un objet de cartographie (socle `propertyGrid`) :
// lecture d'abord, un clic ouvre le champ, contrôles déduits du modèle, trait sur une
// valeur modifiée, erreur sous le champ, compteur « n modifications · n erreurs ».
// Écarts propres aux Référentiels : pas de sections (ordre du modèle) ; les propriétés
// de la clé (`x-key`) marquées d'un astérisque, en lecture seule une fois la valeur
// créée ; objets imbriqués et tableaux d'objets repliés avec leur nombre d'éléments.
// La saisie, la validation par le modèle, la clé unique et l'enregistrement restent
// ceux de l'onglet Valeurs.

function useMessages(problems: FieldProblems, referentielTitle?: (field: string) => string | undefined): Map<string, string[]> {
  const { t } = useTranslation()
  return useMemo(
    () =>
      new Map(
        [...problems]
          .filter(([field]) => field !== '')
          .map(([field, codes]) => [
            field,
            // Ticket f3363062 : le refus d'une valeur absente nomme le référentiel visé.
            codes.map((code) =>
              t(`refValueError_${code}`, { defaultValue: t('refValueError_other'), referentiel: referentielTitle?.(field) ?? '' }),
            ),
          ]),
      ),
    [problems, t, referentielTitle],
  )
}

/** Le nombre de propriétés de premier niveau qui diffèrent de la valeur de départ. */
function changesOf(draft: Value, saved: Value): number {
  return [...new Set([...Object.keys(draft), ...Object.keys(saved)])].filter((k) => !sameValue(draft[k], saved[k])).length
}

export function ValuePanel({
  model,
  draft,
  saved = {},
  isNew,
  readOnly,
  problems,
  onChange,
  onApply,
  onCancel,
  onDelete,
  settings,
  conditions,
  onVisibility,
  warnings,
  referentielTitle,
}: {
  model: RefModel
  draft: Value
  /** La valeur à l'ouverture du panneau : une propriété qui en diffère porte le trait « modifiée ». */
  saved?: Value
  isNew: boolean
  readOnly: boolean
  problems: FieldProblems
  onChange: (next: Value) => void
  onApply: () => void
  onCancel: () => void
  onDelete: () => void
  /** Les réglages d'affichage par propriété (fichier d'extension du modèle, ticket 675c2a5a). */
  settings?: Record<string, PropertySettings>
  /** Les propriétés cachées par leur condition d'affichage pour la valeur ouverte
   *  (ticket b808461a) ; absent (nouvelle valeur) : évaluées dès l'ouverture. */
  conditions?: ConditionState | null
  /** La visibilité courante, que la liste reprend quand la valeur est appliquée. */
  onVisibility?: (visibility: Visibility) => void
  /** Les valeurs absentes de leur référentiel visé mais déjà là (ticket f3363062) : signalées. */
  warnings?: string[]
  /** Le titre du référentiel qui contraint le champ d'un problème (ticket f3363062). */
  referentielTitle?: (field: string) => string | undefined
}) {
  const { t } = useTranslation()
  const [sheetErrors, setSheetErrors] = useState<Set<string>>(new Set())
  // Conditions d'affichage (ticket b808461a) : réévaluées en direct pendant la saisie.
  const visibility = useConditions(settings, draft, conditions)
  const visibilityKey = JSON.stringify(visibility)
  useEffect(() => {
    onVisibility?.(JSON.parse(visibilityKey) as Visibility)
  }, [visibilityKey, onVisibility])
  const key = Array.isArray(model['x-key']) ? (model['x-key'] as string[]) : []
  const schema = model as Record<string, unknown>
  const uischema = useMemo(
    () => sheetUiSchema([{ label: null, names: propertiesOf(schema).map(([name]) => name) }]),
    [schema],
  )
  const messages = useMessages(problems, referentielTitle)
  const title = isNew ? t('refPanelNew') : t('refPanelTitle', { key: keyLabel(draft, key) })
  const whole = problems.get('')
  const changed = changesOf(draft, saved)
  const errors = new Set([...sheetErrors, ...messages.keys()]).size
  return (
    <aside role="dialog" aria-label={title} className="panel ref-panel stack">
      <div className="row dialog-head">
        <h3>{title}</h3>
        {changed > 0 || errors > 0 ? (
          <span className={`pg-counter push-right${errors > 0 ? ' pg-counter-errors' : ''}`}>
            {[changed > 0 ? t('pgChanges', { count: changed }) : '', errors > 0 ? t('pgErrors', { count: errors }) : '']
              .filter(Boolean)
              .join(' · ')}
          </span>
        ) : null}
        <IconButton icon="close" label={t('close')} onClick={onCancel} />
      </div>
      {whole ? (
        <p className="empty-note text-danger" role="alert">
          {whole.map((code) => t(`refValueError_${code}`, { defaultValue: t('refValueError_other') })).join(' · ')}
        </p>
      ) : null}
      {warnings && warnings.length > 0 ? (
        <ul className="empty-note plain-list ref-panel-flagged" role="status" aria-label={t('refRowFlagged')}>
          {warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      ) : null}
      <PropertySheet
        schema={schema}
        uischema={uischema}
        data={draft}
        saved={saved}
        readOnly={readOnly}
        problems={messages}
        // Les champs de la clé ne bougent plus une fois la valeur créée.
        locked={isNew ? [] : key}
        starred={key}
        label={title}
        onChange={onChange}
        onErrors={setSheetErrors}
        settings={settings}
        visibility={visibility}
      />
      {!readOnly ? (
        <div className="row modal-foot">
          <button type="button" className="btn btn-danger" onClick={onDelete}>
            {t('refPanelDelete')}
          </button>
          <button type="button" className="btn" onClick={onCancel}>
            {t('refPanelCancel')}
          </button>
          <button type="button" className="btn btn-primary" onClick={onApply}>
            {t('refPanelApply')}
          </button>
        </div>
      ) : null}
    </aside>
  )
}
