import { useCallback, useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import type { PropertySettings } from '../propertyGrid/valueKinds'
import { type DisplayIcon, DisplayIcons } from '../propertyGrid/display'
import type { FieldProblems } from '../referentiels/ValuePanel'
import { PropertySheet } from '../propertyGrid/PropertySheet'
import type { SheetVariant } from '../propertyGrid/PropertySheet'
import { type Categories, sectionsOf, sheetUiSchema } from '../propertyGrid/uischema'
import type { ConditionState } from '../apiClient'
import { useConditions } from '../propertyGrid/conditions'
import type { Schema } from '../propertyGrid/controls'
import { type HistorySource, PropertyHistoryButton } from './ValueHistory'
import { PropertyDefinitionLink, definitionOf } from '../definitions/PropertyDefinition'
import { RemarkDot } from '../remarks/RemarkDot'

// Les propriétés d'un objet de cartographie tirées du schéma de son type (ticket
// 6f71bcba) : les obligatoires, les attributs ArchiMate et les renseignées sont
// affichés, les facultatives
// vides repliées dans une zone « n propriétés non renseignées », d'où « + Renseigner
// une propriété » en ouvre une. Repris par la fenêtre « Nouvelle relation » (b58a0a13).
//
// Epic « Property grid » (ticket 83c2cf15) : les propriétés affichées forment une fiche
// en lecture d'abord (`PropertySheet`, JSON Forms), rangée en sections par catégorie
// du type ; un clic sur une valeur ouvre son champ.

export type Props = Record<string, unknown>

export function isEmpty(value: unknown): boolean {
  return value === undefined || value === null || value === '' || (Array.isArray(value) && value.length === 0)
}

export function propertyNames(schema: Props | null | undefined): string[] {
  return Object.keys((schema?.properties ?? {}) as Props)
}

export function requiredOf(schema: Props | null | undefined): string[] {
  return Array.isArray(schema?.required) ? (schema.required as string[]) : []
}

/** Les propriétés obligatoires encore vides. */
export function missingRequired(schema: Props | null | undefined, values: Props): string[] {
  return requiredOf(schema).filter((p) => isEmpty(values[p]))
}

export function FoldedProperties({
  schema,
  values,
  saved = {},
  opened,
  readOnly,
  problems,
  onChange,
  onOpen,
  categories,
  locked,
  marks,
  variant,
  label,
  onErrors,
  settings,
  icons,
  base,
  conditions,
  history,
  remarkPath,
}: {
  schema: Props
  values: Props
  /** Les valeurs enregistrées : une propriété renseignée reste affichée si on la vide. */
  saved?: Props
  opened: string[]
  readOnly: boolean
  problems: FieldProblems
  onChange: (next: Props) => void
  onOpen: (property: string) => void
  /** Les catégories du type : une section par catégorie (aucune : pas de section). */
  categories?: Categories | null
  locked?: string[]
  marks?: Map<string, string>
  variant?: SheetVariant
  label?: string
  /** Les propriétés en erreur selon le schéma du type. */
  onErrors?: (paths: Set<string>) => void
  /** Les réglages d'affichage des propriétés du type (contrôle, ticket 3d47f578). */
  settings?: Record<string, PropertySettings>
  /** Les icônes qu'emploient ses affichages par valeur (ticket 1341837e). */
  icons?: Record<string, DisplayIcon>
  /** La clé, le nom et la documentation de l'objet, pour un gabarit de lien (04b3b489). */
  base?: Record<string, unknown>
  /** Les propriétés cachées par leur condition d'affichage, transmises avec l'objet
   *  (ticket b808461a) ; absent (création) : évaluées dès l'ouverture. */
  conditions?: ConditionState | null
  /** L'objet enregistré dont chaque ligne montre l'historique (horloge, ticket
   *  81d9e8be) ; absent (création) : pas d'horloge. */
  history?: HistorySource
  /** Où ces propriétés sont rangées dans le fichier de l'objet (`proprietes`) : les
   *  propriétés commentées portent la pastille de leurs remarques (epic « Remarques »,
   *  ticket 2) ; absent : aucune pastille. */
  remarkPath?: string
}) {
  const { t } = useTranslation()
  // Conditions d'affichage (ticket b808461a) : réévaluées en direct pendant la saisie ;
  // une propriété cachée ne se montre ni dans la fiche, ni parmi les non renseignées.
  const visibility = useConditions(settings, { ...(base ?? {}), ...values }, conditions)
  const all = propertyNames(schema).filter((p) => !visibility.hidden.includes(p))
  const required = requiredOf(schema)
  // Les attributs propres au type ArchiMate (sens d'un accès…) ne se replient pas.
  const archimate = (p: string) => Boolean(((schema.properties ?? {}) as Record<string, Props>)[p]?.['x-archimate'])
  const visible = all.filter(
    (p) => required.includes(p) || archimate(p) || !isEmpty(saved[p]) || !isEmpty(values[p]) || opened.includes(p),
  )
  const folded = all.filter((p) => !visible.includes(p))
  const visibleKey = visible.join('\u0000')
  const uischema = useMemo(
    () => sheetUiSchema(sectionsOf(schema, categories, visibleKey.split('\u0000'), t('pgNoCategory'), t('pgArchimate'))),
    [schema, categories, visibleKey, t],
  )
  // L'horloge d'une ligne : l'historique de la propriété (ticket 81d9e8be).
  const [historySpace, historyBranch, historyRef] = [history?.spaceId, history?.branchId, history?.ref]
  const rowAction = useCallback(
    (name: string, label: string) =>
      historySpace && historyBranch && historyRef ? (
        <PropertyHistoryButton
          source={{ spaceId: historySpace, branchId: historyBranch, ref: historyRef }}
          name={name}
          label={label}
          schema={((schema.properties ?? {}) as Record<string, Schema>)[name]}
          settings={settings?.[name]}
        />
      ) : null,
    [historySpace, historyBranch, historyRef, schema, settings],
  )
  // Le renvoi d'une propriété à une définition du glossaire (ticket 0a62d480) : un petit
  // lien à côté du libellé (rien sans `definitions:read`, ni pour une définition absente).
  const referring = Object.values(settings ?? {}).some((entry) => definitionOf(entry) !== '')
  const nameAddon = useCallback(
    (name: string) => {
      const key = definitionOf(settings?.[name])
      return key ? <PropertyDefinitionLink definitionKey={key} /> : null
    },
    [settings],
  )
  // Les problèmes de l'écran (codes) deviennent les messages affichés sous les champs.
  const messages = useMemo(
    () =>
      new Map(
        [...problems].map(([field, codes]) => [
          field,
          codes.map((code) => t(`refValueError_${code}`, { defaultValue: t('refValueError_other') })),
        ]),
      ),
    [problems, t],
  )
  return (
    <>
      {visible.length > 0 ? (
        <DisplayIcons icons={icons}>
        <PropertySheet
          schema={schema}
          uischema={uischema}
          data={values}
          saved={saved}
          readOnly={readOnly}
          problems={messages}
          locked={locked}
          marks={marks}
          variant={variant}
          label={label ?? t('cartoProperties')}
          onChange={onChange}
          onErrors={onErrors}
          settings={settings}
          base={base}
          visibility={visibility}
          rowAction={history ? rowAction : undefined}
          nameAddon={referring ? nameAddon : undefined}
          remarkPath={remarkPath}
        />
        </DisplayIcons>
      ) : null}
      {folded.length > 0 ? (
        <div className="carto-folded">
          <span className="muted">{t('cartoFolded', { count: folded.length })}</span>
          {folded.map((p) => (
            <span key={p} className="pill">
              {p}
              {remarkPath !== undefined ? <RemarkDot path={remarkPath ? `${remarkPath}.${p}` : p} label={p} subtree /> : null}
            </span>
          ))}
          {!readOnly ? (
            <select
              className="select carto-fill"
              aria-label={t('cartoFill')}
              value=""
              onChange={(e) => e.target.value && onOpen(e.target.value)}
            >
              <option value="">{t('cartoFill')}</option>
              {folded.map((p) => (
                <option key={p} value={p}>
                  {p}
                </option>
              ))}
            </select>
          ) : null}
        </div>
      ) : null}
    </>
  )
}
