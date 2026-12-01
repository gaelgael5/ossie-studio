import { useTranslation } from 'react-i18next'
import type { CartoTagColorScale } from '../apiClient'
import { TAG_NEUTRAL, TAG_PALETTE, tagColor } from './tagPalette'

// La légende des couleurs selon une propriété (carte de capacités, ticket 91a0bb9c ;
// treemap, ticket 9c0553e1) : par ligne, une pastille par valeur présente (dans l'ordre
// de la propriété), « Autres valeurs (N) » au-delà de la palette, qui partagent la
// couleur neutre, et « Non renseigné » s'il manque des valeurs.

export interface LegendLine {
  key: string
  /** Ce qui est coloré, selon quoi (« Supporte · Criticité », « Criticité »). */
  label: string
  scale: CartoTagColorScale
  /** Les valeurs portées par les éléments colorés ; null : sans valeur. */
  values: (string | null | undefined)[]
}

export function ColorLegend({ lines }: { lines: LegendLine[] }) {
  const { t } = useTranslation()
  if (lines.length === 0) return null
  const swatch = (background: string) => <span className="carto-cap-swatch" style={{ background }} aria-hidden="true" />
  return (
    <div className="stack carto-cap-legend" role="group" aria-label={t('cartoCapLegend')}>
      {lines.map(({ key, label, scale, values }) => {
        const present = new Set(values.filter((v): v is string => Boolean(v)))
        const missing = values.some((v) => !v)
        const colored = scale.valeurs.slice(0, TAG_PALETTE.length).filter((v) => present.has(v))
        const others = [...present].filter((v) => !colored.includes(v)).length
        return (
          <div key={key} className="row carto-cap-legend-line">
            <span className="muted small">{label}</span>
            <ul className="row carto-cap-legend-values">
              {colored.map((value) => (
                <li key={value} className="row">
                  {swatch(tagColor(scale.valeurs, value).background)}
                  {value}
                </li>
              ))}
              {others > 0 ? (
                <li className="row">
                  {swatch(TAG_NEUTRAL.background)}
                  {t('cartoCapLegendOthers', { count: others })}
                </li>
              ) : null}
              {missing ? (
                <li className="row">
                  {swatch(TAG_NEUTRAL.background)}
                  {t('cartoCapNoValue')}
                </li>
              ) : null}
            </ul>
          </div>
        )
      })}
    </div>
  )
}
