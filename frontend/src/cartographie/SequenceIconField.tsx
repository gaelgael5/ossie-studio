import { useId } from 'react'
import { useTranslation } from 'react-i18next'
import type { SequenceIcon } from '../apiClient'
import { SequenceIconPreview } from './sequenceIcons'

// « Icône dans les séquences » de la fiche d'un type (feature 2299a04a). L'association est la
// clé `x-sequence-icon` du schéma du type (enabler 45ff9e2d, Gael le 18/12/2026 : « Sur le
// type, ok ») : elle s'enregistre avec le type, comme « Associable aux sources ». Un choix
// parmi des aperçus, d'où des boutons radio plutôt qu'une liste déroulante, qui ne montre
// pas de SVG. « Aucune » retire la clé.
// Le même choix sert à l'icône d'un participant dans le panneau d'une séquence (feature
// 23c300db) : `SequenceIconChoices`.

/** Ce qu'il faut d'une icône pour la proposer : son nom et son dessin. */
export type IconChoice = Pick<SequenceIcon, 'name' | 'svg'>

interface ChoicesProps {
  value: string
  icons: IconChoice[]
  onChange: (name: string) => void
  readOnly?: boolean
  label: string
  /** Aperçus réduits (le panneau d'une séquence). */
  compact?: boolean
}

/** Les icônes du catalogue avec leur aperçu, plus « Aucune » ('' : aucune icône). */
export function SequenceIconChoices({ value, icons, onChange, readOnly = false, label, compact = false }: ChoicesProps) {
  const { t } = useTranslation()
  // Un groupe de boutons radio par instance : deux choix dans la même page ne se mêlent pas.
  const name = useId()
  return (
    <div className={`sequence-icon-choices${compact ? ' sequence-icon-choices-compact' : ''}`} role="radiogroup" aria-label={label}>
      <label className={`sequence-icon-choice${value === '' ? ' active' : ''}`}>
        <input type="radio" name={name} value="" checked={value === ''} disabled={readOnly} onChange={() => onChange('')} />
        <span className={`sequence-icon-preview${compact ? '' : ' sequence-icon-preview-lg'}`} aria-hidden="true" />
        <span>{t('cartoSequenceIconNone')}</span>
      </label>
      {icons.map((icon) => (
        <label key={icon.name} className={`sequence-icon-choice${value === icon.name ? ' active' : ''}`}>
          <input
            type="radio"
            name={name}
            value={icon.name}
            checked={value === icon.name}
            disabled={readOnly}
            onChange={() => onChange(icon.name)}
          />
          <SequenceIconPreview svg={icon.svg} large={!compact} />
          <span className="mono small">{icon.name}</span>
        </label>
      ))}
    </div>
  )
}

interface Props {
  value: string
  icons: SequenceIcon[]
  onChange: (name: string) => void
  readOnly?: boolean
}

export function SequenceIconField({ value, icons, onChange, readOnly = false }: Props) {
  const { t } = useTranslation()
  // Une icône écrite qui n'est plus au catalogue (retirée de l'espace) reste visible, pour
  // qu'on voie ce que le type porte et qu'on puisse choisir autre chose.
  const missing = value !== '' && !icons.some((icon) => icon.name === value)
  return (
    <section className="panel stack" aria-label={t('cartoSequenceIcon')}>
      <h2 className="carto-detail-title">{t('cartoSequenceIcon')}</h2>
      <p className="muted small">{t('cartoSequenceIconHint')}</p>
      <SequenceIconChoices value={value} icons={icons} onChange={onChange} readOnly={readOnly} label={t('cartoSequenceIcon')} />
      {missing ? <p className="muted small">{t('cartoSequenceIconMissing', { name: value })}</p> : null}
    </section>
  )
}
