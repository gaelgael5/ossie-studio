import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { IconButton } from '../components/IconButton'
import { PropertySheet } from '../propertyGrid/PropertySheet'
import type { Schema } from '../propertyGrid/controls'
import { sheetUiSchema } from '../propertyGrid/uischema'
import { CultureSelect, cultureName } from '../definitions/DefinitionCultures'

// Les cultures d'un modèle ArchiMate (epic 2c9c3656, ticket cde9907e). Gael, 15/12/2026 :
// « J'ai besoin sur un flux de pouvoir ajouter un label sur une culture spécifique […] sur
// les propriétés du diagramme on peut changer la culture affichée. Ça permet d'afficher le
// même diagramme dans une autre langue. »
//
// Le composant `urban-archimate` (0.13.0) porte tout : les cultures, la culture affichée et
// les libellés vivent dans son modèle, il les dessine (marque « non traduit » comprise), les
// rend à `save()` et les exporte. Ossie ne fait ici que la saisie, par son API ; rien ne part
// avant « Enregistrer », comme le reste du dessin. Écarté : tenir les libellés côté Ossie et
// renommer les objets dans le dessin, ce qui ferait prendre une traduction pour un nom.

/** Ce que l'inspecteur reçoit pour la culture affichée et les libellés d'un objet. */
export interface CultureControls {
  /** Les cultures du modèle, dans leur ordre. */
  codes: string[]
  /** La culture affichée ; null : les libellés d'origine. */
  shown: string | null
  /** Les libellés modifiables (droit de modifier le modèle). */
  canEdit: boolean
  setShown: (culture: string | null) => void
  labelsOf: (key: string) => Record<string, string>
  setLabel: (culture: string, key: string, text: string | null) => void
}

/** Les cultures du modèle dans « Propriétés » : celles retenues, chacune retirable, et le
 *  choix d'une culture à ajouter parmi les cultures gérées (`CultureSelect`). */
export function ModelCulturesField({
  value,
  readOnly,
  onChange,
}: {
  value: string[]
  readOnly: boolean
  onChange: (next: string[]) => void
}) {
  const { t, i18n } = useTranslation()
  // La liste revient vide après chaque ajout : le choix suivant part de zéro.
  const [adding, setAdding] = useState('')
  const taken = new Set(value.map((code) => code.toLowerCase()))
  return (
    <div className="field">
      <label className="field-label" htmlFor="carto-model-props-culture">
        {t('cartoModelCultures')}
      </label>
      {value.length === 0 ? <span className="muted small">{t('cartoModelCulturesNone')}</span> : null}
      <span className="pg-chips">
        {value.map((code) => (
          <span key={code} className="pg-tag pg-chip">
            {cultureName(code, i18n.language)}
            {readOnly ? null : (
              <IconButton
                icon="remove"
                plain
                label={t('cartoModelCultureRemove', { name: cultureName(code, i18n.language) })}
                onClick={() => onChange(value.filter((c) => c !== code))}
              />
            )}
          </span>
        ))}
      </span>
      {readOnly ? null : (
        <CultureSelect
          id="carto-model-props-culture"
          value={adding}
          taken={taken}
          empty={t('cartoModelCultureAdd')}
          onChange={(code) => {
            if (code) onChange([...value, code])
            setAdding('')
          }}
        />
      )}
    </div>
  )
}

/** Les cultures retirées qui portent des libellés, et leur nombre (`countLabels`). */
export function removedLabels(
  before: string[],
  after: string[],
  count: (culture: string) => number,
): { cultures: string[]; count: number } {
  const removed = before.filter((code) => !after.includes(code))
  const counted = removed.map((code) => [code, count(code)] as const).filter(([, n]) => n > 0)
  return { cultures: counted.map(([code]) => code), count: counted.reduce((n, [, c]) => n + c, 0) }
}

// « Origine » dans le choix de la culture affichée : une valeur qui ne peut pas être un code
// de culture. Une énumération ne peut pas porter la chaîne vide : la grille la lit comme
// « aucune valeur » et retirerait le choix.
const ORIGIN = '@origin'

/** La culture affichée, dans les propriétés du diagramme (rien de sélectionné). Toujours
 *  modifiable : le composant la permet en lecture seule, où elle ne change que l'affichage. */
export function ShownCultureSheet({ controls }: { controls: CultureControls }) {
  const { t, i18n } = useTranslation()
  if (controls.codes.length === 0) return null
  const names = Object.fromEntries(controls.codes.map((code) => [code, cultureName(code, i18n.language)]))
  const schema: Schema = {
    type: 'object',
    properties: {
      shown: { type: 'string', enum: [ORIGIN, ...controls.codes], 'x-labels': { ...names, [ORIGIN]: t('cartoCultureOrigin') } },
    },
  }
  const data = { shown: controls.shown ?? ORIGIN }
  return (
    <PropertySheet
      schema={schema}
      uischema={sheetUiSchema([{ label: t('cartoCulturesSection'), names: ['shown'] }], () => t('cartoShownCulture'))}
      data={data}
      saved={data}
      readOnly={false}
      variant="inspector"
      foldable
      label={t('cartoCulturesSection')}
      onChange={(next) => controls.setShown(typeof next.shown === 'string' && next.shown !== ORIGIN ? next.shown : null)}
    />
  )
}

/** Les libellés d'un élément ou d'une relation, une ligne par culture du modèle. */
export function ObjectCultureLabels({ objectKey, controls }: { objectKey: string; controls: CultureControls }) {
  const { t, i18n } = useTranslation()
  const current = controls.labelsOf(objectKey)
  // La saisie reste ici : le composant rogne le libellé (`setLabel`), et le relire à chaque
  // frappe effaçait aussitôt l'espace tapé en fin de texte (Gael, 15/12/2026 : « impossible
  // de saisir un espace »). L'écran est remonté pour chaque objet (`key`), la saisie repart
  // alors des libellés du composant.
  const [typed, setTyped] = useState<Record<string, string>>(current)
  if (controls.codes.length === 0) return null
  const schema: Schema = {
    type: 'object',
    properties: Object.fromEntries(controls.codes.map((code) => [code, { type: 'string' }])),
  }
  return (
    <PropertySheet
      schema={schema}
      uischema={sheetUiSchema([{ label: t('cartoCultureLabels'), names: controls.codes }], (code) => cultureName(code, i18n.language))}
      data={typed}
      saved={current}
      readOnly={!controls.canEdit}
      variant="inspector"
      foldable
      label={t('cartoCultureLabelsOf', { name: objectKey })}
      onChange={(next) => {
        const texts = Object.fromEntries(
          controls.codes.map((code) => [code, typeof next[code] === 'string' ? (next[code] as string) : '']),
        )
        setTyped(texts)
        // Seules les cultures dont le texte rogné change : chaque `setLabel` est une
        // modification du modèle pour le composant.
        for (const code of controls.codes) {
          const text = texts[code].trim()
          if (text !== (current[code] ?? '')) controls.setLabel(code, objectKey, text || null)
        }
      }}
    />
  )
}
