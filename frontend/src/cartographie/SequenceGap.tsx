import { useState } from 'react'
import type { KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'

// L'écart entre participants (feature 150a1bcb, epic 35d47731). Gael, 02/12/2026 : « la
// possibilité de paramétrer l'espace par défaut que l'on veut entre les participants ». Le
// même champ sert au réglage de l'espace (écran de personnalisation des séquences) et à la
// valeur propre d'une séquence (ses propriétés, quand rien n'est sélectionné) : vide, il
// montre en indication la valeur qui s'appliquera (celle de l'espace, ou 42) ; rempli, sa
// valeur prime.
//
// Champ texte plutôt que `type="number"`, comme la numérotation : un navigateur y rend `''`
// pour une saisie illisible, qu'on prendrait pour « vide » au lieu de la refuser. La valeur
// part à la sortie du champ ou sur Entrée : « 120 » ne redessine pas à 1 puis 12. Une saisie
// invalide (négative, texte, au-delà de la borne) est refusée avec un message, rien ne part.

const DIGITS = /^\d+$/

/** La valeur saisie : un entier de 0 à `max`, `null` pour un champ vide, `undefined` si la
 *  saisie est invalide. */
export function gapOf(text: string, max: number): number | null | undefined {
  const value = text.trim()
  if (value === '') return null
  if (!DIGITS.test(value)) return undefined
  const n = Number(value)
  return n <= max ? n : undefined
}

const shown = (value: number | null) => (value === null ? '' : String(value))

export function SequenceGapField({
  value,
  placeholder,
  max,
  readOnly,
  disabled = false,
  hint,
  onChange,
}: {
  /** La valeur réglée à ce niveau ; null : aucune. */
  value: number | null
  /** Ce qui s'applique quand le champ est vide. */
  placeholder: number
  max: number
  readOnly: boolean
  disabled?: boolean
  hint: string
  onChange: (value: number | null) => void
}) {
  const { t } = useTranslation()
  const [text, setText] = useState(() => shown(value))
  const [invalid, setInvalid] = useState(false)
  // Le champ suit la valeur quand elle change ailleurs (enregistrement, rechargement).
  const [seen, setSeen] = useState(value)
  if (seen !== value) {
    setSeen(value)
    setText(shown(value))
    setInvalid(false)
  }
  const commit = () => {
    const next = gapOf(text, max)
    setInvalid(next === undefined)
    if (next !== undefined && next !== value) onChange(next)
  }
  const onKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter') commit()
  }
  return (
    <div className="stack-tight carto-seq-gap">
      <label className="field small">
        {t('cartoSeqGap')}
        <input
          className="input carto-seq-gap-input"
          inputMode="numeric"
          value={text}
          placeholder={String(placeholder)}
          disabled={readOnly || disabled}
          aria-invalid={invalid || undefined}
          onChange={(e) => setText(e.target.value)}
          onBlur={commit}
          onKeyDown={onKey}
        />
      </label>
      {invalid ? (
        <p className="field-error text-danger small" role="alert">
          {t('cartoSeqGapInvalid', { max })}
        </p>
      ) : (
        <p className="muted small">{hint}</p>
      )}
    </div>
  )
}
