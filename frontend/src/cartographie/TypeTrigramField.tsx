import { useTranslation } from 'react-i18next'
import { problemLabel } from './problemLine'
import type { FileProblem } from './problemLine'
import { settledTypeTrigram, typeTrigramProblem } from './trigram'
import type { TypeTrigramHolder, TypeTrigramProblem } from './trigram'

// Champ « Trigramme » d’un TYPE (`x-trigram`, ticket 68e9dbd1, epic 2908ef8e) : dans la fenêtre
// « Ajouter un type », où il est obligatoire, et dans le Résumé de la fiche du type. Gael
// (10/12/2026) : unique parmi les types ; les types d’avant le ticket le reçoivent à la main dans
// leur fiche (le champ vide y est signalé « à saisir », sans bloquer l’enregistrement).
// Phase 2 (ticket 590b2342) : une fois enregistré, il s’affiche en lecture seule et ne change
// plus ; seul un trigramme enregistré en erreur (mal formé, doublon) reste saisissable. La saisie
// est envoyée telle quelle : le serveur la met en forme et la contrôle de nouveau (il fait foi).

/** Le champ du serveur qui porte le trigramme d’un type dans ses refus (`problems[].field`). */
export const TYPE_TRIGRAM_FIELD = 'x-trigram'

interface Props {
  id: string
  value: string
  onChange: (value: string) => void
  readOnly?: boolean
  /** Les types connus de l’écran, pour prévenir un doublon avant l’envoi. */
  types: TypeTrigramHolder[]
  /** Le type modifié (sa fiche) ; null à la création. */
  ownSlug: string | null
  /** Le trigramme enregistré du type ('' : aucun, ou création). */
  saved?: string
  /** Les refus du dernier envoi ; seuls ceux du trigramme sont montrés ici. */
  problems?: FileProblem[]
}

/** Obligatoire à la création, et pour un type qui en a déjà un (il ne se vide pas). */
function problemOf(value: string, types: TypeTrigramHolder[], ownSlug: string | null, saved: string): TypeTrigramProblem | null {
  return typeTrigramProblem(value, types, ownSlug, { required: ownSlug === null || saved !== '', saved })
}

/** Une saisie que l’écran sait déjà refusée : l’ajout ou l’enregistrement reste grisé. */
export function typeTrigramBlocks(value: string, types: TypeTrigramHolder[], ownSlug: string | null, saved = ''): boolean {
  return problemOf(value, types, ownSlug, saved) !== null
}

export function TypeTrigramField({ id, value, onChange, readOnly = false, types, ownSlug, saved = '', problems = [] }: Props) {
  const { t } = useTranslation()
  const local = readOnly ? null : problemOf(value, types, ownSlug, saved)
  const server = problems.filter((p) => p.field === TYPE_TRIGRAM_FIELD).map((p) => problemLabel(t, p) || p.code)
  if (settledTypeTrigram(saved, types, ownSlug)) {
    // Figé : le trigramme enregistré, en lecture seule. Un message seulement si la valeur a été
    // changée ailleurs (texte du modèle) : l’enregistrement reste alors grisé.
    const fixedMessages = local?.kind === 'frozen' ? [t('cartoTypeTrigramFrozen', { saved })] : local ? [] : server
    return (
      <div className="field">
        <span className="field-label" id={`${id}-label`}>
          {t('cartoTrigram')}
        </span>
        <span id={id} className="mono carto-type-trigram-value" aria-labelledby={`${id}-label`}>
          {saved}
        </span>
        {fixedMessages.map((m) => (
          <span key={m} className="field-error">
            {m}
          </span>
        ))}
        <span className="field-hint">{t('cartoTypeTrigramFixedHint')}</span>
      </div>
    )
  }
  // Vide à la création : le bouton reste grisé et l’aide dit « obligatoire », sans erreur
  // rouge avant toute saisie. Vidé dans la fiche d’un type qui en avait un : c’est une erreur.
  const message =
    local?.kind === 'format'
      ? t('cartoTypeTrigramFormat')
      : local?.kind === 'taken'
        ? t('cartoTypeTrigramTaken', { type: local.holder.title, slug: local.holder.slug })
        : local?.kind === 'required' && saved !== ''
          ? t('cartoTypeTrigramRequired')
          : null
  const messages = message ? [message] : local ? [] : server
  const missing = !readOnly && ownSlug !== null && saved === '' && value.trim() === ''
  return (
    <div className="field">
      <label className="field-label" htmlFor={id}>
        {t('cartoTrigram')}
      </label>
      <input
        id={id}
        className="input mono carto-trigram-input carto-type-trigram-input"
        value={value}
        readOnly={readOnly}
        required={!readOnly && (ownSlug === null || saved !== '')}
        aria-invalid={messages.length > 0 || undefined}
        autoComplete="off"
        onChange={(e) => onChange(e.target.value)}
      />
      {messages.map((m) => (
        <span key={m} className="field-error">
          {m}
        </span>
      ))}
      {missing ? <span className="field-error">{t('cartoTypeTrigramMissing')}</span> : null}
      {readOnly ? null : <span className="field-hint">{t('cartoTypeTrigramHint')}</span>}
    </div>
  )
}
