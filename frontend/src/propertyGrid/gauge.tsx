import { type CSSProperties, type KeyboardEvent, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { Schema } from './controls'
import type { PropertySettings } from './valueKinds'

// La jauge à traits (epic « Property grid - Jauge à traits pour les propriétés
// numériques », maquette validée par Gael, planche « Property grid · jauge à traits ») :
// N traits horizontaux gris (N = maximum − minimum + 1), ceux du minimum jusqu'à la valeur
// colorés de la couleur de la valeur, et la valeur sur le maximum à droite (« 3/5 »).
//
// Réglage (ticket 2cdb871a) : l'échelle est le `minimum` / `maximum` du schéma, le
// contrôle et sa coloration vivent dans le fichier d'extension du schéma
// (`proprietes.<propriété>.controle: {type: jauge, coloration: risque|amelioration}`).
// Couleur : position p = (valeur − minimum) / (maximum − minimum) ; « risque » va du
// vert (p = 0) à l'ambre (p = 0,5) au rouge (p = 1), « amélioration » à l'inverse. Les
// couleurs sont des tokens du socle (`--gauge-*`) ; la valeur écrite porte l'information
// pour qui ne distingue pas les couleurs.

export const GAUGE = 'jauge'
export const COLORATIONS = ['risque', 'amelioration'] as const
export type Coloration = (typeof COLORATIONS)[number]
/** Au-delà, les traits deviennent trop fins (même borne que le serveur). */
export const GAUGE_MAX_STEPS = 10

export interface GaugeScale {
  min: number
  max: number
  coloration: Coloration
}

/** Le contrôle réglé dans les réglages d'une propriété (`controle.type`), s'il y en a. */
export function controlTypeOf(settings: PropertySettings | undefined): string | undefined {
  const control = settings?.controle
  if (typeof control === 'string') return control
  if (control && typeof control === 'object' && typeof (control as Record<string, unknown>).type === 'string') {
    return (control as Record<string, unknown>).type as string
  }
  return undefined
}

/** La coloration réglée (défaut : risque). */
export function colorationOf(settings: PropertySettings | undefined): Coloration {
  const control = settings?.controle
  const value = control && typeof control === 'object' ? (control as Record<string, unknown>).coloration : undefined
  return value === 'amelioration' ? 'amelioration' : 'risque'
}

/** Pourquoi une échelle ne convient pas à une jauge (null : elle convient). */
export function scaleProblem(min: unknown, max: unknown): 'bounds' | 'order' | 'steps' | null {
  if (!Number.isInteger(min) || !Number.isInteger(max)) return 'bounds'
  if ((max as number) <= (min as number)) return 'order'
  if ((max as number) - (min as number) + 1 > GAUGE_MAX_STEPS) return 'steps'
  return null
}

/** L'échelle d'une propriété réglée en jauge ; null : pas de jauge (ou mal réglée). */
export function gaugeOf(schema: Schema | undefined, settings: PropertySettings | undefined): GaugeScale | null {
  if (controlTypeOf(settings) !== GAUGE || schema?.type !== 'integer') return null
  if (scaleProblem(schema.minimum, schema.maximum) !== null) return null
  return { min: schema.minimum as number, max: schema.maximum as number, coloration: colorationOf(settings) }
}

/** La position de la couleur d'une valeur, de 0 (vert) à 1 (rouge). */
export function colorPosition(value: number, scale: GaugeScale): number {
  const p = scale.max === scale.min ? 1 : (value - scale.min) / (scale.max - scale.min)
  const clamped = Math.min(1, Math.max(0, p))
  return scale.coloration === 'risque' ? clamped : 1 - clamped
}

function inScale(value: unknown, scale: GaugeScale): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value >= scale.min && value <= scale.max
}

/** Les traits seuls (lecture) : `value` hors échelle ou absente, tous gris. `hover` :
 *  l'aperçu atténué jusqu'à ce trait. */
function Bars({
  scale,
  value,
  hover,
  compact,
  onPick,
  onHover,
}: {
  scale: GaugeScale
  value: unknown
  hover?: number | null
  compact?: boolean
  onPick?: (n: number) => void
  onHover?: (n: number | null) => void
}) {
  const shown = hover ?? (inScale(value, scale) ? value : null)
  const style = shown !== null ? ({ '--gauge-t': colorPosition(shown, scale) } as CSSProperties) : undefined
  return (
    <span className={`pv-gauge-bars${compact ? ' compact' : ''}${hover != null ? ' previewing' : ''}`} style={style} aria-hidden="true">
      {Array.from({ length: scale.max - scale.min + 1 }, (_, i) => {
        const n = scale.min + i
        const on = shown !== null && n <= shown
        return onPick ? (
          <span
            key={n}
            className={`pv-gauge-bar pv-gauge-hit${on ? ' on' : ''}`}
            data-value={n}
            onClick={() => onPick(n)}
            onMouseEnter={() => onHover?.(n)}
            onMouseLeave={() => onHover?.(null)}
          />
        ) : (
          <span key={n} className={`pv-gauge-bar${on ? ' on' : ''}`} />
        )
      })}
    </span>
  )
}

/** La valeur écrite : « 3/5 », « — » sans valeur, la valeur en clair avec un
 *  avertissement hors de l'échelle. */
function Reading({ scale, value }: { scale: GaugeScale; value: unknown }) {
  const { t } = useTranslation()
  if (value === undefined || value === null || value === '') return <span className="pv-gauge-value muted">—</span>
  if (!inScale(value, scale)) {
    return (
      <span className="pv-gauge-value pv-gauge-out" title={t('pvGaugeOut', { min: scale.min, max: scale.max })}>
        <span className="pv-gauge-warning" role="img" aria-label={t('pvGaugeOut', { min: scale.min, max: scale.max })}>
          !
        </span>
        {String(value)}
      </span>
    )
  }
  return <span className="pv-gauge-value">{`${value}/${scale.max}`}</span>
}

/** La jauge en lecture (property grid) ; `compact` : traits réduits pour une liste. */
export function GaugeView({ scale, value, compact }: { scale: GaugeScale; value: unknown; compact?: boolean }) {
  return (
    <span className={`pv-gauge${compact ? ' compact' : ''}`}>
      <Bars scale={scale} value={value} compact={compact} />
      <Reading scale={scale} value={value} />
    </span>
  )
}

/** La jauge éditable : clic sur un trait, survol en aperçu, ← → (−1 / +1), Début / Fin
 *  (minimum / maximum), × pour effacer quand la propriété n'est pas obligatoire. */
export function GaugeEdit({
  scale,
  value,
  label,
  clearable,
  autoFocus,
  onChange,
}: {
  scale: GaugeScale
  value: unknown
  label: string
  clearable: boolean
  autoFocus?: boolean
  onChange: (next: number | undefined) => void
}) {
  const { t } = useTranslation()
  const [hover, setHover] = useState<number | null>(null)
  const current = inScale(value, scale) ? value : null
  const keys = (e: KeyboardEvent) => {
    const step: Record<string, number> = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1 }
    let next: number | null = null
    if (e.key in step) next = current === null ? (step[e.key] > 0 ? scale.min : scale.max) : current + step[e.key]
    else if (e.key === 'Home') next = scale.min
    else if (e.key === 'End') next = scale.max
    else if ((e.key === 'Delete' || e.key === 'Backspace') && clearable) {
      e.preventDefault()
      onChange(undefined)
      return
    }
    if (next === null) return
    e.preventDefault()
    onChange(Math.min(scale.max, Math.max(scale.min, next)))
  }
  return (
    <span className="pv-gauge pv-gauge-edit">
      <span
        role="slider"
        tabIndex={0}
        aria-label={label}
        aria-valuemin={scale.min}
        aria-valuemax={scale.max}
        aria-valuenow={current ?? undefined}
        aria-valuetext={current === null ? t('pvGaugeEmpty') : `${current}/${scale.max}`}
        className="pv-gauge-slider"
        autoFocus={autoFocus}
        onKeyDown={keys}
      >
        <Bars scale={scale} value={value} hover={hover} onPick={(n) => onChange(n)} onHover={setHover} />
      </span>
      <Reading scale={scale} value={hover ?? value} />
      {clearable && current !== null ? (
        <button type="button" className="btn btn-sm pv-gauge-clear" aria-label={t('pvGaugeClear')} title={t('pvGaugeClear')} onClick={() => onChange(undefined)}>
          ×
        </button>
      ) : null}
    </span>
  )
}

/** L'aperçu de l'Inspecteur : la jauge sur l'échelle choisie, à essayer (rien n'est
 *  enregistré). */
export function GaugePreview({ scale }: { scale: GaugeScale }) {
  const { t } = useTranslation()
  const [value, setValue] = useState<number | undefined>(Math.ceil((scale.min + scale.max) / 2))
  return (
    <div className="pg-gauge-preview" role="group" aria-label={t('pgGaugePreview')}>
      <span className="pg-name">{t('pgGaugePreview')}</span>
      <GaugeEdit scale={scale} value={value} label={t('pgGaugePreview')} clearable={false} onChange={setValue} />
    </div>
  )
}
