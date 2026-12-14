import { useState } from 'react'
import type { KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import type { SequenceAutonumber as Autonumber } from './urbanSequence'

// Numérotation automatique des messages, dans les propriétés du document (Gael, 14/12/2026 :
// « quand on clique sur la surface de travail, ça sélectionne le document dans les
// propriétés. Il faut ajouter un flag pour permettre d'afficher la numérotation
// automatique », ticket 2c61af70). La page passe la valeur à `setAutonumber` du composant,
// qui récrit la ligne `autonumber` du Mermaid : l'état affiché est toujours relu dans le
// modèle, jamais tenu ici, pour suivre aussi un Mermaid importé ou saisi en texte.

type Fields = { start: string; step: string }

// 1, la valeur par défaut, s'affiche vide (le « 1 » grisé du champ) : sinon, après « Commencer
// à » 10, le pas montrerait « 1 » et une frappe de 5 donnerait 15.
const shown = (n: number) => (n === 1 ? '' : String(n))

function fieldsOf(value: Autonumber): Fields {
  return typeof value === 'object' ? { start: shown(value.start), step: shown(value.step) } : { start: '', step: '' }
}

function sameValue(a: Autonumber, b: Autonumber): boolean {
  if (typeof a === 'object' && typeof b === 'object') return a.start === b.start && a.step === b.step
  return a === b
}

// Champ texte plutôt que `type="number"` : un navigateur y rend `''` pour une saisie
// illisible, qu'on prendrait pour « vide = 1 » au lieu de la refuser. Entier ≥ 1 pour les
// deux (ticket) : le composant accepte un début nul ou négatif, mais `autonumber -5` ne se
// relit pas (sa grammaire ne prend que des chiffres).
const POSITIVE = /^[1-9]\d*$/

/** La valeur à envoyer, `null` si un champ est invalide. Les deux vides : `true`, car
 *  `{ start: 1, step: 1 }` écrirait `autonumber 1` au lieu de `autonumber`. */
function valueOf(fields: Fields): Autonumber | null {
  const start = fields.start.trim()
  const step = fields.step.trim()
  if ((start !== '' && !POSITIVE.test(start)) || (step !== '' && !POSITIVE.test(step))) return null
  if (start === '' && step === '') return true
  return { start: start === '' ? 1 : Number(start), step: step === '' ? 1 : Number(step) }
}

export function SequenceAutonumber({
  value,
  readOnly,
  disabled,
  onChange,
}: {
  value: Autonumber
  readOnly: boolean
  disabled: boolean
  onChange: (value: Autonumber) => void
}) {
  const { t } = useTranslation()
  const [fields, setFields] = useState<Fields>(() => fieldsOf(value))
  const [invalid, setInvalid] = useState(false)
  // Les champs suivent le modèle quand il change ailleurs (texte Mermaid, annulation,
  // rechargement) : réglés pendant le rendu, sans `key`, qui remonterait le champ vers
  // lequel la tabulation vient de porter le focus.
  const [seen, setSeen] = useState<Autonumber>(value)
  if (!sameValue(seen, value)) {
    setSeen(value)
    setFields(fieldsOf(value))
    setInvalid(false)
  }
  const on = value !== false
  const locked = readOnly || disabled
  // Envoyé à la sortie du champ ou sur Entrée, pas à chaque frappe : « 10 » ne passe pas
  // par `autonumber 1`, et l'annulation du composant ne retient qu'un pas.
  // Comparé aux champs, pas au modèle : `autonumber 1` ouvert puis quitté sans frappe
  // n'est pas récrit en `autonumber` (et l'écran ne passe pas « modifié »).
  const commit = () => {
    const next = valueOf(fields)
    setInvalid(next === null)
    const before = fieldsOf(value)
    if (next !== null && (fields.start.trim() !== before.start || fields.step.trim() !== before.step)) onChange(next)
  }
  const onKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter') commit()
  }
  const field = (name: keyof Fields, label: string) => (
    <label className="field small">
      {label}
      <input
        className="input"
        inputMode="numeric"
        value={fields[name]}
        placeholder="1"
        disabled={locked}
        aria-invalid={invalid || undefined}
        onChange={(e) => setFields({ ...fields, [name]: e.target.value })}
        onBlur={commit}
        onKeyDown={onKey}
      />
    </label>
  )
  return (
    <div className="stack carto-seq-autonumber">
      <label className="row small">
        <input
          type="checkbox"
          checked={on}
          disabled={locked}
          onChange={(e) => {
            setInvalid(false)
            onChange(e.target.checked)
          }}
        />
        {t('cartoSeqAutonumber')}
      </label>
      {on ? (
        <>
          <div className="row">
            {field('start', t('cartoSeqAutonumberStart'))}
            {field('step', t('cartoSeqAutonumberStep'))}
          </div>
          {invalid ? (
            <p className="field-error text-danger small" role="alert">
              {t('cartoSeqAutonumberInvalid')}
            </p>
          ) : (
            <p className="muted small">{t('cartoSeqAutonumberHint')}</p>
          )}
        </>
      ) : null}
    </div>
  )
}
