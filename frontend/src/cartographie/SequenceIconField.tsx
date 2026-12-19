import { useTranslation } from 'react-i18next'
import type { SequenceIcon } from '../apiClient'
import { SequenceIconPreview } from './sequenceIcons'

// « Icône dans les séquences » de la fiche d'un type (feature 2299a04a). L'association est la
// clé `x-sequence-icon` du schéma du type (enabler 45ff9e2d, Gael le 18/12/2026 : « Sur le
// type, ok ») : elle s'enregistre avec le type, comme « Associable aux sources ». Un choix
// parmi des aperçus, d'où des boutons radio plutôt qu'une liste déroulante, qui ne montre
// pas de SVG. « Aucune » retire la clé.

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
      <div className="sequence-icon-choices" role="radiogroup" aria-label={t('cartoSequenceIcon')}>
        <label className={`sequence-icon-choice${value === '' ? ' active' : ''}`}>
          <input type="radio" name="carto-type-sequence-icon" value="" checked={value === ''} disabled={readOnly} onChange={() => onChange('')} />
          <span className="sequence-icon-preview sequence-icon-preview-lg" aria-hidden="true" />
          <span>{t('cartoSequenceIconNone')}</span>
        </label>
        {icons.map((icon) => (
          <label key={icon.name} className={`sequence-icon-choice${value === icon.name ? ' active' : ''}`}>
            <input
              type="radio"
              name="carto-type-sequence-icon"
              value={icon.name}
              checked={value === icon.name}
              disabled={readOnly}
              onChange={() => onChange(icon.name)}
            />
            <SequenceIconPreview svg={icon.svg} large />
            <span className="mono small">{icon.name}</span>
          </label>
        ))}
      </div>
      {missing ? <p className="muted small">{t('cartoSequenceIconMissing', { name: value })}</p> : null}
    </section>
  )
}
